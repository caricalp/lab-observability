#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════╗
║         SIMULADOR DE TRANSAÇÕES BANCÁRIAS — CARICA          ║
║  Maze Bank | Fleeca Bank | Union Depository                  ║
╠══════════════════════════════════════════════════════════════╣
║  Ciclos de erro:                                             ║
║  • 4xx → a cada 35 min, dura 1-12 min (oscila com 2xx)      ║
║  • 5xx → a cada 2h,    dura 1-7 min                         ║
║  • 5xx extra → 2x/dia, exatos 4 min (horário aleatório)     ║
╚══════════════════════════════════════════════════════════════╝
"""
import os
import sys
import random
import time
import psycopg2
from datetime import datetime, date, timedelta, timezone
from pathlib import Path

# ─── Carrega .env_simulador se existir ────────────────────────
env_file = Path(__file__).parent / ".env_simulador"
if env_file.exists():
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

# ─── Configuração do Banco ─────────────────────────────────────
DB_HOST = os.getenv("DB_HOST", "postgresql.database.svc.cluster.local")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "bancos_gta")
DB_USER = os.getenv("DB_USER", "zabbix")
DB_PASS = os.getenv("DB_PASS", "<POSTGRES_PASSWORD>")
BACKFILL_HOURS = int(os.getenv("BACKFILL_HOURS", "2"))

# ─── Configuração da Simulação ─────────────────────────────────
BANKS    = ["Mazebank", "Fleecabank", "UnionDepository"]
METHODS  = ["pagamento", "transferencia", "pix", "ted", "doc"]
ENDPOINT = "/api/pagamentos"
CODES_2XX = [200, 200, 200, 200, 201, 204]   # peso maior no 200
CODES_4XX = [400, 401, 403, 404, 422, 429]
CODES_5XX = [500, 502, 503, 504]

# Intervalo normal: 6 a 27 transações por minuto por banco
TX_MIN_POR_MIN = 6
TX_MAX_POR_MIN = 27

# Ciclo 4xx: a cada 35min, dura entre 1 e 12 min
CICLO_4XX_SEG    = 35 * 60
DUR_4XX_MIN_SEG  = 1  * 60
DUR_4XX_MAX_SEG  = 12 * 60

# Ciclo 5xx: a cada 2h, dura entre 1 e 7 min
CICLO_5XX_SEG    = 2  * 3600
DUR_5XX_MIN_SEG  = 1  * 60
DUR_5XX_MAX_SEG  = 7  * 60

# 5xx extra: 2x/dia, exatos 4 min
DUR_5XX_EXTRA_SEG = 4 * 60

# ─── Utilitários ───────────────────────────────────────────────
def log(tag: str, msg: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}", flush=True)


def conectar() -> psycopg2.extensions.connection:
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME,
        user=DB_USER, password=DB_PASS,
        connect_timeout=10
    )


def garantir_schema(conn):
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS transacoes_bancos (
                id BIGSERIAL PRIMARY KEY,
                banco VARCHAR(100) NOT NULL,
                data_inicio TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                codigo_resultado INTEGER NOT NULL,
                valor NUMERIC(12, 2) NOT NULL,
                metodo VARCHAR(50) NOT NULL,
                endpoint VARCHAR(150) NOT NULL,
                tempo_resposta_ms INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_transacoes_bancos_data_inicio
                ON transacoes_bancos (data_inicio DESC);
            CREATE INDEX IF NOT EXISTS idx_transacoes_bancos_banco_data
                ON transacoes_bancos (banco, data_inicio DESC);

            CREATE TABLE IF NOT EXISTS status_heist (
                id BIGSERIAL PRIMARY KEY,
                timestamp_registro TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                nivel_procurado INTEGER NOT NULL DEFAULT 0,
                status_sistema VARCHAR(50) NOT NULL DEFAULT 'Operacional'
            );
            CREATE INDEX IF NOT EXISTS idx_status_heist_ts
                ON status_heist (timestamp_registro DESC);
        """)
    conn.commit()
    log("SCHEMA", "Tabelas transacoes_bancos e status_heist verificadas com sucesso.")


def gerar_tempo_resposta_ms(codigo: int) -> int:
    if 200 <= codigo <= 299:
        return random.randint(80, 330)
    if 400 <= codigo <= 499:
        return random.randint(300, 1000)
    if 500 <= codigo <= 599:
        return random.randint(1200, 3700)
    return random.randint(100, 600)


def executar_backfill_se_vazio(conn):
    """Popula historico inicial recente (se a tabela estiver vazia) com ciclos 2xx, 4xx e 5xx."""
    if BACKFILL_HOURS <= 0:
        return
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM transacoes_bancos;")
        qtd = cur.fetchone()[0]
    if qtd > 0:
        log("BACKFILL", f"Tabela ja possui {qtd} registros. Pulando backfill inicial.")
        return

    log("BACKFILL", f"Gerando historico inicial das ultimas {BACKFILL_HOURS}h para visualizacao imediata...")
    agora = datetime.now(timezone.utc)
    inicio = agora - timedelta(hours=BACKFILL_HOURS)
    rows = []

    # Define janelas historicas realistas de 4xx e 5xx para os graficos ja nascerem com picos
    minuto_atual = inicio
    idx_min = 0
    while minuto_atual < agora:
        # Janela 5xx entre min 42-46 e janela 4xx entre min 78-87 e min 105-108
        if 42 <= idx_min <= 46:
            modo = "5xx"
        elif (78 <= idx_min <= 87) or (105 <= idx_min <= 108):
            modo = "4xx"
        else:
            modo = "2xx"

        for banco in BANKS:
            tx_n = random.randint(TX_MIN_POR_MIN, TX_MAX_POR_MIN)
            for _ in range(tx_n):
                if modo == "5xx":
                    codigo = random.choice(CODES_5XX)
                elif modo == "4xx":
                    codigo = random.choice(CODES_2XX) if random.random() < 0.15 else random.choice(CODES_4XX)
                else:
                    codigo = random.choice(CODES_2XX)
                ts_ev = minuto_atual + timedelta(seconds=random.randint(0, 59))
                rows.append((
                    banco,
                    ts_ev,
                    codigo,
                    random.randint(1, 25),
                    random.choice(METHODS),
                    ENDPOINT,
                    gerar_tempo_resposta_ms(codigo)
                ))
        minuto_atual += timedelta(minutes=1)
        idx_min += 1

    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO transacoes_bancos
                (banco, data_inicio, codigo_resultado, valor, metodo, endpoint, tempo_resposta_ms)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            rows
        )
        cur.execute(
            "INSERT INTO status_heist (timestamp_registro, nivel_procurado, status_sistema) VALUES (NOW(), 0, 'Operacional')"
        )
    conn.commit()
    log("BACKFILL", f"Inseridos {len(rows)} registros historicos distribuidos entre {', '.join(BANKS)}.")


def inserir(conn, banco: str, codigo: int, valor: int):
    tempo_resposta_ms = gerar_tempo_resposta_ms(codigo)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO transacoes_bancos
                (banco, data_inicio, codigo_resultado, valor, metodo, endpoint, tempo_resposta_ms)
            VALUES (%s, NOW(), %s, %s, %s, %s, %s)
            """,
            (banco, codigo, valor, random.choice(METHODS), ENDPOINT, tempo_resposta_ms)
        )
    conn.commit()


def registrar_status_heist(conn, modo: str, tpm_atual: int):
    if modo in ("5xx", "5xx_extra"):
        status = "Alerta Critico (5xx)"
    elif modo == "4xx":
        status = "Degradado (4xx)"
    else:
        status = "Operacional"
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO status_heist (timestamp_registro, nivel_procurado, status_sistema) VALUES (NOW(), %s, %s)",
            (tpm_atual, status)
        )
    conn.commit()


def gerar_horarios_extras_dia() -> list:
    agora = datetime.now()
    hoje = agora.date()
    janelas = [(8, 14), (15, 22)]
    horarios = []
    for (h_ini, h_fim) in janelas:
        for _ in range(200):
            h = random.randint(h_ini, h_fim - 1)
            m = random.randint(0, 59)
            ts = datetime(hoje.year, hoje.month, hoje.day, h, m)
            if ts <= agora + timedelta(minutes=10):
                continue
            conflito = any(abs((ts - outro).total_seconds()) < 900 for outro in horarios)
            if not conflito:
                horarios.append(ts)
                break
    return sorted(horarios)


# ─── Simulador Principal ───────────────────────────────────────
class Simulador:
    def __init__(self):
        self.conn = None
        self.modo = "2xx"
        self.modo_fim_ts = 0.0
        agora = time.time()
        self.proximo_4xx = agora + CICLO_4XX_SEG
        self.proximo_5xx = agora + CICLO_5XX_SEG
        self.ultimo_status_ts = 0.0
        self.dia_atual = date.today()
        self.extras_dia = gerar_horarios_extras_dia()
        self.extras_usados = set()
        self._reconectar()
        garantir_schema(self.conn)
        executar_backfill_se_vazio(self.conn)
        log("INIT", f"Simulacao iniciada | modo={self.modo}")
        log("INIT", f"Proximo 4xx -> {datetime.fromtimestamp(self.proximo_4xx).strftime('%H:%M:%S')}")
        log("INIT", f"Proximo 5xx -> {datetime.fromtimestamp(self.proximo_5xx).strftime('%H:%M:%S')}")
        if self.extras_dia:
            log("INIT", f"5xx extras hoje -> {[t.strftime('%H:%M') for t in self.extras_dia]}")

    def _reconectar(self):
        try:
            if self.conn:
                self.conn.close()
        except Exception:
            pass
        self.conn = conectar()
        log("DB", f"Conectado em {DB_HOST}:{DB_PORT}/{DB_NAME}")

    def _verificar_virada_de_dia(self):
        hoje = date.today()
        if hoje != self.dia_atual:
            self.dia_atual = hoje
            self.extras_dia = gerar_horarios_extras_dia()
            self.extras_usados = set()
            log("DIA", f"Novo dia! 5xx extras -> {[t.strftime('%H:%M') for t in self.extras_dia]}")

    def _modo_esta_ativo(self) -> bool:
        return self.modo != "2xx" and time.time() < self.modo_fim_ts

    def _iniciar_modo(self, novo_modo: str, duracao_seg: int):
        self.modo = novo_modo
        self.modo_fim_ts = time.time() + duracao_seg
        fim_str = datetime.fromtimestamp(self.modo_fim_ts).strftime("%H:%M:%S")
        log(novo_modo.upper(), f"Janela iniciada — duracao: {duracao_seg//60}min {duracao_seg%60}s | termina as {fim_str}")

    def _atualizar_modo(self):
        agora = time.time()
        agora_dt = datetime.now()
        if self._modo_esta_ativo():
            return
        if self.modo != "2xx":
            log("NORMAL", f"Janela {self.modo} encerrada -> retornando ao modo 2xx")
            self.modo = "2xx"
        for idx, ts in enumerate(self.extras_dia):
            if idx in self.extras_usados:
                continue
            delta = (ts - agora_dt).total_seconds()
            if -30 <= delta <= 60:
                self.extras_usados.add(idx)
                self._iniciar_modo("5xx_extra", DUR_5XX_EXTRA_SEG)
                return
        if agora >= self.proximo_5xx:
            dur = random.randint(DUR_5XX_MIN_SEG, DUR_5XX_MAX_SEG)
            self._iniciar_modo("5xx", dur)
            self.proximo_5xx = agora + CICLO_5XX_SEG
            return
        if agora >= self.proximo_4xx:
            dur = random.randint(DUR_4XX_MIN_SEG, DUR_4XX_MAX_SEG)
            self._iniciar_modo("4xx", dur)
            self.proximo_4xx = agora + CICLO_4XX_SEG
            return

    def _sortear_codigo(self) -> int:
        if self.modo in ("5xx", "5xx_extra"):
            return random.choice(CODES_5XX)
        elif self.modo == "4xx":
            if random.random() < 0.15:
                return random.choice(CODES_2XX)
            return random.choice(CODES_4XX)
        else:
            return random.choice(CODES_2XX)

    def _inserir_tick(self):
        tx_por_min = random.randint(TX_MIN_POR_MIN, TX_MAX_POR_MIN)
        prob = tx_por_min / 60.0
        for banco in BANKS:
            if random.random() < prob:
                codigo = self._sortear_codigo()
                valor = random.randint(1, 25)
                inserir(self.conn, banco, codigo, valor)
        if time.time() - self.ultimo_status_ts >= 30:
            registrar_status_heist(self.conn, self.modo, tx_por_min * len(BANKS))
            self.ultimo_status_ts = time.time()

    def rodar(self):
        log("RUN", "Simulador ativo em execucao continua...")
        while True:
            try:
                self._verificar_virada_de_dia()
                self._atualizar_modo()
                self._inserir_tick()
                time.sleep(1)
            except psycopg2.OperationalError as err:
                log("ERRO", f"Falha na conexao — reconectando em 10s... ({err})")
                time.sleep(10)
                try:
                    self._reconectar()
                except Exception as e2:
                    log("ERRO", f"Reconexao falhou: {e2}")
            except KeyboardInterrupt:
                log("STOP", "Simulacao encerrada.")
                sys.exit(0)
            except Exception as err:
                log("ERRO", f"Erro inesperado: {err}")
                time.sleep(5)


if __name__ == "__main__":
    Simulador().rodar()
