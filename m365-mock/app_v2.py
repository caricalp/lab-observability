"""
Mock das APIs da Microsoft usadas pelo coletor Office 365.

Responde no mesmo formato das APIs reais:
  - Entra ID   : emissao de token (client credentials)
  - Management : subscriptions/start, subscriptions/content, download de blobs
  - Graph      : relatorios de e-mail, contagem de usuarios, service health e auditLogs/signIns

Cenarios de teste sao trocados em tempo de execucao pelo endpoint /_control,
sem reiniciar o container.

Somente biblioteca padrao do Python: a imagem nao precisa de pip install.
"""

import json
import logging
import os
import random
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

# ---------- CONFIG ----------
PORTA         = int(os.environ.get("MOCK_PORT", "8080"))
TENANT_ID     = os.environ.get("MOCK_TENANT_ID", "tenant-de-teste")
CLIENT_ID     = os.environ.get("MOCK_CLIENT_ID", "client-de-teste")
CLIENT_SECRET = os.environ.get("MOCK_CLIENT_SECRET", "segredo-de-teste")
TOKEN         = "mock-access-token"

# Blobs e lotes do Graph sao gerados em janelas de 5 minutos. A mesma janela devolve sempre o
# mesmo ID deterministico, permitindo testar a deduplicacao do coletor.
JANELA_MIN       = 5
EVENTOS_POR_BLOB = int(os.environ.get("MOCK_EVENTOS_POR_BLOB", "80"))
BLOBS_POR_PAGINA = 3

CENARIOS = {
    "normal":          "Feed e Graph com eventos, tudo funcionando.",
    "vazio":           "Feed e SignIns respondem 200 com lista vazia (Audit Log desligado).",
    "throttle":        "Primeiras chamadas ao feed respondem 429, depois normalizam.",
    "secret-invalido": "Token falha com invalid_client.",
    "sem-consent":     "Token falha com unauthorized_client.",
    "graph-403":       "Graph responde 403 (permissao Delegated em vez de Application / falta AuditLog.Read.All).",
}

estado = {
    "cenario": "normal",
    "throttle_restantes": 0,
    "subscriptions": set(),
    "requisicoes": 0,
    "logs_recebidos": 0,
}

USUARIOS_MOCK = [
    "ana.souza@contoso.com",
    "bruno.lima@contoso.com",
    "carla.dias@contoso.com",
    "diego.martins@contoso.com",
    "elena.rocha@contoso.com",
]

# [MODIFICADO] Constante global enriquecida com o nome da cidade para alimentar tanto o Activity Feed quanto o Graph SignIns
PAISES_CONFIG = [
    # (IP base, Codigo, Cidade, Lat, Lon, Peso/Probabilidade)
    ("203.0.113.10", "BR", "Sao Paulo",       -23.5505,  -46.6333, 40),  # Brasil (Volume muito alto)
    ("203.0.113.11", "US", "San Francisco",    37.7749, -122.4194, 60),  # EUA (Ataque/Volume massivo)
    ("203.0.113.12", "PT", "Lisbon",           38.7223,   -9.1393, 15),  # Portugal (Moderado)
    ("203.0.113.13", "DE", "Berlin",           52.5200,   13.4050, 20),  # Alemanha (Moderado)
    ("203.0.113.14", "JP", "Tokyo",            35.6762,  139.6503,  8),  # Japao (Baixo)
    ("203.0.113.15", "CN", "Beijing",          39.9042,  116.4074, 50),  # China (Volume alto)
    ("203.0.113.16", "RU", "Moscow",           55.7558,   37.6173, 75),  # Russia (Volume critico)
    ("203.0.113.17", "GB", "London",           51.5074,   -0.1278, 25),  # Reino Unido (Moderado)
    ("203.0.113.18", "AU", "Sydney",          -33.8688,  151.2093,  5),  # Australia (Raro)
    ("203.0.113.19", "ZA", "Johannesburg",    -26.2041,   28.0473,  6),  # Africa do Sul (Raro)
    ("203.0.113.20", "IN", "New Delhi",        28.6139,   77.2090, 35),  # India (Alto)
    ("203.0.113.21", "FR", "Paris",            48.8566,    2.3522, 18),  # Franca (Moderado)
    ("203.0.113.22", "CA", "Ottawa",           45.4215,  -75.6972, 12),  # Canada (Moderado)
    ("203.0.113.23", "ES", "Madrid",           40.4168,   -3.7038, 22),  # Espanha (Moderado)
    ("203.0.113.24", "IT", "Rome",             41.9028,   12.4964, 19),  # Italia (Moderado)
    ("203.0.113.25", "NL", "Amsterdam",        52.3676,    4.9041, 30),  # Holanda (Alto - Datacenters)
    ("203.0.113.26", "IE", "Dublin",           53.3498,   -6.2603, 16),  # Irlanda (Moderado)
    ("203.0.113.27", "SE", "Stockholm",        59.3293,   18.0686,  9),  # Suecia (Baixo)
    ("203.0.113.28", "CH", "Bern",             46.8182,    8.2275, 11),  # Suica (Baixo/Moderado)
    ("203.0.113.29", "AR", "Buenos Aires",    -34.6037,  -58.3816, 26),  # Argentina (Moderado/Alto)
    ("203.0.113.30", "CL", "Santiago",        -33.4489,  -70.6693, 14),  # Chile (Moderado)
    ("203.0.113.31", "MX", "Mexico City",      19.4326,  -99.1332, 34),  # Mexico (Alto)
    ("203.0.113.32", "CO", "Bogota",            4.7110,  -74.0721, 17),  # Colombia (Moderado)
    ("203.0.113.33", "KR", "Seoul",            37.5665,  126.9780, 48),  # Coreia do Sul (Muito alto)
    ("203.0.113.34", "SG", "Singapore",         1.3521,  103.8198, 32),  # Singapura (Alto)
    ("203.0.113.35", "ID", "Jakarta",          -6.2088,  106.8456, 24),  # Indonesia (Moderado)
    ("203.0.113.36", "VN", "Hanoi",            21.0285,  105.8542, 38),  # Vietna (Alto)
    ("203.0.113.37", "AE", "Dubai",            25.2048,   55.2708, 15),  # Emirados Arabes Unidos (Moderado)
    ("203.0.113.38", "IL", "Tel Aviv",         32.0853,   34.7818, 13),  # Israel (Moderado)
    ("203.0.113.39", "NG", "Abuja",             9.0765,    7.3986, 21),  # Nigeria (Moderado)
    ("203.0.113.40", "EG", "Cairo",            30.0444,   31.2357, 10),  # Egito (Baixo)
    ("203.0.113.41", "KE", "Nairobi",          -1.2921,   36.8219,  7),  # Quenia (Raro)
    ("203.0.113.42", "NZ", "Auckland",        -36.8485,  174.7633,  4),  # Nova Zelandia (Muito raro)
]


# ---------- GERACAO DE DADOS ----------
def sortear_origens(quantidade):
    populacao = []
    pesos = []
    for item in PAISES_CONFIG:
        populacao.append({
            "ip": item[0],
            "country": item[1],
            "city": item[2],
            "lat": item[3],
            "lon": item[4]
        })
        pesos.append(item[5])
    return random.choices(populacao, weights=pesos, k=quantidade)


def janela_de(momento):
    """Arredonda para o inicio da janela de 5 minutos."""
    return momento.replace(
        minute=(momento.minute // JANELA_MIN) * JANELA_MIN, second=0, microsecond=0
    )


def blobs_no_intervalo(inicio, fim, content_type):
    """Um blob por janela de 5 min dentro do intervalo pedido."""
    blobs = []
    atual = janela_de(inicio)
    limite = janela_de(fim)

    while atual <= limite and len(blobs) < 24:
        marca = atual.strftime("%Y%m%d%H%M")
        blobs.append(
            {
                "contentType": content_type,
                "contentId": "blob-%s-%s" % (marca, content_type.split(".")[-1].lower()),
                "contentUri": "http://%s/api/v1.0/%s/activity/feed/audit/blob-%s"
                % (HOST_PUBLICO, TENANT_ID, marca),
                "contentCreated": atual.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "contentExpiration": (atual + timedelta(days=7)).strftime(
                    "%Y-%m-%dT%H:%M:%S.000Z"
                ),
            }
        )
        atual += timedelta(minutes=JANELA_MIN)

    return blobs


# ---------- SIMULACAO DE FALHAS DINAMICAS E PERIODICAS ----------
DURACAO_CICLO_FALHA_SEG = int(os.environ.get("MOCK_CICLO_FALHA_SEG", "180"))  # 3 minutos por ciclo de rotacao


def obter_perfil_falhas_periodicas(momento_ref=None):
    """Determina dinamicamente e de forma periodica quais paises apresentam taxa de falha >= 5%.
    
    Regras:
      - Nunca todos os paises falham ao mesmo tempo (maximo 5 de 33 paises).
      - Nunca todos os paises estao normais ao mesmo tempo (minimo 2 paises afetados).
      - Paises afetados no ciclo apresentam taxa de falha entre 25% e 75% (garantindo >= 5%).
      - Paises normais mantem operacao estavel (taxa residual <= 1%).
      - Rotacao pseudo-aleatoria periodica baseada na janela de tempo, mantendo
        coerencia total entre chamadas de auditoria (Loki) e Graph SignIns.
    """
    if momento_ref is None:
        ts = time.time()
    elif isinstance(momento_ref, datetime):
        ts = momento_ref.timestamp()
    else:
        ts = float(momento_ref)

    ciclo_id = int(ts // DURACAO_CICLO_FALHA_SEG)
    rng_ciclo = random.Random(ciclo_id)

    todos_paises = [p[1] for p in PAISES_CONFIG]
    total_paises = len(todos_paises)

    # Sorteia entre 2 e 5 paises afetados para o ciclo
    qtd_afetados = rng_ciclo.randint(2, min(5, total_paises - 1))
    paises_afetados = set(rng_ciclo.sample(todos_paises, qtd_afetados))

    taxas = {}
    for p in todos_paises:
        if p in paises_afetados:
            # Taxa de falha elevada no pais afetado (entre 25% e 75%, >= 5%)
            taxas[p] = rng_ciclo.uniform(0.25, 0.75)
        else:
            # Taxa residual comum de erro (1% apenas)
            taxas[p] = 0.01

    return paises_afetados, taxas, ciclo_id


def eventos_do_blob(blob_id):
    """Eventos de autenticacao no formato da Management Activity API com distribuicao global variada e falhas dinamicas."""
    marca = blob_id.replace("blob-", "")
    try:
        base = datetime.strptime(marca, "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
    except ValueError:
        base = datetime.now(timezone.utc)

    paises_afetados, taxas_falha, ciclo_id = obter_perfil_falhas_periodicas(base)

    eventos = []
    sorteados = sortear_origens(EVENTOS_POR_BLOB)

    for i, geo in enumerate(sorteados):
        country_code = geo["country"]
        taxa = taxas_falha.get(country_code, 0.01)

        # Avaliacao deterministica por evento para manter idempotencia do blob
        rng_ev = random.Random(f"{blob_id}-{ciclo_id}-{i}-{country_code}")
        falhou = (rng_ev.random() < taxa)

        if falhou:
            if country_code in paises_afetados and (i % 2 == 0):
                error_number = "53003"  # Acesso Condicional
            elif i % 5 == 0:
                error_number = "50053"  # Conta bloqueada
            else:
                error_number = "50126"  # Credencial incorreta
        else:
            error_number = "0"

        momento = base + timedelta(seconds=i * 3)

        eventos.append({
            "CreationTime": momento.strftime("%Y-%m-%dT%H:%M:%S"),
            "Id": str(uuid.uuid5(uuid.NAMESPACE_URL, "%s-%d" % (blob_id, i))),
            "Operation": "UserLoginFailed" if falhou else "UserLoggedIn",
            "OrganizationId": TENANT_ID,
            "RecordType": 15,
            "ResultStatus": "Failed" if falhou else "Success",
            "UserKey": "chave-%d" % i,
            "UserType": 0,
            "Workload": "AzureActiveDirectory",
            "ClientIP": geo["ip"],
            "Country": geo["country"],
            "City": geo["city"],
            "Latitude": geo["lat"],
            "Longitude": geo["lon"],
            "UserId": USUARIOS_MOCK[i % len(USUARIOS_MOCK)],
            "ExtendedProperties": [
                {"Name": "ResultStatusDetail", "Value": "ConditionalAccessBlocked" if error_number == "53003" else "Redirect"},
                {"Name": "UserAgent", "Value": "Mozilla/5.0"}
            ],
            "ErrorNumber": error_number
        })
    return eventos


# [NOVO] Gera eventos no formato nativo do Microsoft Graph (/v1.0/auditLogs/signIns)
# Esse e o endpoint real que entrega Pais, Cidade, Latitude e Longitude sem custo de Azure Storage
def eventos_graph_signins():
    if estado["cenario"] == "vazio":
        return {"@odata.context": "https://graph.microsoft.com/v1.0/$metadata#auditLogs/signIns", "value": []}

    now = datetime.now(timezone.utc)
    base = janela_de(now)
    marca = base.strftime("%Y%m%d%H%M")
    paises_afetados, taxas_falha, ciclo_id = obter_perfil_falhas_periodicas(now)

    # Gera 30 eventos por ciclo para representacao no Graph SignIns
    sorteados = sortear_origens(30)
    registros = []

    for i, geo in enumerate(sorteados):
        country_code = geo["country"]
        taxa = taxas_falha.get(country_code, 0.01)

        rng_ev = random.Random(f"graph-{marca}-{ciclo_id}-{i}-{country_code}")
        falhou = (rng_ev.random() < taxa)

        if falhou:
            if country_code in paises_afetados and (i % 2 == 0):
                error_code = 53003
                failure_reason = "Access has been blocked by Conditional Access policies."
            elif i % 5 == 0:
                error_code = 50053
                failure_reason = "The account is locked, you've tried to sign in too many times with an incorrect user ID or password."
            else:
                error_code = 50126
                failure_reason = "Invalid username or password."
        else:
            error_code = 0
            failure_reason = "Success"

        momento = base + timedelta(seconds=i * 4)

        registros.append({
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "graph-signin-%s-%d-%d" % (marca, ciclo_id, i))),
            "createdDateTime": momento.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "userPrincipalName": USUARIOS_MOCK[i % len(USUARIOS_MOCK)],
            "appDisplayName": "Office 365 Exchange Online",
            "ipAddress": geo["ip"],
            "clientAppUsed": "Browser",
            "conditionalAccessStatus": "failure" if error_code == 53003 else "success",
            "status": {
                "errorCode": error_code,
                "failureReason": failure_reason
            },
            "location": {
                "city": geo["city"],
                "state": geo["city"],
                "countryOrRegion": geo["country"],
                "geoCoordinates": {
                    "latitude": geo["lat"],
                    "longitude": geo["lon"]
                }
            }
        })

    return {
        "@odata.context": "https://graph.microsoft.com/v1.0/$metadata#auditLogs/signIns",
        "value": registros
    }


def relatorio_de_email():
    """CSV com BOM, no mesmo formato da Graph real.

    Este endpoint nao aceita $format=application/json: responde 400 com
    "JSON format is not supported". O mock reproduz isso em rota_graph.
    """
    hoje = datetime.now(timezone.utc).date()
    atualizado = hoje - timedelta(days=2)     # a Graph tem atraso de ate 48h

    linhas = ["Report Refresh Date,Send,Receive,Read,Report Date,Report Period"]
    for i in range(7):
        dia = hoje - timedelta(days=i + 2)
        linhas.append(
            "%s,%d,%d,%d,%s,7" % (atualizado, 1200 + i * 37, 4300 + i * 91,
                                  3100 + i * 55, dia)
        )
    return "\ufeff" + "\r\n".join(linhas) + "\r\n"


def service_health():
    return {
        "value": [
            {"id": "Exchange", "service": "Exchange Online", "status": "serviceOperational"},
            {"id": "SharePoint", "service": "SharePoint Online", "status": "serviceOperational"},
            {"id": "Teams", "service": "Microsoft Teams", "status": "serviceDegradation"},
        ]
    }


# ---------- HANDLER ----------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # ----- utilidades -----
    def responder(self, codigo, corpo, tipo="application/json", cabecalhos=None):
        if isinstance(corpo, (dict, list)):
            corpo = json.dumps(corpo, ensure_ascii=False)
        dados = corpo.encode("utf-8")

        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        for nome, valor in (cabecalhos or {}).items():
            self.send_header(nome, valor)
        self.end_headers()
        self.wfile.write(dados)

    def erro_oauth(self, codigo, erro, descricao):
        self.responder(codigo, {"error": erro, "error_description": descricao})

    def corpo_recebido(self):
        tamanho = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(tamanho).decode("utf-8") if tamanho else ""

    def token_valido(self):
        if self.headers.get("Authorization") == "Bearer %s" % TOKEN:
            return True
        self.responder(401, {"error": {"code": "InvalidAuthenticationToken",
                                       "message": "Access token is empty or invalid."}})
        return False

    def log_message(self, formato, *args):
        print("[mock] %s - %s" % (self.address_string(), formato % args), flush=True)

    # ----- rotas -----
    def do_POST(self):
        caminho = urlparse(self.path).path
        estado["requisicoes"] += 1

        # Token: POST /<tenant>/oauth2/v2.0/token
        if caminho.endswith("/oauth2/v2.0/token"):
            return self.rota_token()

        # Subscription: POST /api/v1.0/<tenant>/activity/feed/subscriptions/start
        if caminho.endswith("/activity/feed/subscriptions/start"):
            return self.rota_subscription_start()

        # Atalho para smoke test sem Alloy: recebe o push do Loki e so conta.
        if caminho.endswith("/loki/api/v1/push"):
            return self.rota_loki_push()

        if caminho.startswith("/_control"):
            return self.rota_control(caminho)

        self.responder(404, {"error": "rota nao encontrada: %s" % caminho})

    def do_GET(self):
        url = urlparse(self.path)
        caminho = unquote(url.path)
        parametros = parse_qs(url.query)
        estado["requisicoes"] += 1

        if caminho.startswith("/_control"):
            return self.rota_control(caminho)

        # Management: lista de blobs
        if caminho.endswith("/activity/feed/subscriptions/content"):
            return self.rota_content(parametros)

        # Management: download de um blob
        if "/activity/feed/audit/" in caminho:
            if not self.token_valido():
                return
            blob_id = caminho.rsplit("/", 1)[-1]
            return self.responder(200, eventos_do_blob(blob_id))

        # Graph
        if caminho.startswith("/v1.0/"):
            return self.rota_graph(caminho)

        self.responder(404, {"error": "rota nao encontrada: %s" % caminho})

    # ----- implementacao das rotas -----
    def rota_token(self):
        campos = parse_qs(self.corpo_recebido())
        cenario = estado["cenario"]

        if cenario == "secret-invalido":
            return self.erro_oauth(401, "invalid_client",
                                   "AADSTS7000215: Invalid client secret provided.")
        if cenario == "sem-consent":
            return self.erro_oauth(400, "unauthorized_client",
                                   "AADSTS65001: The user or administrator has not consented.")

        if campos.get("client_id", [""])[0] != CLIENT_ID:
            return self.erro_oauth(400, "invalid_request",
                                   "AADSTS900023: Application with identifier was not found.")
        if campos.get("client_secret", [""])[0] != CLIENT_SECRET:
            return self.erro_oauth(401, "invalid_client",
                                   "AADSTS7000215: Invalid client secret provided.")
        if campos.get("grant_type", [""])[0] != "client_credentials":
            return self.erro_oauth(400, "unsupported_grant_type", "grant_type invalido.")

        self.responder(200, {
            "token_type": "Bearer",
            "expires_in": 3599,
            "ext_expires_in": 3599,
            "access_token": TOKEN,
        })

    def rota_subscription_start(self):
        if not self.token_valido():
            return
        tipo = parse_qs(urlparse(self.path).query).get("contentType", ["?"])[0]

        if tipo in estado["subscriptions"]:
            return self.responder(400, {
                "error": {
                    "code": "AF20024",
                    "message": "The subscription is already enabled. No property change.",
                }
            })

        estado["subscriptions"].add(tipo)
        self.responder(200, {"contentType": tipo, "status": "enabled"})

    def rota_content(self, parametros):
        if not self.token_valido():
            return

        if estado["cenario"] == "throttle" and estado["throttle_restantes"] > 0:
            estado["throttle_restantes"] -= 1
            return self.responder(429, {"error": {"code": "TooManyRequests"}},
                                  cabecalhos={"Retry-After": "1"})

        if estado["cenario"] == "vazio":
            return self.responder(200, [])

        tipo = parametros.get("contentType", ["Audit.AzureActiveDirectory"])[0]
        agora = datetime.now(timezone.utc)

        def ler(nome, padrao):
            valor = parametros.get(nome, [None])[0]
            if not valor:
                return padrao
            try:
                return datetime.strptime(valor[:19], "%Y-%m-%dT%H:%M:%S").replace(
                    tzinfo=timezone.utc
                )
            except ValueError:
                return padrao

        inicio = ler("startTime", agora - timedelta(hours=1))
        fim = ler("endTime", agora)

        todos = blobs_no_intervalo(inicio, fim, tipo)
        pagina = int(parametros.get("_pagina", ["0"])[0])
        recorte = todos[pagina * BLOBS_POR_PAGINA : (pagina + 1) * BLOBS_POR_PAGINA]

        cabecalhos = {}
        if len(todos) > (pagina + 1) * BLOBS_POR_PAGINA:
            cabecalhos["NextPageUri"] = (
                "http://%s/api/v1.0/%s/activity/feed/subscriptions/content"
                "?contentType=%s&_pagina=%d" % (HOST_PUBLICO, TENANT_ID, tipo, pagina + 1)
            )

        self.responder(200, recorte, cabecalhos=cabecalhos)

    def rota_graph(self, caminho):
        if not self.token_valido():
            return

        if estado["cenario"] == "graph-403":
            return self.responder(403, {
                "error": {
                    "code": "Authorization_RequestDenied",
                    "message": "Insufficient privileges to complete the operation.",
                }
            })

        # [NOVO] Rota oficial do Microsoft Graph para Sign-in Logs com geolocalizacao nativa
        if caminho.endswith("/auditLogs/signIns"):
            return self.responder(200, eventos_graph_signins())

        if "getEmailActivityCounts" in caminho:
            if "application/json" in self.path:
                return self.responder(400, {
                    "error": {
                        "code": "UnknownError",
                        "message": '{"Message":"JSON format is not supported."}',
                    }
                })
            return self.responder(200, relatorio_de_email(), tipo="application/octet-stream")

        if re.search(r"/users/\$count$", caminho):
            return self.responder(200, "2847", tipo="text/plain")

        if caminho.endswith("/admin/serviceAnnouncement/healthOverviews"):
            return self.responder(200, service_health())

        self.responder(404, {"error": {"code": "ResourceNotFound", "message": caminho}})

    def rota_loki_push(self):
        corpo = self.corpo_recebido()
        try:
            entradas = sum(len(s.get("values", [])) for s in json.loads(corpo)["streams"])
        except (ValueError, KeyError):
            entradas = 0
        estado["logs_recebidos"] += entradas
        auth = "com basic auth" if self.headers.get("Authorization") else "sem auth"
        print("[mock] push recebido: %d entradas, %s (total %d)"
              % (entradas, auth, estado["logs_recebidos"]), flush=True)
        self.responder(204, "")

    def rota_control(self, caminho):
        partes = [p for p in caminho.split("/") if p]

        if len(partes) == 1:
            return self.responder(200, {
                "cenario": estado["cenario"],
                "cenarios_disponiveis": CENARIOS,
                "subscriptions": sorted(estado["subscriptions"]),
                "requisicoes": estado["requisicoes"],
                "logs_recebidos": estado["logs_recebidos"],
            })

        if len(partes) >= 2 and partes[1] == "reset":
            estado.update(cenario="normal", throttle_restantes=0,
                          requisicoes=0, logs_recebidos=0)
            estado["subscriptions"] = set()
            return self.responder(200, {"ok": True, "cenario": "normal"})

        if len(partes) >= 3 and partes[1] == "cenario":
            nome = partes[2]
            if nome not in CENARIOS:
                return self.responder(400, {"error": "cenario desconhecido",
                                            "disponiveis": sorted(CENARIOS)})
            estado["cenario"] = nome
            estado["throttle_restantes"] = 2 if nome == "throttle" else 0
            return self.responder(200, {"ok": True, "cenario": nome,
                                        "descricao": CENARIOS[nome]})

        self.responder(404, {"error": "rota de controle invalida"})


HOST_PUBLICO = os.environ.get("MOCK_HOST_PUBLICO", "127.0.0.1:%d" % PORTA)


if __name__ == "__main__":
    print("Mock das APIs da Microsoft em http://0.0.0.0:%d" % PORTA, flush=True)
    print("  tenant : %s" % TENANT_ID, flush=True)
    print("  cenario: %s  (troque em POST /_control/cenario/<nome>)" % estado["cenario"],
          flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORTA), Handler).serve_forever()