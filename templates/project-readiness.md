# Готовность проекта

> **КОПИЯ СТАНДАРТА.** Канон — `standarts/templates/project-readiness.md`; при расхождении
> главнее канон. Обновляет мета-чат при раскатке, руками этот файл не правим.

Проектный чек-лист, по которому архитектор и ревьюер сверяют состояние репозитория **перед запуском работы** и **перед первым релизом**. Per-релизный чек-лист — отдельный, [release-readiness.md](release-readiness.md). Этот чек-лист — про сам репозиторий и его документы.

Каждый пункт должен быть подтверждён артефактом (файл, ссылка, вывод команды). Молчаливые галочки не принимаются — см. [self-checks.md](../ai/self-checks.md).

## Структура и обязательные файлы

- [ ] `README.md` самодостаточный, читается без внешнего контекста (см. [repository-standard.md](../docs/process/repository-standard.md)).
- [ ] `src/` существует; в корне репозитория нет исходных файлов кроме конфигурационных.
- [ ] `tests/` существует; тесты лежат отдельно от исходников.
- [ ] `Dockerfile` собирает runtime-образ из `src/`; `docker-compose.dev.yml` запускается локально (`docker compose -f docker-compose.dev.yml up`).
- [ ] Runtime-контейнер стартует, слушает ожидаемый порт, `/healthz` отвечает изнутри контейнера, Docker health = `healthy`.
- [ ] Для Node/Next.js явно заданы `HOSTNAME=0.0.0.0`, `PORT=8080`, `EXPOSE 8080`; `/healthz` реализован настоящим route handler'ом.
- [ ] Миграции, seed и import не запускаются в `CMD` основного app-контейнера.
- [ ] `.gitlab-ci.yml` валиден. Для **внутреннего контура** во всех runner-job'ах присутствует `tags: [int_service]`.
- [ ] `CODEOWNERS` заполнен.
- [ ] `AGENTS.md` (+ `.goosehints` для goose) есть и ссылается на `ai/constraints.md`, `ai/self-checks.md`, `templates/task-spec.md`.

## Документы для каталога и архитектуры

- [ ] `docs/service-catalog-entry.yml` заполнен: технические поля (`capabilities`, `keywords`, `tags`, `dependencies`, `repository`, endpoints) **и** бизнес-смысл (`description`, `business_value`, `audience`, `use_cases`, `functional_scope`, `out_of_scope`, `owner`).
- [ ] `docs/project-profile.md` заполнен, в том числе `capabilities_provided` и `capabilities_consumed`.
- [ ] `docs/deployment-profile.md` заполнен: среды, БД в `prod`, владельцы выкладки, план отката, наблюдаемость.
- [ ] `docs/architecture-brief.md` заполнен и согласован архитектором (см. [architecture-brief-template.md](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/architecture-brief-template.md)). Раздел «Открытые вопросы для архитектора» пуст или эскалирован.

## Дедупликация возможностей через MCP

- [ ] Для каждой `capabilities_provided` и каждой внешней интеграции выполнен поиск в Service Catalog MCP (`search_by_capability`) и GitLab MCP (`search_in_repositories`). См. [service-discovery.md](../docs/process/service-discovery.md).
- [ ] Результат поиска зафиксирован в `specs/*/research.md` (Phase 0) в формате `Decision / Rationale / Alternatives considered`.
- [ ] Если найден подходящий существующий сервис — есть явное решение «использовать / не использовать»; «не использовать» обосновано в `research.md`.
- [ ] Новые `capabilities_provided` появятся в индексе Service Catalog MCP после ближайшего scan'а (или вызвать `refresh_catalog`).
- [ ] При недоступности MCP — факт зафиксирован в ответе пользователю и в `research.md`, выполнен ручной поиск.

## Качество кода и тестов

- [ ] CI зелёный в форке и/или в MR-пайплайне (форк → upstream).
- [ ] Линтеры и `typecheck:strict` подключены и **зелёные** локально и в CI (конвенции — [testing-baseline.md](../docs/process/testing-baseline.md)).
- [ ] Покрытие тестами соответствует уровню риска проекта (см. [risk-classification.md](../docs/process/risk-classification.md)).
- [ ] Контрактные тесты для публичных API есть (если применимо).
- [ ] Команды локальных проверок описаны в README или в `AGENTS.md`.

## Безопасность

- [ ] В репозитории нет секретов: `git log --all -S` по типичным паттернам токенов не находит совпадений.
- [ ] `.env.example` без реальных значений.
- [ ] Production-секреты: где хранятся, кто имеет доступ, как ротируются — описано в `deployment-profile.md`.
- [ ] Зависимости проверены на известные уязвимости (например, `pip-audit`, `npm audit`, `trivy`).
- [ ] Базовые требования безопасности из [security-baseline.md](../docs/process/security-baseline.md) выполнены.

## Эксплуатация и наблюдаемость

- [ ] Health-эндпоинты (`/healthz`, `/readyz`, `/version`) реализованы и описаны в `deployment-profile.md`; CI проверяет runtime image и post-deploy Docker health.
- [ ] Метрики `/metrics` отдаются в формате, описанном в [observability.md](../docs/process/observability.md).
- [ ] Логи структурированы (JSON), request/trace ID проброшен.
- [ ] Алерты и SLO зафиксированы в `deployment-profile.md`.
- [ ] Runbook для базовых инцидентов есть в `docs/runbooks/`.

## Архитектурный надзор

- [ ] `docs/architecture-brief.md` прочитан архитектором; статус — «согласован».
- [ ] ADR заведены для нетривиальных решений (`docs/adr/`).
- [ ] Зависимости от других сервисов (`capabilities_consumed`) согласованы с владельцами этих сервисов.
- [ ] Контур развёртывания (внутренний / внешний) выбран и видно его следствие в `.gitlab-ci.yml`.

## Что считается «непройдено»

- Ссылка на «черновик», который не обновлялся при последних изменениях.
- Поле, заполненное «TBD» или «—» без отдельного TODO с владельцем и сроком.
- Чек-лист, отмеченный «✅», но артефакта приложить нельзя.
