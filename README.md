# ФинПлан

## Что это за проект

Batch/ETL-отчёт по планированию производства и остатков ювелирного предприятия по данным 1С
(`Выборка.sql`) с синхронизацией части данных в mcp-БД. Это **не HTTP-сервис**: запуск по
расписанию / по требованию — выгрузка из 1С → трансформация → Excel → запись в mcp-БД.

## Стек и требования к окружению разработчика

- **Git**, **Docker**, **Docker Compose** — на хосте.
- **uv/uvx** — для spec-kit (`/speckit-*`).
- **Node** — для хуков Claude Code (`.claude/hooks/*.mjs`).
- Рантайм языка (вероятно Python) — через контейнер; **стек фиксируется на `/speckit-plan` этапа 1**.
- Локальной БД нет: источники внешние (1С + mcp-БД). Для доступа к mcp-БД — MCP `mssql` (`.mcp.json`).

## Быстрый старт (настройка проекта для разработки)

```bash
git clone <repo>
cd ФинПлан
git remote add upstream <URL общего боевого репозитория>   # работаем в main форка
cp .env.example .env                                        # заполнить креды 1С/mcp-БД (не коммитить)
# docker-compose.dev.yml и команда прогона появятся после /speckit-plan этапа 1
# запуск прогона (batch):   docker compose -f docker-compose.dev.yml run --rm app <команда>
```

> `docker-compose.dev.yml`, `Dockerfile` и точная команда прогона создаются на этапе 1 после выбора
> стека (`/speckit-plan`). До этого репозиторий — каркас процесса (docs/ai/templates/скилы/агенты/хуки).

## Как вести разработку — «Спецификация → План → Разработка»

Жёсткий порядок; без spec и plan кодинг не начинается.

1. Синхронизировать форк: `git fetch upstream && git merge upstream/main`; работать в `main` форка.
2. **Спецификация:** `/speckit-specify «...»` → `specs/NNN-*/spec.md`.
3. `/speckit-clarify` — до 5 уточняющих вопросов; ответы дописываются в spec.
4. **План:** `/speckit-plan` → `plan.md` + `research.md` (Phase 0 — дедупликация через Service Catalog /
   GitLab MCP, см. `docs/process/service-discovery.md`).
5. `/speckit-tasks` — задачи; по каждой `/gitlab-issue`.
6. **Разработка:** `/speckit-implement` — код только в `src/`.
7. `/speckit-git-commit` — коммит с трассировкой `REQ → код → тест`.

Гейты перед MR: `/speckit-analyze`, `/speckit-verify` (→ `verifier`), `/speckit-review` (→ `code-reviewer`);
для расчётных этапов (6–8) — `formula-verifier` на golden-master. Детали — `CLAUDE.md`.

## Как отправить MR

Мерджим `origin/main → upstream/main` **при обновлении версии**, после гейтов. Шаблон —
`templates/merge-request-template.md`, чек-лист — `templates/review-checklist.md`, готовность —
`templates/project-readiness.md`. После push в `origin`: **«Создайте запрос на слияние (форк →
upstream) и дождитесь проверки архитектора.»** MR-пайплайн прогоняет `check`/`test`; прод-прогон —
отдельный шаг из upstream `main`.

## Модель работы (два контура)

`origin` = личный форк (работаем в `main`), `upstream` = общий боевой. Значимое → upstream через MR при
обновлении версии; upstream `main` защищён; CI форка не деплоит (`.fork_guard`). Полная схема —
`docs/process/gitlab-repositories-and-deploy.md`.

## Где что лежит

- `docs/` — процесс, профили, роадмап, архитектурный brief (`docs/00-index.md` — карта).
- `ai/` — правила для модели (ограничения, самопроверка, формат ответа, эскалация).
- `templates/` — шаблоны задач, планов, MR, релиза, памятка по агентам.
- `src/` — исходники (появляются после `/speckit-plan`); `tests/` — тесты, отдельно от `src/`.
- `.claude/skills/` — скилы, `.claude/agents/` — субагенты, `.claude/hooks/` — хуки; `.claude/settings.json` — подключение хуков.
- `.specify/` — spec-kit; `specs/` — спецификации (создаётся при `/speckit-specify`).
- `Выборка.sql` / `Выборка.sel` — входная выборка 1С (T-SQL / BI-формат); `.mcp.json` — конфиг MCP `mssql`.

## Главное правило безопасности

Секреты (1С, mcp-БД) не коммитятся — только env / CI variables (энфорсит хук `secret-scan`).
Прод-прогон самостоятельно не запускать. Настройки MCP не менять — их задаёт корпоративный архитектор ПО.
