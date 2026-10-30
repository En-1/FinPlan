# Установка GitLab MCP и Service Catalog MCP на сервере компании

> **КОПИЯ СТАНДАРТА.** Канон — `standarts/docs/process/mcp-installation.md`; при расхождении
> главнее канон. Обновляет мета-чат при раскатке, руками этот файл не правим.

Документ описывает, как развернуть два MCP-сервера, которые обеспечивают работу правила [service-discovery](service-discovery.md): поиск уже существующих сервисов перед разработкой новых.

MCP для чтения сигналов наблюдаемости разворачивается отдельно. Архитектурная схема, read-only правила и примеры `docker-compose` описаны в [разделе архитектора](../roles/architect-observability-mcp.md).

Готовый локальный compose для GitLab MCP и Service Catalog MCP лежит в [deploy/mcp](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/deploy/mcp/README.md). Его можно использовать для проверки на машине разработчика перед переносом на сервер компании.

## Архитектура

```mermaid
flowchart LR
    subgraph Dev["ПК разработчика"]
        CC["goose (extensions)<br/>(подключается по HTTPS)"]
    end

    subgraph Server["Сервер компании (Сервер1)"]
        Proxy["Reverse proxy<br/>(nginx / Traefik)<br/>TLS + auth"]
        subgraph MCP["Docker Compose"]
            GMCP["gitlab-mcp<br/>:8080"]
            SCMCP["service-catalog-mcp<br/>:8081<br/>(cache + indexer)"]
        end
    end

    subgraph GL["Сервер GitLab"]
        API["GitLab API<br/>(HTTPS, service token)"]
        Repos["Репозитории проектов<br/>docs/service-catalog-entry.yml"]
    end

    CC -->|HTTPS/SSE| Proxy
    Proxy --> GMCP
    Proxy --> SCMCP
    GMCP -->|API| API
    SCMCP -->|API + webhook| API
    API --- Repos
```

- **Оба MCP работают на сервере компании** в Docker Compose.
- **Транспорт** — HTTP/SSE через reverse proxy с TLS и аутентификацией.
- **Клиенты** (goose у разработчиков — remote extensions) подключаются по URL — локально ничего не устанавливают.
- **GitLab-токен** — один сервисный аккаунт с read-only правами на нужные группы, хранится только на сервере MCP.

## Предварительные требования

На сервере компании (Сервер1):

- Docker Engine и Docker Compose (версии совместимые с `compose v2`).
- Публичное или внутреннее DNS-имя, например `mcp.company.internal`.
- TLS-сертификат (внутренний CA или Let's Encrypt, если доступно).
- Открыт исходящий HTTPS к GitLab.
- Машина находится в закрытом контуре и недоступна из интернета.

В GitLab:

- Создан сервисный аккаунт (или personal access token у dedicated-аккаунта).
- Токен типа `read_api`, `read_repository` на нужные группы проектов.
- Включены webhook'и на push в `main` — опционально, чтобы индекс обновлялся мгновенно.

## Шаг 1. Подготовить структуру каталогов на сервере

```bash
mkdir -p /opt/mcp/{gitlab-mcp,service-catalog-mcp,proxy,secrets}
cd /opt/mcp
```

Права — только root и сервисный пользователь Docker.

## Шаг 2. Положить секреты

Токен GitLab хранится в файле, читается через Docker secrets или переменные окружения из файла.

```bash
# /opt/mcp/secrets/gitlab_token
# Один токен read-only на нужные группы.
<ваш-personal-access-token>
```

```bash
chmod 600 /opt/mcp/secrets/gitlab_token
```

В репозитории никаких токенов не появляется. Ротация — раз в 90 дней.

## Шаг 3. docker-compose.yml

```yaml
# /opt/mcp/docker-compose.yml
services:
  gitlab-mcp:
    image: ghcr.io/<choose-image>/gitlab-mcp:<pinned-version>
    container_name: gitlab-mcp
    restart: unless-stopped
    environment:
      GITLAB_URL: "https://gitlab.<company>"
      GITLAB_PERSONAL_ACCESS_TOKEN_FILE: /run/secrets/gitlab_token
      MCP_TRANSPORT: "sse"
      MCP_HTTP_PORT: "8080"
    secrets:
      - gitlab_token
    expose:
      - "8080"
    healthcheck:
      test: ["CMD", "wget", "-qO-", "http://localhost:8080/healthz"]
      interval: 30s
      timeout: 5s
      retries: 3

  service-catalog-mcp:
    image: registry.<company>/platform/service-catalog-mcp:<pinned-version>
    container_name: service-catalog-mcp
    restart: unless-stopped
    environment:
      GITLAB_URL: "https://gitlab.<company>"
      GITLAB_TOKEN_FILE: /run/secrets/gitlab_token
      # Какие группы сканировать
      CATALOG_GROUPS: "product,platform,integrations"
      # Путь к файлу-записи внутри каждого проекта
      CATALOG_ENTRY_PATH: "docs/service-catalog-entry.yml"
      # Полное автоматическое пересканирование каждые 30 минут
      CATALOG_REFRESH_INTERVAL_SECONDS: "1800"
      CATALOG_CACHE_TTL_SECONDS: "1800"
      MCP_TRANSPORT: "sse"
      MCP_HTTP_PORT: "8081"
    secrets:
      - gitlab_token
    volumes:
      - catalog-cache:/var/cache/service-catalog
    expose:
      - "8081"
    healthcheck:
      test: ["CMD", "wget", "-qO-", "http://localhost:8081/healthz"]
      interval: 30s
      timeout: 5s
      retries: 3

  proxy:
    image: nginx:1.27-alpine
    container_name: mcp-proxy
    restart: unless-stopped
    depends_on:
      - gitlab-mcp
      - service-catalog-mcp
    ports:
      - "443:443"
    volumes:
      - ./proxy/nginx.conf:/etc/nginx/nginx.conf:ro
      - ./proxy/tls:/etc/nginx/tls:ro

secrets:
  gitlab_token:
    file: ./secrets/gitlab_token

volumes:
  catalog-cache:
```

Замечания:

- `image:` для `gitlab-mcp` — выбирается подходящая реализация (официальная Anthropic reference или проверенная community-сборка). Версия фиксируется явно, `latest` не используется.
- `service-catalog-mcp` — ваш внутренний образ. Базовая логика: обойти проекты в `CATALOG_GROUPS`, прочитать `docs/service-catalog-entry.yml` из каждого через GitLab API, построить индекс, отдавать MCP-инструменты для машинного поиска (`search_by_capability`, `list_services_by_tag`, `get_service_details`) и человекочитаемых ответов (`catalog_overview`, `explain_service`, `search_services`).
- Оба сервиса отдают HTTP/SSE на внутренние порты, наружу смотрит только nginx с TLS.

## Шаг 4. nginx.conf

```nginx
# /opt/mcp/proxy/nginx.conf
worker_processes auto;
events { worker_connections 1024; }

http {
  sendfile on;
  keepalive_timeout 65;

  # TLS-конфиг — сертификаты компании или Let's Encrypt
  server {
    listen 443 ssl http2;
    server_name mcp.company.internal;

    ssl_certificate     /etc/nginx/tls/fullchain.pem;
    ssl_certificate_key /etc/nginx/tls/privkey.pem;

    # SSE требует отключённого буферирования
    proxy_buffering off;
    proxy_read_timeout 1h;

    # Базовая аутентификация (или замените на mTLS / OAuth2 proxy)
    auth_basic           "mcp";
    auth_basic_user_file /etc/nginx/tls/htpasswd;

    location /gitlab/ {
      proxy_pass http://gitlab-mcp:8080/;
      proxy_http_version 1.1;
      proxy_set_header Connection "";
    }

    location /catalog/ {
      proxy_pass http://service-catalog-mcp:8081/;
      proxy_http_version 1.1;
      proxy_set_header Connection "";
    }
  }
}
```

Варианты аутентификации:

- **Basic auth** — простейший вариант для внутреннего контура, подходит на старте.
- **mTLS** — клиентские сертификаты, выдаются каждому разработчику. Лучше, если есть внутренний PKI.
- **OAuth2-proxy** — интеграция с корпоративным SSO. Рекомендуется, если нужно журналировать доступ по пользователю.

## Шаг 5. Запустить

```bash
cd /opt/mcp
docker compose up -d
docker compose logs -f
```

Проверка:

```bash
curl -u <user>:<pass> https://mcp.company.internal/gitlab/healthz
curl -u <user>:<pass> https://mcp.company.internal/catalog/healthz
```

Проверка человекочитаемого ответа каталога:

```bash
curl -N https://mcp.company.internal/catalog/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"catalog_overview","arguments":{"refresh":true}}}'
```

## Шаг 6. Настроить клиентов

### goose (первичная платформа): remote-расширения

MCP подключаются к goose как remote-расширения (streamable HTTP) в конфиге рабочей станции
(`goose configure` → Add Extension → Remote Extension (Streamable HTTP), или напрямую в
`config.yaml` в секции `extensions`). Конфиг — **на уровне станции, не в репозитории**;
формат `.mcp.json` goose не читает (это формат Claude Code).

```yaml
# config.yaml goose (станция разработчика)
extensions:
  gitlab:
    name: GitLab
    type: streamable_http
    uri: http://10.0.3.71:8990/mcp
    enabled: true
    timeout: 300
  service-catalog:
    name: Service Catalog
    type: streamable_http
    uri: http://10.0.3.71:8991/mcp
    enabled: true
    timeout: 300
```

Проверено Ф2 (2026-10-13): оба эндпоинта отвечают `200 OK` + `content-type: text/event-stream`
на streamable HTTP `initialize` — handshake совместим. Кастомные headers у remote-расширений
работают на практике (прецедент: `mssql`-расширение с `X-SQL-*` headers на этой же станции),
но в доках goose не документированы — не полагаться на них для новых интеграций без проверки;
канон-цель остаётся «креды на стороне сервера/прокси», а не в конфиге клиента.
Корпоративный контроль установки расширений — `GOOSE_ALLOWLIST`.

Для одноразового подключения без правки конфига:
`goose session --with-streamable-http-extension "http://10.0.3.71:8990/mcp"`.

## MCP-инструменты

Проект использует два MCP, развёрнутых на сервере компании:

- `gitlab` — поиск по проектам, файлам, issues, MR в GitLab.
- `service-catalog` — поиск по каталогу сервисов (capabilities, keywords, tags).

Правила использования — в docs/process/service-discovery.md.
```

## Шаг 7. Автоматическое обновление индекса

Service Catalog MCP сам пересобирает индекс каждые 30 минут:

- `CATALOG_REFRESH_INTERVAL_SECONDS=1800` — фоновый scan GitLab-групп;
- `CATALOG_CACHE_TTL_SECONDS=1800` — TTL локального cache для запросов;
- `CATALOG_REFRESH_INTERVAL_SECONDS=0` — отключить фоновый scan, если обновление полностью вынесено во внешний планировщик.

Ответственность за настройки интервала и список `CATALOG_GROUPS` — корпоративный архитектор ПО или платформа, эксплуатирующая MCP.

## Шаг 8. Webhook на обновление индекса (опционально)

В GitLab → нужная группа → Settings → Webhooks:

- URL: `https://mcp.company.internal/catalog/webhook`
- Триггеры: `Push events` только для веток `main`.
- Secret token: общий с `service-catalog-mcp` (`CATALOG_WEBHOOK_SECRET`).

При push'е в `main` или default branch MCP обновляет запись этого проекта мгновенно, не дожидаясь следующего scan'а. Если webhook не настроен, актуализация произойдёт при ближайшем 30-минутном scan'е.

## Эксплуатация

- **Логи**: Docker Compose + стандартный `docker logs`. Отправляются в общий log aggregator (см. [observability.md](observability.md)).
- **Мониторинг**: healthcheck-эндпоинты `/healthz` обоих MCP; метрики экспортируются в общий Prometheus (если MCP их умеет).
- **Ротация токена**: раз в 90 дней. Замена файла `/opt/mcp/secrets/gitlab_token` + `docker compose restart`.
- **Обновление образов**: раз в месяц плановое, по CVE — внеочередное.
- **Резервное копирование**: `catalog-cache` volume можно не бэкапить — он пересобирается сканом. Бэкапится только `docker-compose.yml`, `nginx.conf` и htpasswd/CA.

## Как добавить проект в индекс

На стороне проекта — один файл:

1. Создать и заполнить `docs/service-catalog-entry.yml` по [шаблону](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-catalog-entry.template.yml). Файл обязателен для каждого проекта и должен содержать технические поля (`capabilities`, `dependencies`, `tags`, endpoints) и бизнес-поля (`business_value`, `audience`, `use_cases`, `functional_scope`, `out_of_scope`).
2. Заполнить `id`, `capabilities`, `keywords`, `tags`, `api_contract`, `spec`.
3. Смержить в `main`.

На стороне MCP ничего не нужно делать — либо дождитесь ближайшего 30-минутного scan'а, либо вызовите `refresh_catalog` вручную, либо webhook обновит индекс сразу.

## Удаление проекта из индекса

- Пометить статус `deprecated` в `docs/service-catalog-entry.yml` — проект продолжит отображаться в поиске с предупреждением, но не будет предлагаться для новых интеграций.
- Либо удалить файл — при следующем scan'е запись исчезнет.

## Минимальная реализация Service Catalog MCP

Если готового образа нет, внутренняя команда собирает тонкую обёртку. Базовая логика:

1. При старте по запросу, вручную через `refresh_catalog` и автоматически каждые `CATALOG_REFRESH_INTERVAL_SECONDS` секунд:
   - Получить список проектов в `CATALOG_GROUPS` через GitLab API.
   - Для каждого — запросить файл `CATALOG_ENTRY_PATH` из default branch, затем из `main`, `master`, `develop`.
   - Распарсить YAML, валидировать по схеме, добавить в индекс.
2. Предоставить MCP-инструменты:
   - `catalog_overview()` — человекочитаемая сводка всех сервисов: назначение, бизнес-ценность, capabilities, ссылки.
   - `explain_service(service_id: str)` — карточка сервиса для пользователя и агента.
   - `search_services(query: str)` — поиск с ответом в текстовом виде, пригодном для вставки в чат.
   - `search_by_capability(capability: str)` — точный и fuzzy-поиск по полю `capabilities`.
   - `search_by_keywords(query: str)` — поиск по `keywords`, `name`, `description`, `business_value`, `use_cases`, `functional_scope`.
   - `list_services_by_tag(tag_key: str, tag_value: str)`.
   - `get_service_details(id: str)` — полная запись + список потребителей.
3. Принимать webhook на `POST /webhook` с проверкой подписи, обновлять запись одного проекта.
4. Эндпоинт `/healthz` — возвращает 200, если индекс не пуст и последний scan прошёл.

Выбор языка не принципиален; подойдут Python (FastMCP), Go (официальный MCP SDK), Node.js. Рекомендуется тот же стек, что и у платформенной команды, — легче поддерживать.

## Как это проверяется

- В [03-initialize-new-repo.md](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/docs/03-initialize-new-repo.md) шаг с регистрацией сервиса требует наличия `docs/service-catalog-entry.yml`.
- В [review-checklist.md](../../templates/review-checklist.md) есть пункт о проверке каталога.
- `/speckit-plan` phase 0 не принимает `research.md`, в котором интеграция без ссылки на каталог или обоснования.
