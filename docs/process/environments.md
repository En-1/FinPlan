# Среды разработки и релиза

> **КОПИЯ СТАНДАРТА.** Канон — `standarts/docs/process/environments.md`; при расхождении
> главнее канон. Обновляет мета-чат при раскатке, руками этот файл не правим.

Документ описывает три среды — `dev`, `test`, `prod` — и правила их использования.

## Политика: минимум ПО на машине

На машине разработчика устанавливается только:

- Docker или корпоративная контейнерная среда;
- Git;
- Любая IDE.

Базы данных, кеши, очереди и сам сервис поднимаются через `docker compose`. Никаких локальных установок PostgreSQL, ClickHouse, Redis и прочего на хост-машине.

## ПО по месту разворачивания

```mermaid
flowchart LR
    subgraph PC["Рабочая станция сотрудника"]
        IDE["IDE"]
        GitCli["Git"]
        DockerPC["Docker или корпоративная<br/>контейнерная среда"]
        AgentPC["goose (агент)<br/>ядровые + стек-скиллы"]
        SpecKit["spec-kit CLI"]
        subgraph DevStack["docker compose dev"]
            AppDev["app:dev"]
            PGDev["PostgreSQL 16"]
            CHDev["ClickHouse 24"]
        end
    end

    subgraph S1["Сервер1 — GitLab + CI"]
        GitLab["GitLab (web, API, storage)"]
        Runners["CI runners"]
        Registry["Container Registry"]
        Vars["Masked / protected variables"]
    end

    subgraph Test["СерверТест"]
        DockerTest["Docker Engine"]
        AppTest["app:test"]
        PGTest["PostgreSQL 16"]
        CHTest["ClickHouse 24"]
    end

    subgraph Prod["ПродСреда"]
        AppProd["app:prod (Docker или K8s)"]
        DBProd["БД — индивидуально"]
        Secrets["Secret manager"]
        Monitor["Monitoring + Alerts"]
        Backups["Backups"]
    end

    PC -->|git push| S1
    S1 -->|автодеплой из MR-пайплайна| Test
    S1 -->|ручной job из upstream main| Prod
```

- **Рабочая станция сотрудника** — только контейнерная среда, Git и IDE; всё остальное в контейнерах.
- **Сервер1** — GitLab и CI-инфраструктура. Здесь живут код, задачи, пайплайны и артефакты сборки.
- **СерверТест** — тестовый стенд с Docker Engine и контейнерами приложения и БД.
- **ПродСреда** — прод-инфраструктура; БД определяется индивидуально в `deployment-profile.md`.

## Три среды

| Среда | Где | Как запускается | БД |
|---|---|---|---|
| `dev` | Машина разработчика | `docker compose -f docker-compose.dev.yml up` | PostgreSQL + ClickHouse в контейнерах |
| `test` | Серверный тестовый стенд | Автодеплой из MR-пайплайна (MR форк → upstream) через GitLab CI | PostgreSQL + ClickHouse (контейнеры на стенде) |
| `prod` | Прод-инфраструктура | Ручной защищённый job в GitLab CI | Определяется индивидуально в `deployment-profile.md` |

## `dev` — локальная разработка

Один входной сценарий:

```bash
docker compose -f docker-compose.dev.yml up -d
```

- Шаблон compose: [docker-compose.dev.template.yml](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/docker-compose.dev.template.yml).
- Переменные окружения: `.env` (локально), шаблон — [env.example.template](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/env.example.template).
- Тестовые БД: PostgreSQL 16 и ClickHouse 24 как базовый стек.
- Если проекту не нужна одна из БД — уберите соответствующий сервис из compose.
- Остановка и очистка состояния — `docker compose down -v`.

Зачем docker compose, а не локальная установка:

- минимум ПО на машине;
- одинаковая версия БД у всех;
- быстрый переход между проектами;
- чистое состояние одной командой.

## `test` — тестовый стенд

- Сервер с установленным Docker, контур компании.
- Автодеплой запускается GitLab CI в MR-пайплайне (MR форк → upstream).
- БД: те же PostgreSQL и ClickHouse, но общие для стенда и изолированные от прода.
- Данные — синтетические или обезличенные. Боевые данные не копируются.
- Назначение: интеграционные проверки, ручная проверка ключевого сценария перед релизом.

## `prod` — продакшен

- **Приложение** — в Docker (или в Kubernetes, если проект уже там).
- **База данных определяется индивидуально** для каждого проекта и фиксируется в `deployment-profile.md`. Возможные варианты:
  - managed PostgreSQL у провайдера;
  - отдельный сервер PostgreSQL с резервным копированием;
  - managed ClickHouse или кластер ClickHouse;
  - комбинация из нескольких БД под разные задачи.
- **Деплой** — только вручную через защищённый `manual job` в GitLab CI.
- **Секреты** — через masked/protected CI-variables или внешний secret manager.
- **Бэкапы и мониторинг** — настраиваются индивидуально и описываются в `deployment-profile.md`.

## Связь со схемой веток

```
форк origin/main ──(MR по версии)──► upstream/main ──(ручной деплой)──► prod
  (dev)               (test при MR)        (готов к релизу)          (prod)
```

- Работа в `main` форка = `dev` на машине.
- MR форк → upstream = автодеплой кандидата на `test` (MR-пайплайн).
- Merge в upstream `main` = подготовка к прод-деплою; сам деплой запускается человеком.

Полная схема веток — в [gitlab-repositories-and-deploy.md](gitlab-repositories-and-deploy.md).

## Обязательные файлы в репозитории продукта

| Файл | Зачем |
|---|---|
| `Dockerfile` | Сборка сервиса (под конкретный стек проекта) |
| `docker-compose.dev.yml` | Локальный dev-стек |
| `.env.example` | Шаблон переменных окружения |
| `docs/deployment-profile.md` | Описание прод-БД и инфраструктуры |
| `.gitlab-ci.yml` | Пайплайн сборки и деплоя |

## Как агент выполняет команды

Ниже — паттерн работы для ИИ и для человека в dev-среде. Всё идёт через контейнер, на хост ничего не ставится.

```bash
# Поднять стек
docker compose -f docker-compose.dev.yml up -d

# Выполнить разовую команду внутри контейнера app
docker compose -f docker-compose.dev.yml exec app <команда>

# Разовый запуск в свежем контейнере (удаляется после выхода)
docker compose -f docker-compose.dev.yml run --rm app <команда>

# Типовые сценарии
docker compose -f docker-compose.dev.yml exec app npm test
docker compose -f docker-compose.dev.yml exec app go test ./...
docker compose -f docker-compose.dev.yml exec app pytest

# Миграции БД
docker compose -f docker-compose.dev.yml exec app <команда миграций>
```

Когда нужен новый пакет:

1. Добавить его в манифест (`package.json` / `go.mod` / `requirements.txt` / аналог).
2. Обновить `Dockerfile`, если нужно.
3. Пересобрать образ: `docker compose -f docker-compose.dev.yml build app`.
4. Запустить команду внутри контейнера.

Команды вроде `pip install`, `npm install -g`, `apt install`, `brew install`, `choco install` на хост-машине не выполняются. Правила для ИИ — в [ai/constraints.md](../../ai/constraints.md) и [ai/anti-patterns.md](../../ai/anti-patterns.md).

## Правила безопасности сред

- Реальные секреты не попадают в `.env.example` и не коммитятся в репозиторий.
- Прод-БД недоступна с машины разработчика напрямую.
- ИИ-агент не получает доступа к прод-средам и прод-секретам.
- Прод-деплой всегда запускается человеком.
