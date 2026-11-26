import os
import sys
import time
import json
import logging
import requests
from datetime import datetime, timezone
from prometheus_client import start_http_server, Gauge

logging.basicConfig(
    stream=sys.stdout,
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%dT%H:%M:%SZ'
)
logger = logging.getLogger("secops-collector")

MOCK_BASE_URL = os.environ.get("MOCK_BASE_URL", "http://mock-secops.simulations.svc.cluster.local:8080")
V1_BASE_URL = os.environ.get("V1_BASE_URL", MOCK_BASE_URL)
V1_API_TOKEN = os.environ.get("V1_API_TOKEN", "v1-mock-token-de-teste")

XSIAM_BASE_URL = os.environ.get("XSIAM_BASE_URL", MOCK_BASE_URL)
XSIAM_API_KEY = os.environ.get("XSIAM_API_KEY", "xsiam-mock-key-de-teste")
XSIAM_API_KEY_ID = os.environ.get("XSIAM_API_KEY_ID", "1")

SCRAPE_INTERVAL = int(os.environ.get("SCRAPE_INTERVAL", "30"))
EXPORTER_PORT = int(os.environ.get("EXPORTER_PORT", "9120"))

ALLOY_LOKI_ENDPOINT = os.environ.get("ALLOY_LOKI_ENDPOINT", "http://grafana-alloy.observability.svc.cluster.local:9999/loki/api/v1/push")
LOKI_LOCAL_ENDPOINT = os.environ.get("LOKI_LOCAL_ENDPOINT", "http://loki.logging.svc.cluster.local:3100/loki/api/v1/push")

# ==============================================================================
# METRICAS PROMETHEUS - TREND MICRO VISION ONE (ZTSA & ENDPOINTS)
# ==============================================================================
METRIC_ZTSA_HIGH_RISK_30D = Gauge(
    "visionone_ztsa_high_risk_devices_total",
    "ZTSA - Numero de maquinas com Risk Score alto nos ultimos 30 dias.",
    ["window"]
)
METRIC_ZTSA_EVALUATED = Gauge(
    "visionone_ztsa_devices_evaluated_total",
    "Total de maquinas avaliadas pelo ZTSA nos ultimos 30 dias por nivel de risco.",
    ["risk_level", "window"]
)
METRIC_V1_ENDPOINTS = Gauge(
    "visionone_endpoints_total",
    "Total de endpoints gerenciados no Trend Micro Vision One por status.",
    ["status"]
)
METRIC_V1_ENDPOINTS_OUTDATED = Gauge(
    "visionone_endpoints_outdated_total",
    "Endpoints com agente Vision One desatualizado."
)
METRIC_V1_ENDPOINTS_ISOLATED = Gauge(
    "visionone_endpoints_isolated_total",
    "Endpoints isolados por resposta a incidente no Vision One."
)
METRIC_V1_ALERTS = Gauge(
    "visionone_alerts_total",
    "Total de alertas XDR no Trend Micro Vision One nos ultimos 30 dias por severidade.",
    ["severity"]
)

# ==============================================================================
# METRICAS PROMETHEUS - PALO ALTO CORTEX XSIAM (SOC)
# ==============================================================================
METRIC_XSIAM_TOTAL = Gauge(
    "xsiam_events_total",
    "XSIAM Total de eventos - Numero total de eventos detectados nos ultimos 30 dias.",
    ["window"]
)
METRIC_XSIAM_AI = Gauge(
    "xsiam_events_ai_handled_total",
    "XSIAM Total de eventos (IA) - Numero de eventos tratados pela IA do XSIAM.",
    ["window"]
)
METRIC_XSIAM_MANUAL = Gauge(
    "xsiam_events_manual_handled_total",
    "XSIAM Total de eventos (Manual) - Numero de eventos tratados pelo analista do SOC.",
    ["window"]
)
METRIC_XSIAM_BY_HANDLER = Gauge(
    "xsiam_events_by_handler_total",
    "Eventos do Cortex XSIAM agrupados pelo responsavel pelo tratamento (IA vs Analista SOC).",
    ["handler", "label"]
)

# ==============================================================================
# SAUDE DO COLETOR
# ==============================================================================
METRIC_COLLECTOR_SUCCESS = Gauge(
    "secops_collector_success",
    "1 se o ciclo de coleta terminou sem erros.",
    ["collector"]
)
METRIC_COLLECTOR_LAST_RUN = Gauge(
    "secops_collector_last_run_timestamp_seconds",
    "Momento do ultimo ciclo de coleta.",
    ["collector"]
)


def send_logs_to_loki(records, source_system):
    if not records:
        return
    ns = str(int(time.time() * 1e9))
    values = [[ns, json.dumps(r, ensure_ascii=False)] for r in records]
    payload = {
        "streams": [
            {
                "stream": {
                    "job": "secops-audit",
                    "source": source_system,
                    "ambiente": "teste",
                    "origem": "secops-mock"
                },
                "values": values
            }
        ]
    }
    for url in [LOKI_LOCAL_ENDPOINT, ALLOY_LOKI_ENDPOINT]:
        try:
            requests.post(url, json=payload, timeout=4)
        except Exception:
            pass


def collect_vision_one():
    print("--- coletor-vision-one (Endpoints & ZTSA) ---", flush=True)
    headers = {"Authorization": f"Bearer {V1_API_TOKEN}"}
    now_ts = int(time.time())
    falhou = False

    try:
        # 1. ZTSA High Risk Devices (ultimos 30 dias)
        r_ztsa = requests.get(f"{V1_BASE_URL}/v3.0/ztsa/riskAssessments/devices", headers=headers, timeout=10)
        r_ztsa.raise_for_status()
        ztsa_data = r_ztsa.json()

        high_30d = float(ztsa_data.get("highRiskCount30d", 0))
        med_30d  = float(ztsa_data.get("mediumRiskCount30d", 0))
        low_30d  = float(ztsa_data.get("lowRiskCount30d", 0))

        METRIC_ZTSA_HIGH_RISK_30D.labels(window="30d").set(high_30d)
        METRIC_ZTSA_EVALUATED.labels(risk_level="high", window="30d").set(high_30d)
        METRIC_ZTSA_EVALUATED.labels(risk_level="medium", window="30d").set(med_30d)
        METRIC_ZTSA_EVALUATED.labels(risk_level="low", window="30d").set(low_30d)

        # Envia amostra das maquinas de risco alto para o Loki
        items = ztsa_data.get("items", [])[:5]
        if items:
            send_logs_to_loki(items, "trendmicro-visionone-ztsa")

        # 2. Endpoints
        r_ep = requests.get(f"{V1_BASE_URL}/v3.0/eiqs/endpoints", headers=headers, timeout=10)
        r_ep.raise_for_status()
        ep_sum = r_ep.json().get("summary", {})
        METRIC_V1_ENDPOINTS.labels(status="online").set(float(ep_sum.get("online", 0)))
        METRIC_V1_ENDPOINTS.labels(status="offline").set(float(ep_sum.get("offline", 0)))
        METRIC_V1_ENDPOINTS_OUTDATED.set(float(ep_sum.get("outdated", 0)))
        METRIC_V1_ENDPOINTS_ISOLATED.set(float(ep_sum.get("isolated", 0)))

        # 3. Workbench Alerts
        r_al = requests.get(f"{V1_BASE_URL}/v3.0/workbench/alerts", headers=headers, timeout=10)
        r_al.raise_for_status()
        al_sum = r_al.json().get("summary", {})
        for sev in ["critical", "high", "medium", "low"]:
            METRIC_V1_ALERTS.labels(severity=sev).set(float(al_sum.get(sev, 0)))

        logger.info(
            f"[Vision One] ZTSA High Risk (30d): {int(high_30d)} maquinas | "
            f"Endpoints Online: {ep_sum.get('online')}, Isolados: {ep_sum.get('isolated')} | "
            f"Alertas Criticos: {al_sum.get('critical')}"
        )
    except Exception as e:
        logger.error(f"Falha ao coletar Trend Micro Vision One: {e}")
        falhou = True

    METRIC_COLLECTOR_SUCCESS.labels(collector="visionone").set(0.0 if falhou else 1.0)
    METRIC_COLLECTOR_LAST_RUN.labels(collector="visionone").set(now_ts)


def collect_cortex_xsiam():
    print("--- coletor-cortex-xsiam (SOC) ---", flush=True)
    headers = {
        "x-xdr-auth-id": str(XSIAM_API_KEY_ID),
        "Authorization": XSIAM_API_KEY,
        "Content-Type": "application/json"
    }
    now_ts = int(time.time())
    falhou = False

    try:
        r_xsiam = requests.post(
            f"{XSIAM_BASE_URL}/public_api/v1/incidents/get_incidents",
            headers=headers,
            json={"request_data": {"window_days": 30}},
            timeout=10
        )
        r_xsiam.raise_for_status()
        reply = r_xsiam.json().get("reply", {})

        total_ev  = float(reply.get("total_count", 0))
        ai_ev     = float(reply.get("ai_handled_count", 0))
        manual_ev = float(reply.get("manual_handled_count", 0))

        METRIC_XSIAM_TOTAL.labels(window="30d").set(total_ev)
        METRIC_XSIAM_AI.labels(window="30d").set(ai_ev)
        METRIC_XSIAM_MANUAL.labels(window="30d").set(manual_ev)

        METRIC_XSIAM_BY_HANDLER.labels(handler="ai", label="IA XSIAM").set(ai_ev)
        METRIC_XSIAM_BY_HANDLER.labels(handler="manual", label="Analista SOC").set(manual_ev)

        incidents = reply.get("incidents", [])
        if incidents:
            send_logs_to_loki(incidents, "paloalto-cortex-xsiam")

        logger.info(
            f"[Cortex XSIAM] Total de eventos (30d): {int(total_ev)} | "
            f"Tratados por IA: {int(ai_ev)} | Tratados Manual (SOC): {int(manual_ev)}"
        )
    except Exception as e:
        logger.error(f"Falha ao coletar Palo Alto Cortex XSIAM: {e}")
        falhou = True

    METRIC_COLLECTOR_SUCCESS.labels(collector="xsiam").set(0.0 if falhou else 1.0)
    METRIC_COLLECTOR_LAST_RUN.labels(collector="xsiam").set(now_ts)


def main():
    logger.info(f"Iniciando SecOps Exporter (Vision One & XSIAM) na porta {EXPORTER_PORT}...")
    start_http_server(EXPORTER_PORT)
    logger.info(f"Endpoint Prometheus ativo em http://0.0.0.0:{EXPORTER_PORT}/metrics")

    while True:
        collect_vision_one()
        collect_cortex_xsiam()
        time.sleep(SCRAPE_INTERVAL)


if __name__ == "__main__":
    main()
