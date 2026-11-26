"""
Mock das APIs de SecOps usadas pelo coletor Trend Micro Vision One e Palo Alto Cortex XSIAM.

Responde no mesmo formato das APIs reais:
  - Trend Micro Vision One (API v3.0):
      * /v3.0/eiqs/endpoints                 (inventario e saude de endpoints)
      * /v3.0/workbench/alerts               (alertas XDR por severidade)
      * /v3.0/ztsa/riskAssessments/devices   (ZTSA - maquinas com Risk Score nos ultimos 30 dias)
  - Palo Alto Cortex XSIAM (Public API v1):
      * /public_api/v1/incidents/get_incidents (eventos/incidentes 30d: Total, tratados por IA e Manual pelo SOC)

Cenarios de teste sao trocados em tempo de execucao pelo endpoint /_control,
sem reiniciar o container.

Somente biblioteca padrao do Python: a imagem nao precisa de pip install.
"""

import json
import os
import random
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORTA            = int(os.environ.get("MOCK_PORT", "8080"))
V1_API_TOKEN     = os.environ.get("V1_API_TOKEN", "v1-mock-token-de-teste")
XSIAM_API_KEY    = os.environ.get("XSIAM_API_KEY", "xsiam-mock-key-de-teste")
XSIAM_API_KEY_ID = os.environ.get("XSIAM_API_KEY_ID", "1")
DURACAO_CICLO_SEG = int(os.environ.get("MOCK_CICLO_SEG", "180"))

CENARIOS = {
    "normal":   "Vision One (Endpoints & ZTSA) e Cortex XSIAM operando normalmente com variacao realista.",
    "ataque":   "Pico de incidente: aumento de maquinas com Risk Score alto no ZTSA e surto de eventos no XSIAM.",
    "vazio":    "APIs respondem 200 OK com listas vazias (0 eventos e 0 maquinas em risco).",
    "throttle": "Primeiras chamadas respondem 429 Too Many Requests, depois normalizam.",
    "auth-401": "Falha de autenticacao (token Vision One ou API Key XSIAM invalidos).",
    "perm-403": "Falha de permissao 403 Forbidden (role insuficiente na API).",
}

estado = {
    "cenario": "normal",
    "throttle_restantes": 0,
    "requisicoes": 0,
    "logs_recebidos": 0,
}

HOSTNAMES_MOCK = [
    ("SRV-AD-DC01",      "Windows Server 2022", "Server"),
    ("SRV-SQL-PROD01",   "Windows Server 2022", "Server"),
    ("SRV-APP-FIN02",    "Windows Server 2019", "Server"),
    ("SRV-WEB-DMZ01",    "Ubuntu 24.04 LTS",    "Server"),
    ("SRV-K3S-NODE01",   "Ubuntu 25.04",        "Server"),
    ("WKS-FIN-014",      "Windows 11 Pro",      "Workstation"),
    ("WKS-FIN-022",      "Windows 11 Pro",      "Workstation"),
    ("WKS-HR-008",       "Windows 11 Pro",      "Workstation"),
    ("WKS-DEV-031",      "Windows 11 Enterprise", "Workstation"),
    ("WKS-DEV-045",      "macOS Sonoma",        "Workstation"),
    ("WKS-EXEC-002",     "Windows 11 Pro",      "Workstation"),
    ("WKS-SALES-019",    "Windows 10 Pro",      "Workstation"),
    ("WKS-SOC-005",      "Windows 11 Enterprise", "Workstation"),
    ("WKS-MKT-012",      "Windows 10 Pro",      "Workstation"),
    ("WKS-ENG-027",      "Ubuntu 22.04 LTS",    "Workstation"),
    ("WKS-LOG-009",      "Windows 10 Pro",      "Workstation"),
    ("WKS-JUR-004",      "Windows 11 Pro",      "Workstation"),
    ("WKS-SUP-018",      "Windows 11 Pro",      "Workstation"),
]


def semente_ciclo():
    return int(time.time() // DURACAO_CICLO_SEG)


def gerar_ztsa_devices():
    """Gera lista de dispositivos avaliados pelo ZTSA nos ultimos 30 dias com Risk Score."""
    if estado["cenario"] == "vazio":
        return {"items": [], "totalCount": 0, "highRiskCount30d": 0}

    rng = random.Random(semente_ciclo())
    agora = datetime.now(timezone.utc)

    # Em cenario normal: entre 14 e 28 maquinas com Risk Score alto (>= 70) nos ultimos 30 dias
    # Em cenario ataque: entre 35 e 58 maquinas com Risk Score alto
    if estado["cenario"] == "ataque":
        qtd_high = rng.randint(35, 58)
        qtd_med  = rng.randint(40, 65)
        qtd_low  = rng.randint(180, 220)
    else:
        qtd_high = rng.randint(14, 28)
        qtd_med  = rng.randint(30, 50)
        qtd_low  = rng.randint(210, 260)

    items = []
    # Gera itens representativos com Risk Score Alto (>= 70) nos ultimos 30 dias
    for i in range(qtd_high):
        host_base, os_name, tipo = HOSTNAMES_MOCK[i % len(HOSTNAMES_MOCK)]
        hostname = f"{host_base}-{i+1:02d}"
        score = rng.randint(72, 96)
        dias_atras = rng.randint(0, 29)
        avaliado_em = (agora - timedelta(days=dias_atras, hours=rng.randint(0, 23))).strftime("%Y-%m-%dT%H:%M:%SZ")
        items.append({
            "deviceGuid": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"ztsa-high-{hostname}")),
            "deviceName": hostname,
            "osName": os_name,
            "deviceType": tipo,
            "riskScore": score,
            "riskLevel": "high",
            "riskFactors": [
                "Unpatched CVE detected",
                "Anomalous lateral movement attempt",
                "Zero Trust policy violation"
            ],
            "lastEvaluatedDateTime": avaliado_em,
            "withinLast30Days": True
        })

    return {
        "windowDays": 30,
        "totalCount": qtd_high + qtd_med + qtd_low,
        "highRiskCount30d": qtd_high,
        "mediumRiskCount30d": qtd_med,
        "lowRiskCount30d": qtd_low,
        "items": items
    }


def gerar_endpoints_v1():
    """Gera inventario e status dos endpoints do Trend Micro Vision One."""
    if estado["cenario"] == "vazio":
        return {"items": [], "summary": {"online": 0, "offline": 0, "outdated": 0, "isolated": 0}}

    rng = random.Random(semente_ciclo() + 10)
    if estado["cenario"] == "ataque":
        online   = rng.randint(310, 330)
        offline  = rng.randint(18, 28)
        outdated = rng.randint(15, 25)
        isolated = rng.randint(4, 9)
    else:
        online   = rng.randint(325, 345)
        offline  = rng.randint(6, 14)
        outdated = rng.randint(5, 11)
        isolated = rng.randint(1, 3)

    return {
        "summary": {
            "total": online + offline,
            "online": online,
            "offline": offline,
            "outdated": outdated,
            "isolated": isolated
        }
    }


def gerar_alertas_v1():
    """Gera contagem de alertas Workbench XDR nos ultimos 30 dias."""
    if estado["cenario"] == "vazio":
        return {"summary": {"critical": 0, "high": 0, "medium": 0, "low": 0}}

    rng = random.Random(semente_ciclo() + 20)
    if estado["cenario"] == "ataque":
        crit = rng.randint(8, 16)
        high = rng.randint(24, 42)
        med  = rng.randint(60, 95)
        low  = rng.randint(110, 160)
    else:
        crit = rng.randint(1, 4)
        high = rng.randint(9, 18)
        med  = rng.randint(35, 58)
        low  = rng.randint(80, 120)

    return {
        "windowDays": 30,
        "summary": {
            "critical": crit,
            "high": high,
            "medium": med,
            "low": low
        }
    }


def gerar_xsiam_eventos():
    """Gera estatisticas e eventos do Palo Alto Cortex XSIAM nos ultimos 30 dias:
      - Total de eventos detectados nos ultimos 30 dias
      - Total de eventos tratados pela IA do XSIAM
      - Total de eventos tratados manualmente pelo analista do SOC
    """
    if estado["cenario"] == "vazio":
        return {
            "reply": {
                "window_days": 30,
                "total_count": 0,
                "ai_handled_count": 0,
                "manual_handled_count": 0,
                "pending_count": 0,
                "incidents": []
            }
        }

    rng = random.Random(semente_ciclo() + 30)
    agora = datetime.now(timezone.utc)

    if estado["cenario"] == "ataque":
        total_eventos = rng.randint(2400, 3100)
        # No ataque, IA trata ~72% a 78% e o analista SOC trata ~20% a 25%
        pct_ia = rng.uniform(0.72, 0.78)
        pct_manual = rng.uniform(0.20, 0.25)
    else:
        total_eventos = rng.randint(1450, 1850)
        # Em operacao normal, IA do XSIAM trata ~80% a 86% dos eventos e o analista SOC trata o restante
        pct_ia = rng.uniform(0.80, 0.86)
        pct_manual = 1.0 - pct_ia

    tratados_ia = int(round(total_eventos * pct_ia))
    tratados_manual = int(round(total_eventos * pct_manual))
    # Garante coerencia matematica exata: IA + Manual == Total (ou Pending se sobrar)
    if tratados_ia + tratados_manual > total_eventos:
        tratados_manual = total_eventos - tratados_ia
    pendentes = max(0, total_eventos - (tratados_ia + tratados_manual))

    # Se o cliente quiser que Total == IA + Manual exatamente:
    if pendentes > 0 and estado["cenario"] == "normal":
        tratados_manual += pendentes
        pendentes = 0

    amostra_incidentes = []
    categorias = [
        ("Credential Dumping Attempt", "HIGH", "XSIAM_AI", "Automated Playbook: Isolate & Reset Password"),
        ("Suspicious PowerShell Execution", "MEDIUM", "XSIAM_AI", "Automated Playbook: Quarantine Process"),
        ("Brute Force Authentication", "MEDIUM", "XSIAM_AI", "Automated Playbook: Block Source IP"),
        ("Lateral Movement via SMB", "HIGH", "SOC_ANALYST", "Manual Investigation & Containment by Tier 2"),
        ("Data Exfiltration Anomaly", "CRITICAL", "SOC_ANALYST", "Manual Deep Forensics & DLP Block"),
        ("Malware Behavioral Detection", "HIGH", "XSIAM_AI", "Automated Playbook: Kill & Remediate"),
    ]
    for idx, (titulo, sev, handler, acao) in enumerate(categorias):
        amostra_incidentes.append({
            "incident_id": f"XSIAM-{semente_ciclo()}-{idx+101}",
            "creation_time": (agora - timedelta(minutes=idx * 7)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "description": titulo,
            "severity": sev,
            "status": "resolved_auto" if handler == "XSIAM_AI" else "resolved_manual",
            "handled_by": handler,
            "resolution_comment": acao
        })

    return {
        "reply": {
            "window_days": 30,
            "total_count": total_eventos,
            "ai_handled_count": tratados_ia,
            "manual_handled_count": tratados_manual,
            "pending_count": pendentes,
            "incidents": amostra_incidentes
        }
    }


class MockSecOpsHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[mock-secops] {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}")

    def responder(self, status, corpo):
        payload = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def checar_cenario_erro(self):
        if estado["cenario"] == "auth-401":
            self.responder(401, {"error": {"code": "Unauthorized", "message": "Invalid API token or API key."}})
            return True
        if estado["cenario"] == "perm-403":
            self.responder(403, {"error": {"code": "Forbidden", "message": "Insufficient permissions for this resource."}})
            return True
        if estado["throttle_restantes"] > 0:
            estado["throttle_restantes"] -= 1
            self.send_response(429)
            self.send_header("Retry-After", "2")
            self.end_headers()
            return True
        return False

    def do_GET(self):
        estado["requisicoes"] += 1
        parsed = urlparse(self.path)
        caminho = parsed.path

        if caminho in ["/", "/health", "/_control/status"]:
            return self.responder(200, {
                "service": "secops-grafana-mock",
                "status": "ok",
                "estado": estado,
                "cenarios_disponiveis": CENARIOS
            })

        if self.checar_cenario_erro():
            return

        # Rotas Trend Micro Vision One
        if caminho.endswith("/v3.0/ztsa/riskAssessments/devices") or caminho.endswith("/ztsa/devices"):
            return self.responder(200, gerar_ztsa_devices())

        if caminho.endswith("/v3.0/eiqs/endpoints") or caminho.endswith("/endpoints"):
            return self.responder(200, gerar_endpoints_v1())

        if caminho.endswith("/v3.0/workbench/alerts") or caminho.endswith("/alerts"):
            return self.responder(200, gerar_alertas_v1())

        # Rota GET alternativa para XSIAM
        if caminho.endswith("/public_api/v1/incidents/summary") or caminho.endswith("/xsiam/events"):
            return self.responder(200, gerar_xsiam_eventos())

        return self.responder(404, {"error": f"Rota nao encontrada: {caminho}"})

    def do_POST(self):
        estado["requisicoes"] += 1
        parsed = urlparse(self.path)
        caminho = parsed.path

        # Controle de cenarios em tempo de execucao
        if caminho.startswith("/_control/cenario/"):
            novo = caminho.split("/")[-1].strip().lower()
            if novo not in CENARIOS:
                return self.responder(400, {"error": f"Cenario invalido. Use um de: {list(CENARIOS.keys())}"})
            estado["cenario"] = novo
            if novo == "throttle":
                estado["throttle_restantes"] = 2
            return self.responder(200, {"cenario_atual": novo, "descricao": CENARIOS[novo]})

        # Mock receptor do Loki
        if caminho == "/loki/api/v1/push":
            length = int(self.headers.get("Content-Length", "0"))
            if length > 0:
                _ = self.rfile.read(length)
            estado["logs_recebidos"] += 1
            self.send_response(204)
            self.end_headers()
            return

        if self.checar_cenario_erro():
            return

        # Rota oficial Palo Alto Cortex XSIAM (POST)
        if caminho.endswith("/public_api/v1/incidents/get_incidents"):
            length = int(self.headers.get("Content-Length", "0"))
            if length > 0:
                _ = self.rfile.read(length)
            return self.responder(200, gerar_xsiam_eventos())

        return self.responder(404, {"error": f"Rota POST nao encontrada: {caminho}"})


if __name__ == "__main__":
    servidor = ThreadingHTTPServer(("0.0.0.0", PORTA), MockSecOpsHandler)
    print(f"[mock-secops] Escutando em http://0.0.0.0:{PORTA} (cenario inicial: {estado['cenario']})", flush=True)
    servidor.serve_forever()
