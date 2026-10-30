# Стандарт развёртывания малых сервисов

> **КОПИЯ СТАНДАРТА.** Канон — `standarts/docs/process/service-deployment-standard.md`; при расхождении
> главнее канон. Обновляет мета-чат при раскатке, руками этот файл не правим.

Документ фиксирует внутренний стандарт для сервисов, которые разрабатываются по SDD, хранятся в GitLab, собираются в Docker-образы и разворачиваются на production-сервер через `docker compose`.

Стандарт применим к небольшим сервисам: React SPA, Python API на FastAPI/Flask, интеграционные сервисы и фоновые обработчики. Для систем с отдельными требованиями к отказоустойчивости, масштабированию или regulated data архитектор утверждает отдельный профиль развёртывания.

Главное правило: зелёный `build` не означает, что сервис развернулся. Для web-приложений обязательна runtime-проверка: контейнер стартует, слушает нужный порт, `/healthz` отвечает изнутри контейнера, Docker health переходит в `healthy`, Traefik видит router.

## Термины RFC 2119

- **MUST / ОБЯЗАТЕЛЬНО** — требование обязательно для merge в `main` и первого production-деплоя.
- **SHOULD / РЕКОМЕНДУЕТСЯ** — требование должно выполняться по умолчанию; отклонение фиксируется в `docs/deployment-profile.md`.
- **MAY / ДОПУСКАЕТСЯ** — разрешённый вариант, если он не нарушает обязательные требования.

Веточная модель и правила MR описаны в [gitlab-repositories-and-deploy.md](gitlab-repositories-and-deploy.md). В этом стандарте веточная модель **не переопределяется** — используется та же модель двух контуров (личный форк + upstream): защищённая `main` в upstream как зеркало прода, автодеплой кандидата на тестовый стенд из MR-пайплайна (MR форк → upstream), CI форка не деплоит.

## 1. Структура стандарта

1. Область применения и термины.
2. Целевая архитектура production-сервера.
3. Конвенции GitLab-репозитория и имени сервиса.
4. Требования к Dockerfile и runtime-контейнеру.
5. Требования к `docker-compose.yml`.
6. Требования к Traefik routing и TLS.
7. CI/CD pipeline: MR-пайплайн (форк → upstream) и ветка `main`.
8. Веточная модель и правила merge.
9. Секреты, переменные и доступы.
10. Наблюдаемость и эксплуатационные сигналы.
11. Онбординг нового сервиса.
12. Чек-лист code review.
13. Definition of Done для merge в `main`.
14. Эталонные шаблоны файлов.

## 2. Целевая архитектура

![Архитектура развёртывания сервисов](../assets/service-deployment-architecture.svg)

Production-контур строится вокруг одного Docker-хоста:

- На production-сервере **MUST** быть установлен Docker Engine и Docker Compose plugin.
- На production-сервере **MUST** быть один входной reverse proxy — Traefik.
- Traefik **MUST** слушать `80` и `443` на хосте.
- Traefik и все прикладные сервисы **MUST** быть подключены к внешней docker-сети `web`.
- Прикладные сервисы **MUST NOT** публиковать порты на хост через `ports`.
- Прикладные сервисы **MUST** открывать внутренний порт только через `expose`.
- Маршрутизация **MUST** выполняться по hostname через Traefik labels.
- TLS **MUST** выпускаться и продлеваться централизованно через Traefik и Let's Encrypt.
- Wildcard-сертификат для `*.company.local` **SHOULD** быть единым для домена сервисов.
- Portainer **MAY** использоваться как UI для просмотра стэков, контейнеров и логов.

## 3. Конвенции репозитория и сервиса

- Имя GitLab-репозитория **MUST** совпадать с техническим именем сервиса.
- Техническое имя сервиса **MUST** совпадать с production-поддоменом.
- Каждый production-сервис **MUST** жить в отдельном GitLab-репозитории.
- Новый сервис **MUST** создаваться из template-репозитория или вручную приводиться к его структуре.
- В репозитории **MUST** быть `docs/service-catalog-entry.yml`.
- `docs/service-catalog-entry.yml` **MUST** описывать не только технические capabilities, но и бизнес-цель, ценность, аудиторию, сценарии использования и границы ответственности.
- В репозитории **MUST** быть `docs/deployment-profile.md` с production-hostname, owner, ресурсными лимитами, переменными, зависимостями и rollback-процедурой.

Пример конвенции:

| GitLab repo | Service name | Hostname |
|---|---|---|
| `orders-api` | `orders-api` | `orders-api.company.local` |
| `crm-spa` | `crm-spa` | `crm-spa.company.local` |

## 4. Требования к Dockerfile

- Dockerfile **MUST** быть multi-stage.
- Runtime-образ **MUST** содержать только необходимые файлы и runtime-зависимости.
- Dockerfile **MUST** задавать `HEALTHCHECK`.
- Healthcheck **MUST** проверять локальный HTTP endpoint контейнера.
- Dockerfile **MUST** явно задавать runtime host и port приложения через `ENV` или эквивалентную конфигурацию. Для Node/Next.js стандартный runtime-порт — `8080`: `ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=8080`, `EXPOSE 8080`, `HEALTHCHECK CMD wget -qO- http://127.0.0.1:8080/healthz >/dev/null || exit 1`.
- Основной app-контейнер **MUST NOT** запускать миграции, seed или import в `CMD`/entrypoint. App должен быстро поднять HTTP; миграции, seed и импорты выполняются отдельным init job/container.
- Контейнер **MUST** запускаться не от root, если базовый образ и приложение это позволяют.
- Сервис **MUST** отдавать `/healthz`. Требования к `/readyz` и `/metrics` зависят от выбранного профиля наблюдаемости — см. раздел 10.
- Next.js-приложения **MUST** иметь настоящий route handler `/healthz`, а не rewrite на страницу:

```ts
import { NextResponse } from 'next/server';

export const dynamic = 'force-dynamic';

export async function GET() {
  return NextResponse.json({ status: 'ok' });
}
```

- Образ **MUST NOT** содержать секреты, `.env`, SSH-ключи, GitLab tokens и приватные сертификаты.

## 5. Требования к docker-compose.yml

- Для схемы registry + SSH compose-файл **MUST** использовать image из GitLab Container Registry: `${CI_REGISTRY_IMAGE}:${CI_COMMIT_SHORT_SHA}`.
- Для схемы registry + SSH compose-файл **MUST** быть параметризован CI-переменными: `CI_REGISTRY_IMAGE`, `CI_COMMIT_SHORT_SHA`, `CI_PROJECT_NAME`.
- Для схемы co-located runner (`int_service`) compose-файл **MUST NOT** ссылаться на `CI_REGISTRY_IMAGE`: image тегируется локально как `${CI_PROJECT_NAME}:${CI_COMMIT_SHORT_SHA}` и запускается на том же Docker host.
- Сервис **MUST** иметь `restart: unless-stopped`.
- Сервис **MUST** подключаться к внешней сети `web`.
- Сервис **MUST NOT** содержать `ports`.
- Сервис **MUST** содержать `expose` с внутренним портом приложения.
- Сервис **MUST** задавать ресурсные ограничения `mem_limit` и `cpus`.
- Traefik labels **MUST** находиться в compose-файле сервиса.
- Секретные значения **MUST NOT** задаваться прямо в compose-файле; используются CI variables, `.env` на сервере или утверждённый secret manager.
- При использовании `container_name:` **SHOULD** выполняться явная очистка контейнеров с теми же именами перед `docker compose up` в CI-job'е (`docker rm -f <имена> 2>/dev/null || true`). При смене директории запуска compose или имени compose-проекта старые контейнеры становятся зомби — `--force-recreate` их не удаляет, поскольку управляет только контейнерами своего compose-проекта. Отсутствующие имена команда пропускает без ошибки.

## 6. Traefik routing и TLS

- Label `traefik.enable=true` **MUST** быть задан явно.
- Label `traefik.docker.network=web` **MUST** быть задан явно.
- Router rule **MUST** использовать hostname по конвенции: `Host(`${CI_PROJECT_NAME}.${PUBLIC_BASE_DOMAIN}`)`.
- Router **MUST** использовать entrypoint `websecure`.
- TLS **MUST** быть включён через `traefik.http.routers.<service>.tls=true`.
- Cert resolver **SHOULD** задаваться переменной `${TRAEFIK_CERT_RESOLVER}`.
- Redirect HTTP → HTTPS **SHOULD** настраиваться централизованно в Traefik, а не в каждом сервисе.

## 7. CI/CD pipeline

Pipeline **MUST** запускаться в MR-пайплайне (MR форк → upstream) и на merge в protected-ветку `main` (upstream). Production-деплой **MUST** быть отдельным защищённым `manual` job-ом, доступным только для `main` (upstream). CI форка **MUST NOT** собирать общий образ и деплоить (`.fork_guard`).

Минимальный pipeline:

1. **build**:
   - установить зависимости;
   - выполнить линтер;
   - выполнить тесты;
   - выполнить `docker build --target runtime`;
   - запустить собранный runtime image через `docker run`;
   - дождаться Docker health `healthy`;
   - проверить `/healthz` через published smoke-port;
   - сохранить собранный image как artifact или использовать общий registry flow.
2. **push**:
   - залогиниться в GitLab Container Registry;
   - отправить image с тегами `${CI_COMMIT_SHORT_SHA}` и `latest`.
3. **deploy_test** (auto, в MR-пайплайне форк → upstream):
   - выкатить новый image на тестовый стенд;
   - вывести `docker compose ps` и последние логи.
4. **deploy_prod** (manual, только из `main`):
   - подключиться по SSH к production-серверу;
   - создать директорию сервиса;
   - передать `docker-compose.yml`;
   - выполнить `docker compose pull`;
   - выполнить `docker compose up -d`;
   - вывести `docker compose ps` и последние логи;
   - дождаться Docker health `healthy`;
   - проверить, что Traefik видит router сервиса.

Деплой-ключи, production-host и параметры домена **MUST** храниться в group-level CI variables как masked/protected.

Обязательные CI variables:

| Variable | Назначение |
|---|---|
| `PROD_HOST` | production-сервер |
| `PROD_USER` | пользователь SSH для деплоя |
| `PROD_SSH_PRIVATE_KEY` | приватный ключ деплоя |
| `PROD_DEPLOY_PATH` | базовая директория compose-файлов на сервере |
| `PUBLIC_BASE_DOMAIN` | базовый домен сервисов |
| `TRAEFIK_CERT_RESOLVER` | cert resolver Traefik |

### Валидация переменных в CI/CD (fail-fast)

Каждая обязательная переменная, без которой build, push или deploy создаст нерабочий контейнер, **MUST** проверяться явно до первого использования:

```bash
- if [ -z "$PUBLIC_BASE_DOMAIN" ]; then echo 'Задайте PUBLIC_BASE_DOMAIN в Settings -> CI/CD -> Variables' >&2; exit 1; fi
```

Минимальные проверки:

- registry + SSH: `CI_REGISTRY`, `CI_REGISTRY_IMAGE`, `CI_REGISTRY_USER`, `CI_REGISTRY_PASSWORD`, `PROD_HOST`, `PROD_USER`, `PROD_SSH_PRIVATE_KEY`, `PROD_DEPLOY_PATH`, `PUBLIC_BASE_DOMAIN`.
- co-located runner: `PUBLIC_BASE_DOMAIN` и все проектные секреты, перечисленные в `docs/deployment-profile.md`.

Переменные с разумным дефолтом **SHOULD** задаваться через `${VAR:-default}`:

```bash
- export TRAEFIK_CERT_RESOLVER="${TRAEFIK_CERT_RESOLVER:-letsencrypt}"
```

Compose не падает на пустых переменных — он тихо подставляет пустую строку. Это порождает нерабочие контейнеры: Postgres без пароля, Traefik без Host-header, TLS без cert resolver — с «зелёным» пайплайном.

### Runtime smoke test Docker image

После сборки CI **MUST** проверять не только факт успешного `docker build`, но и реальный runtime-контейнер:

```bash
docker build --pull --target runtime -t "$IMAGE_TAG" .
docker rm -f smoke-app >/dev/null 2>&1 || true
docker run -d --name smoke-app -p 18080:${RUNTIME_PORT:-8080} "$IMAGE_TAG"

SMOKE_OK=0
for i in $(seq 1 30); do
  if docker inspect smoke-app --format '{{.State.Health.Status}}' | grep -q healthy; then
    SMOKE_OK=1
    break
  fi
  docker logs --tail 50 smoke-app || true
  sleep 2
done

if [ "$SMOKE_OK" != "1" ]; then
  docker inspect smoke-app --format '{{json .State.Health}}' || true
  docker rm -f smoke-app >/dev/null 2>&1 || true
  exit 1
fi

wget -qO- "http://127.0.0.1:18080/healthz" >/dev/null || {
  docker rm -f smoke-app >/dev/null 2>&1 || true
  exit 1
}
docker rm -f smoke-app >/dev/null 2>&1 || true
```

### Post-deploy health gate

Deploy job **MUST NOT** завершаться только на `docker compose ps`. После `docker compose up -d` job обязан дождаться health основного контейнера и по возможности вывести состояние Traefik router:

```bash
for i in $(seq 1 30); do
  STATUS="$(docker inspect "$CI_PROJECT_NAME" --format '{{.State.Health.Status}}' 2>/dev/null || true)"
  [ "$STATUS" = "healthy" ] && break
  docker logs --tail 50 "$CI_PROJECT_NAME" || true
  sleep 2
done

docker inspect "$CI_PROJECT_NAME" --format '{{.State.Health.Status}}' | grep -q healthy
wget -qO- "http://127.0.0.1:8080/api/http/routers/${CI_PROJECT_NAME}@docker" || true
```

### Правило: `: ` в `script:` YAML

Строки, содержащие `<слово>: <текст>` (двоеточие + пробел) в `script:`, **MUST** оборачиваться в YAML single-quoted scalar. В plain scalar YAML парсит `word: value` как mapping-ключ, и GitLab выдаёт `jobs:X:script config should be a string or a nested array`:

```yaml
# НЕПРАВИЛЬНО — YAML видит "TODO" как ключ mapping'а
- echo "TODO: добавить тест"

# ПРАВИЛЬНО — single-quoted scalar делает содержимое буквальным
- 'echo "TODO: добавить тест"'
```

### Вариант: co-located runner (раннер = prod host)

Если GitLab-раннер и production-сервер — один хост (тег `int_service`), применяется упрощённая схема деплоя:

- **Container Registry не нужен**: образ остаётся в локальном docker daemon раннера; теги `${CI_REGISTRY_IMAGE}:...` не используются.
- **DinD (`services: docker:27-dind`) не нужен и не должен использоваться** — раннер уже смонтирован с docker daemon хоста через `volumes = ["/var/run/docker.sock:..."]`; DinD даёт ошибку `can't create unix socket: device or resource busy` на том же сокете.
- **`push` job отсутствует**: без registry push невозможен и не нужен.
- **`deploy` выполняется без SSH**: `docker compose up` запускается прямо в job'е на хосте раннера.
- **Pre-deploy cleanup обязателен** (см. выше и п.5 про `container_name:`).
- Переменные `CI_REGISTRY_IMAGE`, `CI_REGISTRY_USER`, `CI_REGISTRY_PASSWORD` не устанавливаются, если Container Registry выключен в проекте или инстансе GitLab — pipeline упадёт с `invalid tag ":sha"`, если на них ссылаться.

Готовые шаблоны для этого варианта:

- [`templates/service-int-runner/gitlab-ci.yml`](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-int-runner/gitlab-ci.yml)
- [`templates/service-int-runner/docker-compose.yml`](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-int-runner/docker-compose.yml)

## 8. Веточная модель

Применяется модель двух контуров (личный форк + upstream), описанная в [gitlab-repositories-and-deploy.md](gitlab-repositories-and-deploy.md). Здесь фиксируются только специфичные для деплой-стандарта обязательности:

- `main` в upstream **MUST** быть protected-веткой.
- Merge в upstream `main` **MUST** проходить только через MR из форка (`origin/main → upstream/main`), при обновлении версии.
- MR в upstream `main` **MUST** иметь обязательное review.
- Работа ведётся в `main` форка; feature-ветки внутри форка **MAY** использоваться под одну задачу.
- `hotfix` **MAY** идти через форк отдельным MR в upstream с повышенным приоритетом.
- Прямой push в upstream `main` **MUST NOT** быть разрешён.
- CI форка **MUST NOT** собирать общий образ и деплоить (`.fork_guard`).

## 9. Секреты и доступы

Полный набор правил — в [security-baseline.md](security-baseline.md). Этот раздел только фиксирует, что эти правила **MUST** выполняться для всех сервисов под этот стандарт развёртывания. Дополнительные требования, специфичные для деплоя, не вводятся.

## 10. Наблюдаемость

Применяется выбранный для сервиса **профиль наблюдаемости** — `basic`, `standard` или `full` (см. [observability.md](observability.md), раздел «Профили наблюдаемости»). Профиль фиксируется в `docs/deployment-profile.md`. Если профиль не указан, применяется `basic`.

Минимальные требования (профиль `basic` — обязательно для всех):

- Сервис **MUST** писать логи в `stdout/stderr`.
- Сервис **MUST** отвечать на `/healthz` (liveness).
- В health- или version-эндпоинте **SHOULD** быть commit SHA и/или тег релиза.

Дополнительно (профили `standard` и `full`):

- `/readyz` (readiness, проверка зависимостей) — **SHOULD** для `standard`, **MUST** для `full`.
- `/metrics` для Prometheus (RED по ключевым операциям) — **SHOULD** для `standard`, **MUST** для `full`.
- Структурированные JSON-логи с `service`, `env`, `trace_id`, `level`, `msg` — **SHOULD** для `standard`, **MUST** для `full`.
- OpenTelemetry с пропагацией trace-context — **SHOULD** для `standard`, **MUST** для `full`.
- Явный SLO в `deployment-profile.md` — **MUST** для `full`.

Общие правила инфраструктуры (раздел в активной доработке):

- Production-сервер **SHOULD** использовать общий стек Prometheus / Loki / Promtail / Grafana как централизованную инфраструктуру; сервис не поднимает свой Prometheus/Grafana.
- Для сервисов уровня `standard` и `full` **SHOULD** быть ссылка на dashboard или инструкция проверки в `docs/deployment-profile.md`.
- Observability MCP **MAY** предоставлять read-only доступ к статусам, логам, метрикам и алертам.
- GitLab MCP и Service Catalog MCP **SHOULD** использоваться для связи репозитория, MR, CI/CD и `docs/service-catalog-entry.yml`.
- MCP-серверы **MUST NOT** разворачиваться внутри каждого сервиса; их настройка находится в зоне ответственности корпоративного архитектора ПО.

## 11. Сопутствующий стек

- **Portainer** — просмотр контейнеров, стэков и логов.
- **Loki + Promtail + Grafana** — централизованные логи и визуализация.
- **Prometheus** — метрики Traefik и сервисов.
- **SOPS или Vault** — управление секретами.
- **Renovate Bot** — обновление зависимостей и базовых образов через MR.

Эти компоненты **SHOULD** обслуживаться как общая инфраструктура, а не дублироваться внутри каждого сервиса.

## 12. Чек-лист code review

Используется в MR перед merge в `main`.

### Репозиторий

- [ ] Имя репозитория совпадает с именем сервиса и поддоменом.
- [ ] Есть `README.md` с назначением сервиса и инструкцией локального запуска.
- [ ] Есть `docs/service-catalog-entry.yml`, заполненный технически и бизнесово.
- [ ] Есть `docs/deployment-profile.md`.
- [ ] Есть `CODEOWNERS`.

### Dockerfile

- [ ] Dockerfile multi-stage.
- [ ] Runtime-образ не содержит dev-зависимости и секреты.
- [ ] Есть `HEALTHCHECK`.
- [ ] Явно заданы host и runtime-port; для Node/Next.js — `HOSTNAME=0.0.0.0`, `PORT=8080`, `EXPOSE 8080`.
- [ ] `CMD` app-контейнера не запускает миграции, seed или import.
- [ ] Контейнер запускается не от root или зафиксировано обоснованное исключение.
- [ ] Указан корректный runtime-порт.

### Compose

- [ ] Для registry + SSH используется `${CI_REGISTRY_IMAGE}:${CI_COMMIT_SHORT_SHA}`; для co-located runner используется локальный image `${CI_PROJECT_NAME}:${CI_COMMIT_SHORT_SHA}` и нет ссылок на `CI_REGISTRY_IMAGE`.
- [ ] Нет `ports`.
- [ ] Есть `expose`.
- [ ] Есть `restart: unless-stopped`.
- [ ] Есть `mem_limit` и `cpus`.
- [ ] Подключена внешняя сеть `web`.
- [ ] Есть Traefik labels для hostname, TLS и service port.

### CI/CD

- [ ] Pipeline запускается в MR-пайплайне (форк → upstream) и для protected-ветки `main` (upstream); production-деплой — отдельный manual job только из `main`; CI форка не деплоит (`.fork_guard`).
- [ ] Линтеры и тесты выполняются до push image.
- [ ] После `docker build --target runtime` CI запускает runtime image, ждёт Docker health `healthy` и проверяет `/healthz`.
- [ ] Image публикуется с тегами `${CI_COMMIT_SHORT_SHA}` и `latest`.
- [ ] Деплой выполняется по SSH через protected variables.
- [ ] В логах deploy job видны `docker compose pull`, `docker compose up -d`, `docker compose ps`, ожидание Docker health и проверка Traefik router.

### Наблюдаемость и эксплуатация

- [ ] `/healthz` отвечает штатно.
- [ ] Для Next.js `/healthz` реализован route handler'ом, а не rewrite.
- [ ] Логи пишутся в stdout/stderr.
- [ ] Профиль наблюдаемости (`basic` / `standard` / `full`) явно указан в `deployment-profile.md`.
- [ ] Для `standard` и `full`: `/readyz`, `/metrics`, ссылка на dashboard.
- [ ] Описан rollback.

## 13. Онбординг нового сервиса

1. Согласовать техническое имя сервиса: `repo = service = subdomain`.
2. Создать GitLab-репозиторий из template-репозитория.
3. Проверить protected-ветку `main` (upstream), настроенный `.fork_guard`, защищённый manual job для прод-деплоя и правила MR.
4. Заполнить `README.md`: назначение, локальный запуск, владелец.
5. Заполнить `docs/service-catalog-entry.yml`: бизнес-цель, ценность, аудитория, capabilities, endpoints, dependencies.
6. Заполнить `docs/deployment-profile.md`: hostname, ресурсы, переменные, секреты, rollback, наблюдаемость.
7. Выбрать профиль сервиса: React SPA, Python API или другой.
8. Скопировать эталонные файлы из `templates/service-react` или `templates/service-python`.
9. Настроить `Dockerfile`, порт приложения и health endpoint.
10. Настроить `docker-compose.yml`: image, expose, labels, ресурсы, сеть `web`.
11. Настроить `.gitlab-ci.yml` и group-level CI variables.
12. Создать feature-ветку и первый MR.
13. Дождаться успешного pipeline: lint, test, docker build, runtime smoke, image push.
14. Выполнить merge в protected `main` после review и запустить manual job production-деплоя.
15. Проверить deploy job, Traefik route, `/healthz`, логи и dashboard.
16. Зафиксировать первый production URL в `README.md` и `docs/service-catalog-entry.yml`.

## 14. Definition of Done для merge в main

MR допускается к merge в `main`, если выполнены условия:

- [ ] Бизнес-назначение изменения понятно из MR.
- [ ] Есть связанная задача или решение владельца продукта.
- [ ] Code review выполнен владельцем или назначенным reviewer.
- [ ] CI зелёный: lint, tests, docker build, runtime smoke.
- [ ] Dockerfile и compose соответствуют этому стандарту.
- [ ] Секреты не попали в репозиторий.
- [ ] `docs/service-catalog-entry.yml` актуален, если изменились capabilities, endpoints, dependencies или бизнес-назначение.
- [ ] `docs/deployment-profile.md` актуален, если изменились ресурсы, hostname, переменные, секреты или rollback.
- [ ] Rollback понятен и выполним.
- [ ] После deploy известно, какие URL, healthcheck, логи и метрики проверять.

## 15. Эталонные файлы

React SPA (классическая схема: registry + SSH):

- [Dockerfile](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-react/Dockerfile)
- [docker-compose.yml](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-react/docker-compose.yml)
- [.gitlab-ci.yml](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-react/gitlab-ci.yml)

Next.js web app (standalone runtime на `8080`):

- [Dockerfile](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-next/Dockerfile)
- [docker-compose.yml](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-next/docker-compose.yml)
- [.gitlab-ci.yml](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-next/gitlab-ci.yml)
- [/healthz route](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-next/apps/web/src/app/healthz/route.ts)

Co-located runner (раннер = prod host, без registry и SSH):

- [.gitlab-ci.yml](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-int-runner/gitlab-ci.yml)
- [docker-compose.yml](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-int-runner/docker-compose.yml)

Python API:

- [Dockerfile](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-python/Dockerfile)
- [docker-compose.yml](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-python/docker-compose.yml)
- [.gitlab-ci.yml](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/service-python/gitlab-ci.yml)
