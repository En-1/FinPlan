# Раздел архитектора: MCP для наблюдаемости

> **КОПИЯ СТАНДАРТА.** Канон — `standarts/docs/roles/architect-observability-mcp.md`; при расхождении
> главнее канон. Обновляет мета-чат при раскатке, руками этот файл не правим.

Документ фиксирует архитектурную схему для MCP, через которые ИИ-агент может читать сигналы наблюдаемости: метрики, логи, трейсы, дашборды и алерты. Это дополняет общий стандарт [observability.md](../process/observability.md) и эксплуатационный runbook [mcp-installation.md](../process/mcp-installation.md).

## Задача архитектора

Архитектор отвечает за то, чтобы LLM-агент мог безопасно анализировать состояние сервисов, но не мог менять прод-инфраструктуру.

Минимальная модель:

- общий стек наблюдаемости уже существует отдельно от продуктовых проектов;
- `observability-mcp` разворачивается рядом с этим стеком или в том же закрытом контуре;
- MCP имеет только read-only доступ к Prometheus/VictoriaMetrics, Loki/ELK, Tempo/Jaeger, Grafana и Alertmanager;
- наружу для клиентов открывается только HTTPS/SSE через reverse proxy с auth;
- токены Grafana, Alertmanager и других систем хранятся только на сервере MCP.

## Что должен уметь observability MCP

Минимальный набор инструментов:

| Инструмент | Назначение |
|---|---|
| `query_metrics` | Выполнить PromQL/MetricsQL запрос за заданный интервал. |
| `query_logs` | Найти структурированные логи по `service`, `env`, `trace_id`, `level`. |
| `get_trace` | Получить trace/span tree по `trace_id`. |
| `list_alerts` | Показать активные алерты по сервису, окружению и severity. |
| `get_dashboard_link` | Вернуть ссылку на стандартный дашборд сервиса. |
| `summarize_service_health` | Свести метрики, логи, трейсы и алерты в короткий статус. |

Инструменты не должны иметь операций записи: без создания алертов, изменения дашбордов, silences и deployments.

## Архитектурная схема

```mermaid
flowchart LR
    subgraph Client["ПК разработчика"]
        Agent["goose (Desktop/CLI)"]
    end

    subgraph MCPServer["Сервер MCP"]
        Proxy["Reverse proxy<br/>TLS + auth"]
        OMCP["observability-mcp<br/>read-only"]
    end

    subgraph Obs["Общий стек наблюдаемости"]
        Metrics["Prometheus / VictoriaMetrics"]
        Logs["Loki / ELK"]
        Traces["Tempo / Jaeger"]
        Grafana["Grafana"]
        Alerts["Alertmanager"]
    end

    Agent -->|HTTPS/SSE| Proxy
    Proxy --> OMCP
    OMCP --> Metrics
    OMCP --> Logs
    OMCP --> Traces
    OMCP --> Grafana
    OMCP --> Alerts
```

## Пример 1. MCP рядом с существующим стеком

Этот вариант нужен, когда Prometheus/Loki/Tempo/Grafana уже подняты платформенной командой. Образ `observability-mcp` здесь внутренний: его реализует платформенная команда или выбирает готовую реализацию после проверки безопасности.

```yaml
# /opt/mcp-observability/docker-compose.yml
services:
  observability-mcp:
    image: registry.<company>/platform/observability-mcp:<pinned-version>
    container_name: observability-mcp
    restart: unless-stopped
    environment:
      MCP_TRANSPORT: "sse"
      MCP_HTTP_PORT: "8082"
      PROMETHEUS_URL: "https://prometheus.<company>"
      LOKI_URL: "https://loki.<company>"
      TEMPO_URL: "https://tempo.<company>"
      GRAFANA_URL: "https://grafana.<company>"
      ALERTMANAGER_URL: "https://alertmanager.<company>"
      GRAFANA_TOKEN_FILE: /run/secrets/grafana_token
      ALERTMANAGER_TOKEN_FILE: /run/secrets/alertmanager_token
      DEFAULT_ENV: "prod"
      READ_ONLY: "true"
    secrets:
      - grafana_token
      - alertmanager_token
    expose:
      - "8082"
    healthcheck:
      test: ["CMD", "wget", "-qO-", "http://localhost:8082/healthz"]
      interval: 30s
      timeout: 5s
      retries: 3

  proxy:
    image: nginx:1.27-alpine
    container_name: observability-mcp-proxy
    restart: unless-stopped
    depends_on:
      - observability-mcp
    ports:
      - "443:443"
    volumes:
      - ./proxy/nginx.conf:/etc/nginx/nginx.conf:ro
      - ./proxy/tls:/etc/nginx/tls:ro

secrets:
  grafana_token:
    file: ./secrets/grafana_token
  alertmanager_token:
    file: ./secrets/alertmanager_token
```

Минимальный `nginx.conf`:

```nginx
# /opt/mcp-observability/proxy/nginx.conf
worker_processes auto;
events { worker_connections 1024; }

http {
  sendfile on;
  keepalive_timeout 65;

  server {
    listen 443 ssl http2;
    server_name observability-mcp.company.internal;

    ssl_certificate     /etc/nginx/tls/fullchain.pem;
    ssl_certificate_key /etc/nginx/tls/privkey.pem;

    proxy_buffering off;
    proxy_read_timeout 1h;

    auth_basic           "observability-mcp";
    auth_basic_user_file /etc/nginx/tls/htpasswd;

    location /observability/ {
      proxy_pass http://observability-mcp:8082/;
      proxy_http_version 1.1;
      proxy_set_header Connection "";
      proxy_set_header Host $host;
    }
  }
}
```

## Пример 2. Полный стенд для проверки

Этот вариант нужен архитектору или платформенной команде для локальной проверки MCP-контракта. Он не является шаблоном для продуктового проекта и не должен копироваться в `docker-compose.dev.yml` сервисов.

```yaml
# /opt/observability-lab/docker-compose.yml
services:
  prometheus:
    image: prom/prometheus:v2.55.1
    container_name: obs-prometheus
    restart: unless-stopped
    command:
      - "--config.file=/etc/prometheus/prometheus.yml"
      - "--storage.tsdb.retention.time=7d"
    volumes:
      - ./prometheus/prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - prometheus-data:/prometheus
    ports:
      - "9090:9090"

  loki:
    image: grafana/loki:3.2.1
    container_name: obs-loki
    restart: unless-stopped
    command: ["-config.file=/etc/loki/local-config.yaml"]
    ports:
      - "3100:3100"

  tempo:
    image: grafana/tempo:2.6.1
    container_name: obs-tempo
    restart: unless-stopped
    command: ["-config.file=/etc/tempo.yml"]
    volumes:
      - ./tempo/tempo.yml:/etc/tempo.yml:ro
      - tempo-data:/var/tempo
    ports:
      - "3200:3200"
      - "4317:4317"
      - "4318:4318"

  grafana:
    image: grafana/grafana:11.3.0
    container_name: obs-grafana
    restart: unless-stopped
    environment:
      GF_SECURITY_ADMIN_USER: "admin"
      GF_SECURITY_ADMIN_PASSWORD__FILE: /run/secrets/grafana_admin_password
    secrets:
      - grafana_admin_password
    volumes:
      - grafana-data:/var/lib/grafana
      - ./grafana/provisioning:/etc/grafana/provisioning:ro
    ports:
      - "3000:3000"

  alertmanager:
    image: prom/alertmanager:v0.27.0
    container_name: obs-alertmanager
    restart: unless-stopped
    volumes:
      - ./alertmanager/alertmanager.yml:/etc/alertmanager/alertmanager.yml:ro
    ports:
      - "9093:9093"

  observability-mcp:
    image: registry.<company>/platform/observability-mcp:<pinned-version>
    container_name: obs-observability-mcp
    restart: unless-stopped
    depends_on:
      - prometheus
      - loki
      - tempo
      - grafana
      - alertmanager
    environment:
      MCP_TRANSPORT: "sse"
      MCP_HTTP_PORT: "8082"
      PROMETHEUS_URL: "http://prometheus:9090"
      LOKI_URL: "http://loki:3100"
      TEMPO_URL: "http://tempo:3200"
      GRAFANA_URL: "http://grafana:3000"
      ALERTMANAGER_URL: "http://alertmanager:9093"
      READ_ONLY: "true"
    ports:
      - "8082:8082"
    healthcheck:
      test: ["CMD", "wget", "-qO-", "http://localhost:8082/healthz"]
      interval: 30s
      timeout: 5s
      retries: 3

secrets:
  grafana_admin_password:
    file: ./secrets/grafana_admin_password

volumes:
  prometheus-data:
  tempo-data:
  grafana-data:
```

Минимальный `prometheus.yml` для лабораторного стенда:

```yaml
# /opt/observability-lab/prometheus/prometheus.yml
global:
  scrape_interval: 15s

scrape_configs:
  - job_name: "prometheus"
    static_configs:
      - targets: ["prometheus:9090"]

  - job_name: "observability-mcp"
    metrics_path: /metrics
    static_configs:
      - targets: ["observability-mcp:8082"]
```

## Конфигурация клиента

Разработчик подключает MCP один раз в локальной конфигурации Claude Code или Claude Desktop:

```json
{
  "mcpServers": {
    "observability": {
      "transport": "sse",
      "url": "https://observability-mcp.company.internal/observability/sse",
      "headers": {
        "Authorization": "Basic <base64-user-pass>"
      }
    }
  }
}
```

В `CLAUDE.md` проекта добавляется правило:

```markdown
## MCP наблюдаемости

Если задача связана с инцидентом, деградацией, релизной проверкой или анализом прод-сигналов, агент использует `observability` MCP только для чтения:
- метрики через `query_metrics`;
- логи через `query_logs`;
- трейсы через `get_trace`;
- алерты через `list_alerts`.

Агент не меняет дашборды, алерты, silences и инфраструктурные настройки.
```

## Правила безопасности

- MCP работает только внутри закрытого контура или через VPN.
- Все токены read-only и лежат в Docker secrets или secret manager.
- `latest` для образов не используется; версии фиксируются явно.
- Доступ логируется на reverse proxy по пользователю.
- Запросы к логам должны маскировать персональные данные и секреты, если backend источника это поддерживает.
- Любая операция записи остаётся за человеком или защищённой CI/CD job.

## Проверка после развертывания

```bash
curl -u <user>:<pass> https://observability-mcp.company.internal/observability/healthz
curl -u <user>:<pass> https://observability-mcp.company.internal/observability/sse
```

Функциональная проверка:

- `list_alerts(service="<service>", env="test")` возвращает активные или пустой список.
- `query_metrics(query="up", range="15m")` возвращает данные из Prometheus/VictoriaMetrics.
- `query_logs(service="<service>", env="test", limit=20)` возвращает только разрешённые поля логов.
- `get_dashboard_link(service="<service>", env="test")` возвращает ссылку на Grafana.
