# Lab Cloud — Observability & Kubernetes (K3s) Knowledge Base

Repositório técnico oficial contendo a arquitetura, manifestos Kubernetes (K3s), configurações como código, microsserviços instrumentados, mocks de provedores e pipelines de observabilidade do ambiente **Lab Cloud**.

O ambiente opera sob uma **arquitetura híbrida moderna, resiliente e otimizada**:
- **Zero consumo de cota de Remote Write**: As métricas são armazenadas localmente no **Prometheus (K3s)** e consultadas sob demanda pelo **Grafana Cloud** via **Grafana Private Data Source Connect (PDC)**.
- **Telemetria SecOps (Trend Micro Vision One & Palo Alto Cortex XSIAM)**: Simulação e coleta contínua de postura **ZTSA** (máquinas com Risk Score alto nos últimos 30 dias), saúde de Endpoints, alertas XDR e indicadores **SOC do Cortex XSIAM** (Total de eventos, tratados por IA vs tratados manualmente pelo analista SOC).
- **Telemetria de IA & Antigravity (OTLP)**: Coleta automática de consumo de tokens (`input`, `output`, `thoughts`, `total`), modelo utilizado e erros de quota, enviando diretamente para o **Grafana Cloud OTLP Gateway** via **Grafana Alloy** e armazenando no **Prometheus**.
- **Logs e Auditoria Microsoft 365**: O **Grafana Alloy** unifica a coleta de logs dos pods e os eventos do Office 365 (com geolocalização `Country`, `City`, `Latitude`, `Longitude` e simulação dinâmica periódica de falhas por país), despachando para o **Loki Cloud**.
- **Traces Distribuídos**: Exportação OTLP para o **Tempo Cloud**.

---

## 🏛️ Arquitetura do Cluster K3s

```text
K3S CLUSTER
│
└── NODE-01 (Ubuntu Server - 192.168.0.208)
    │
    ├── NAMESPACE: default
    │   └── Pod: grafana-pdc-agent          (Túnel seguro PDC para queries do Grafana Cloud)
    │
    ├── NAMESPACE: monitoring
    │   ├── Pod: prometheus                 (Armazenamento local de métricas | Porta 9090 - NodePort 30090)
    │   │                                   └── Data Source no Grafana Cloud: http://prometheus.monitoring.svc.cluster.local:9090
    │   ├── Pod: grafana                    (Dashboards locais OSS | Porta 3000 - NodePort 30300)
    │   ├── Pod: zabbix-server              (Servidor Zabbix | Porta 10051 - NodePort 30051)
    │   ├── Pod: zabbix-web                 (Frontend Zabbix | Porta 8080 - NodePort 30080)
    │   ├── Pod: zabbix-agent               (DaemonSet em todos os Nodes | Porta 10050)
│   └── Pod: kube-state-metrics         (Saúde de Pods, Deployments & Nodes K8s | Porta 8080)
    │
    ├── NAMESPACE: database
    │   ├── Pod: postgresql                 (Porta 5432 - ClusterIP)
    │   └── Pod: pgadmin                    (Porta 80 / NodePort 30550)
    │
    ├── NAMESPACE: logging
    │   └── Pod: loki                       (Loki local | Porta 3100 / NodePort 30100)
    │
    ├── NAMESPACE: observability
    │   ├── Pod: grafana-alloy              (Agente OTLP, Loki Cloud e Tempo Cloud | Portas 12345, 9999, 4317, 4318)
    │   └── Pod: antigravity-exporter       (Telemetria de Tokens & Modelos Antigravity | Porta 9125 - NodePort 30925)
    │
    ├── NAMESPACE: applications
    │   ├── Pod: api-flask                  (Microsserviço com rotas e métricas | Porta 5000 / NodePort 30500)
    │   ├── Pod: api-coleta-akamai          (Akamai Exporter | Porta 9110 / NodePort 30911)
    │   ├── Pod: api-coleta-m365            (M365 Exporter & Auditoria | Porta 9115 / NodePort 30915)
    │   └── Pod: api-coleta-secops          (Vision One & Cortex XSIAM Exporter | Porta 9120 / NodePort 30920)
    │
    └── NAMESPACE: simulations
        ├── Pod: mock-akamai                (Simulação CDN Akamai | Porta 8080)
        ├── Pod: mock-m365                  (Simulação Microsoft 365 com GeoIP & Falhas Dinâmicas | Porta 8080)
        ├── Pod: mock-secops                (Simulação Trend Micro Vision One & Palo Alto Cortex XSIAM | Porta 8080)
        ├── Pod: gta-banks-simulator        (Simulador Bancário GTA -> PostgreSQL bancos_gta)
        └── Pod: traffic-generator          (Worker contínuo de simulação de carga e spikes)
```

---

## 🛡️ SecOps: Trend Micro Vision One & Palo Alto Cortex XSIAM

O módulo SecOps (`secops-grafana-mock` e `secops-exporter`) simula as APIs oficiais do **Trend Micro Vision One v3.0** e **Palo Alto Cortex XSIAM v1**, exportando métricas para o Prometheus (`:9120` / NodePort `30920`) e eventos para o Loki (`job="secops-audit"`):

### 1. Métricas Principais Exportadas
* **ZTSA & Endpoints (Trend Micro Vision One):**
  * `visionone_ztsa_high_risk_devices_total{window="30d"}`: Número de máquinas com **Risk Score alto** nos últimos 30 dias.
  * `visionone_ztsa_devices_evaluated_total{risk_level="high|medium|low", window="30d"}`: Total de dispositivos avaliados pelo ZTSA por faixa de risco.
  * `visionone_endpoints_total{status="online|offline"}`: Inventário de endpoints gerenciados.
  * `visionone_endpoints_isolated_total` e `visionone_endpoints_outdated_total`: Endpoints isolados e com agente desatualizado.
  * `visionone_alerts_total{severity="critical|high|medium|low"}`: Alertas Workbench XDR nos últimos 30 dias.
* **SOC (Palo Alto Cortex XSIAM):**
  * `xsiam_events_total{window="30d"}`: **XSIAM Total de eventos** detectados nos últimos 30 dias.
  * `xsiam_events_ai_handled_total{window="30d"}`: **XSIAM Total de eventos (IA)** tratados automaticamente pela IA do XSIAM.
  * `xsiam_events_manual_handled_total{window="30d"}`: **XSIAM Total de eventos (Manual)** tratados pelo analista do SOC.
  * `xsiam_events_by_handler_total{handler="ai|manual", label="IA XSIAM|Analista SOC"}`: Série agrupada para gráficos comparativos de automação do SOC.

---

## 🤖 Telemetria Antigravity & LLM (OTLP Gateway)

O ambiente monitora ativamente as interações e execuções da inteligência artificial **Antigravity**:

### 1. Métricas Coletadas
* **`antigravity_token_usage_total{model, token_type}`**: Total de tokens consumidos categorizados por modelo e tipo (`input`, `output`, `thoughts`, `cached`, `tool`, `total`).
* **`antigravity_requests_total{model, status}`**: Total de chamadas executadas com sucesso ou falha.
* **`antigravity_errors_total{error_type}`**: Monitoramento de esgotamento de quota (`quota_exhausted`) e erros de API (`api_error`).
* **`antigravity_sessions_total`**: Contagem de sessões ativas do agente.

### 2. Fluxo de Exportação Duplo
1. **OTLP Gateway (Grafana Cloud)**:
   * O pod `antigravity-exporter` envia telemetria via OTLP HTTP para `http://127.0.0.1:30318/v1/metrics`.
   * O **Grafana Alloy** autentica e despacha os dados para `https://otlp-gateway-prod-sa-east-1.grafana.net/otlp`.
2. **Prometheus Local (Grafana PDC)**:
   * O endpoint `http://127.0.0.1:30925/metrics` é raspado pelo Prometheus local a cada 15s e consultado diretamente pelo Grafana Cloud via túnel seguro **PDC**.

---

## 🌐 Estratégia de Otimização: Grafana Cloud via PDC

Para evitar custos e consumo da cota de **Remote Write** do Grafana Cloud:
1. **O Prometheus local** coleta e armazena todas as séries temporais dos containers, microsserviços e coletores dentro da VM Linux.
2. O **Grafana PDC Agent** estabelece um túnel reverso seguro para o endpoint `private-datasource-connect-prod-sa-east-1.grafana.net`.
3. No **Grafana Cloud**, o Data Source do Prometheus aponta diretamente para o DNS interno do cluster:
   ```text
   http://prometheus.monitoring.svc.cluster.local:9090
   ```
4. **Resultado**: Os dashboards do Grafana Cloud consultam os dados diretamente no Prometheus local em tempo real, gastando **zero cota de Remote Write**.

---

## 📂 Estrutura de Diretórios do Projeto

```text
lab-cloud/
├── k8s/
│   ├── 00-namespaces.yaml           # Criação dos 6 namespaces isolados
│   ├── 01-database.yaml             # PostgreSQL com PVC dedicado e pgAdmin
│   ├── 02-logging.yaml              # Grafana Loki local com PVC e ConfigMap
│   ├── 03-simulations.yaml          # Mocks Akamai, M365 e Traffic Generator
│   ├── 04-applications.yaml         # API Flask, Akamai Exporter e M365 Exporter
│   ├── 05-monitoring.yaml           # Prometheus local (com PVC) e Zabbix
│   ├── 06-observability-alloy.yaml  # Grafana Alloy (Loki Cloud + OTLP Gateway)
│   ├── 07-grafana-pdc.yaml          # Deployment do Grafana PDC Agent
│   ├── 08-antigravity-exporter.yaml # Exporter OTLP & Prometheus para Antigravity
│   ├── 09-secops.yaml               # Mock & Exporter SecOps (Vision One & Cortex XSIAM)
│   ├── 10-gta-banks.yaml            # Simulador Bancário GTA (Shorefront, Fleecabank, Lombank -> PostgreSQL)
│   └── 11-kube-state-metrics.yaml   # Métricas de saúde de Cluster & Multi-Node (Kube-State-Metrics)
├── app/                             # Código-fonte da Custom API Flask
├── antigravity-exporter/            # Coletor de telemetria e tokens da Antigravity
├── m365-exporter/                   # Coletor de métricas e auditoria do M365 (v1 e v2)
├── m365-mock/                       # Simulador das APIs do Microsoft 365 (v1 e v2)
├── secops-exporter/                 # Coletor Python containerizado (Vision One & XSIAM)
├── secops-grafana-mock/             # Pacote completo Mock + Scripts PowerShell SecOps
├── traffic-generator/               # Código-fonte do gerador de carga e spikes
├── k6/                              # Scripts de teste de carga K6
└── README.md                        # Documentação da arquitetura e operação
```

---

## ⚡ Como Implantar e Operar o Cluster

### 1. Aplicação dos Manifestos
Para subir todo o ecossistema com um único comando:

```bash
kubectl apply -f k8s/
```

Verifique se todos os pods estão saudáveis:

```bash
kubectl get pods -A
```

---

## 🔍 Endpoints de Teste e Validação

- **Métricas SecOps (Vision One & Cortex XSIAM):**
  ```bash
  curl http://<IP_HOST>:30920/metrics | grep -E "visionone_|xsiam_"
  ```
- **Telemetria Antigravity:**
  ```bash
  curl http://<IP_HOST>:30925/metrics | grep antigravity
  ```
- **Prometheus Local:**
  ```bash
  curl http://<IP_HOST>:30090/api/v1/targets
  ```
- **Métricas do Akamai Exporter:**
  ```bash
  curl http://<IP_HOST>:30911/metrics
  ```
- **Métricas do Microsoft 365 Exporter:**
  ```bash
  curl http://<IP_HOST>:30915/metrics
  ```
- **API de Pedidos (Flask + PostgreSQL):**
  ```bash
  curl http://<IP_HOST>:30500/api/pedidos
  ```
- **Painel de Controle do Grafana Alloy:**
  Acesse `http://<IP_HOST>:31234` para visualizar os componentes ativos do Alloy.

---

## 📦 Módulos Microsoft 365 (Versões Padrão e Atualização)

O repositório disponibiliza a versão estável como padrão e a versão v2 como atualização opcional:

| Módulo | Versão Padrão (Estável) | Versão Atualizada (v2) | Principais Recursos da v2 |
| :--- | :--- | :--- | :--- |
| **M365 Exporter** | `m365-exporter/exporter.py` | `m365-exporter/exporter_v2.py` | Suporte híbrido ao Microsoft Graph API (`/v1.0/auditLogs/signIns`), labels `city`, `lat`, `lon` e `error_code` para o Grafana Geomap e flag `USE_REAL_AZURE` para alternar direto para produção. |
| **M365 Mock** | `m365-mock/app.py` | `m365-mock/app_v2.py` | Rota nativa do Entra ID com geração contínua de cidades globais, coordenadas geográficas e simulação dinâmica e periódica de falhas por país (alternando países com taxa ≥ 20% a cada ciclo). |

---

## 🛡️ Boas Práticas e Segurança
- Nenhum segredo ou credencial sensível é armazenado em código versionado (uso de Secrets e placeholders `<GRAFANA_PDC_TOKEN>`, `<GRAFANA_CLOUD_API_TOKEN>`).
- Consultas externas da nuvem ocorrem exclusivamente através do canal criptografado do PDC, sem necessidade de expor o Prometheus na Internet pública.
