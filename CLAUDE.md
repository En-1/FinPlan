# CLAUDE.md — ФинПлан

Быстрый контекст агента. Содержательные правила — в `ai/` и `docs/`; здесь только маршрут и ссылки.

## Что за проект

Batch/ETL-отчёт по планированию производства и остатков ювелирного предприятия по данным 1С
(`Выборка.sql`) с синхронизацией части данных в mcp-БД. **Не HTTP-сервис.** Запуск по расписанию/по требованию.

## Маршрут разработки — Спецификация → План → Разработка (обязателен для любой новой задачи)

1. `/speckit-specify «...»` — создаёт `specs/NNN-*/spec.md`.
2. `/speckit-clarify` — до 5 уточняющих вопросов; ответы дописываются в spec.
3. `/speckit-plan` — `plan.md` + `research.md`. **Phase 0 обязательна:** `search_by_capability`
   в Service Catalog MCP и `search_in_repositories` в GitLab MCP по дублированию
   (`docs/process/service-discovery.md`).
4. `/speckit-tasks` — разбиение плана на задачи; по каждой — `/gitlab-issue`.
5. `/speckit-implement` — реализация. **Исходники — только в `src/`** (`docs/process/repository-standard.md`).
6. `/speckit-git-commit`; при обновлении версии — MR `origin/main → upstream/main` по
   `templates/merge-request-template.md`.

> spec-kit уже инициализирован (`.specify/`). Для ре-инита — пин:
> `uvx --from git+https://github.com/github/spec-kit.git@292eaa6c specify init .`

## Запрет на кодинг без spec и plan

Просьба «сделай X» без spec/plan → сначала `/speckit-specify`, объяснив нарушение SDD-маршрута.
Исключение — точечная правка опечатки/конфига с риском «низкий», но и она требует ссылки на `task-spec`.

## Модель работы (два контура)

Работаем в `main` форка (`origin`); значимое → upstream через MR **при обновлении версии**; upstream
`main` защищён, прод-прогон из upstream `main` ручным/по расписанию job-ом; **CI форка не деплоит**
(`.fork_guard`). После успешного `git push` в `origin` напиши: **«Создайте запрос на слияние и
дождитесь проверки архитектора.»** Полная схема — `docs/process/gitlab-repositories-and-deploy.md`.

## Оркестрация агентов

Вы говорите с оркестратором (главной сессией); проверяющих запускают скилы-гейты.

- **`explorer`** (sonnet) — read-only разведка кода, **до `/speckit-plan`** и до правок («покажи, где …»).
- **`/speckit-verify`** → **`verifier`** (opus) — независимая проверка изменения vs spec, после
  `/speckit-implement`, до MR.
- **`formula-verifier`** (opus) — специализация verifier для расчётных этапов (**6–8**): сверка формул/чисел
  на golden-master, «экран == документ 1С». Обязателен на критичных этапах перед MR.
- **`/speckit-review`** → **`code-reviewer`** (opus) — ревью diff перед MR.
- Правки `src/**` — под хуком **`guard-src`** (нужна активная задача `.specify/`); запись секретов
  блокирует **`secret-scan`**. Оба активны в новой сессии Claude Code.

Критичные к корректности гейты (этапы 6–8) держим на `model: opus`, чтобы гейт не даунгрейдился.
Памятка для человека — `templates/agent-workflow.template.md`.

## Планирование и роадмап

Планирующий чат создаёт/обновляет `docs/roadmap.md` (эпик → этапы с риском/статусом/порядком) после
согласования плана. Фиче-чат в начале **читает** `docs/roadmap.md`, по завершении **обновляет** статус
своей строки. Принцип: **одно окно = одна фича**.

## MCP-инструменты

- `mssql` — доступ к mcp-БД (MS SQL), настроен в `.mcp.json` (**не изменять** — конфигурацию задаёт архитектор).
- `gitlab` — поиск по проектам, файлам, issues, MR в GitLab (`http://10.0.3.71:8990/mcp`).
- `service-catalog` — поиск по каталогу сервисов (capabilities, keywords, tags; `http://10.0.3.71:8991/mcp`).

Правила использования — `docs/process/service-discovery.md`. Настройка — `docs/process/mcp-installation.md`, шаг 6.

## Установленные скиллы (`.claude/skills/`)

Ядро spec-driven: `speckit-constitution` (принципы, один раз), `speckit-specify` (старт фичи),
`speckit-clarify` (уточнения), `speckit-plan` (стек/`research.md`), `speckit-tasks` (задачи),
`speckit-checklist` (качество требований, средний/высокий риск), `speckit-analyze` (согласованность
перед MR), `speckit-implement` (реализация), `speckit-converge` (добор оставшейся работы).
Гейты: `speckit-verify` (→ verifier), `speckit-review` (→ code-reviewer).
Git-обвязка: `speckit-git-initialize/-feature/-commit/-validate/-remote`.
Мост к GitLab: `gitlab-issue` (issue по каждой задаче; заменяет GitHub-экспорт).

**Стековые скиллы (1С, DB и т.п.) подключаются после `/speckit-plan`** по результатам выбора стека
(вероятно `cc-1c-skills`, `db-migrations`).

## Правила безопасности

Секреты (1С, mcp-БД) — только env / CI variables, **никогда в репозитории** (энфорсит `secret-scan`).
Прод-прогон самостоятельно не запускать. Настройки MCP не менять — их задаёт корпоративный архитектор ПО.
Входные артефакты `Выборка.sel`, `Выборка.sql`, `.mcp.json` не изменять без явной задачи.

## Обязательные ссылки

`docs/01-start-here.md` · `ai/constraints.md` · `ai/self-checks.md` · `ai/escalation-rules.md` ·
`templates/task-spec.md` · `templates/llm-task-prompt.md` · `templates/review-checklist.md` ·
`templates/project-readiness.md` · `docs/process/service-discovery.md` · `docs/process/testing-baseline.md` ·
`docs/roadmap.md`
