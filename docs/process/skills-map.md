# Карта скиллов для разработки с ИИ

Документ описывает, какие скиллы подключать к проекту, в каком порядке и для чего. Канон называет скиллы **по имени, без слэш-префиксов** (правило нейтральных имён); платформенная привязка — каталоги и способ вызова у конкретного агента — в [agent-platforms.md](agent-platforms.md).

Скиллы делятся на три группы:

1. **Ядро spec-driven** — ставится всегда, это основа для опроса разработчика, фиксации цели и выбора стека.
2. **Git-обвязка spec-kit** — автоматизирует работу с ветками и коммитами внутри spec-driven потока.
3. **Специализированные скиллы по стеку** — подключаются только когда выбран соответствующий стек (после `speckit-plan`).

## Ядро spec-driven (всегда)

Ставится вместе со spec-kit командой `specify init .` в шаге 2 инициализации проекта. Это базовый конвейер от идеи до задач.

| Скилл | Назначение | Когда вызывать |
|---|---|---|
| `speckit-constitution` | Фиксирует принципы проекта: цели, non-negotiable правила, governance. Версионируется, синхронизирует шаблоны. | Один раз при старте проекта и при изменении принципов. |
| `speckit-specify` | Превращает свободное описание фичи в структурированный spec (WHAT, не HOW). Создаёт `specs/NNN-<name>/spec.md` и чек-лист качества требований. | Старт каждой новой фичи или большой задачи. |
| `speckit-clarify` | До 5 точечных вопросов по таксономии: скоуп, модель данных, UX, NFR, интеграции, edge-cases, терминология, критерии готовности. Ответы зашиваются в spec в раздел `## Clarifications`. | После `specify`, до `plan`. Ключевой инструмент опроса. |
| `speckit-plan` | Implementation planning + Phase 0 Research: закрывает NEEDS CLARIFICATION, для каждого технологического выбора проводит research и фиксирует `Decision / Rationale / Alternatives considered` в `research.md`. Генерирует `data-model.md`, `contracts/`, `quickstart.md`. | После `clarify`. Здесь выбирается и обосновывается стек. |
| `speckit-tasks` | Из spec + plan генерирует зависимо-упорядоченный `tasks.md`. | После `plan`. |
| `speckit-checklist` | «Unit-тесты для требований» — проверяет качество самих формулировок. | Для задач со средним и высоким риском. |
| `speckit-analyze` | Кросс-анализ `spec ↔ plan ↔ tasks` на согласованность. | Перед переходом к `implement`. |
| `speckit-implement` | Исполнение задач из `tasks.md` с учётом spec и plan. | Непосредственная разработка. |

## Git-обвязка spec-kit (всегда)

Автоматизирует работу с ветками и коммитами внутри форка. В модели двух контуров (форк + upstream) git-обвязка опциональна: можно работать прямо в `main` форка. См. [gitlab-repositories-and-deploy.md](gitlab-repositories-and-deploy.md).

| Скилл | Назначение |
|---|---|
| `speckit-git-initialize` | Инициализация git-репозитория для spec-kit проекта. |
| `speckit-git-feature` | Создание feature-ветки с нумерацией (sequential или timestamp). |
| `speckit-git-commit` | Авто-коммит изменений после spec-kit команд (настраивается через `git-config.yml`). |
| `speckit-git-validate` | Валидация имени текущей ветки по соглашению. |
| `speckit-git-remote` | Определение URL remote для интеграций. |

## Мост к GitLab (всегда)

Spec-kit из коробки умеет экспортировать задачи только в GitHub. У нас GitLab, поэтому вместо штатного `speckit-taskstoissues` подключаем отдельный скилл:

| Скилл | Назначение |
|---|---|
| `gitlab-issue` | Создаёт GitLab issue по шаблону на основе переменных окружения (`GITLAB_TOKEN`, `PROJECT_ID`, `GITLAB_URL`). Используется для экспорта задач из `tasks.md` в GitLab. |

Токен GitLab хранится в переменных окружения или secret manager, не в коде и не в `.env`-файлах репозитория.

## Кодовые гейты перед MR (всегда)

Гейты — **рецепты** (`.goose/recipes/`): параметры, модель, состав расширений и делегирование
субагентам задаются рецептом, гейт работает в изолированной сессии. Вызов — рецептом
`speckit-verify` / `speckit-review` или словами «прогони гейт verify».

| Рецепт | Назначение |
|---|---|
| `speckit-verify` | Независимая проверка изменения vs spec (делегирует субагента `verifier`): трасса REQ→код→проверка, прогон проверок проекта; дополнительно прогоняет наблюдательные скрипты плагина standards-hooks (CLI-режим `--gate`) и возвращает их замечания модели — компенсация наблюдательности PostToolUse; блок MR при FAIL. |
| `speckit-review` | Ревью diff перед MR (делегирует субагента `code-reviewer`): баги / безопасность / принципы; блок MR при must-fix. |

Гейты устанавливаются всегда; **прогоняются — по предмету изменения**: проверка расчёта нужна только
когда меняются числа, ревью — когда менялся код. Маршрут —
[risk-classification.md](risk-classification.md); цикл, предел трёх прогонов и формат вердикта —
[quality-gates.md](quality-gates.md).

## Агенты (всегда)

Живут в `.agents/agents/` канона стандарта и копируются в проект как есть (фронтматтер
`name`/`description`/`model`; см. [../../.agents/agents/README.md](../../.agents/agents/README.md)). Вызываются оркестратором; проверяющих запускают гейты выше.

| Агент | Модель | Роль |
|---|---|---|
| `explorer` | glm-5.3-flash | read-only разведка кода (карта `путь:строка`); перед планированием (`speckit-plan`) |
| `verifier` | glm-5.3 | независимая проверка изменения vs spec (запускается гейтом `verify`) |
| `code-reviewer` | glm-5.3 | ревью diff перед MR (запускается гейтом `review`) |

Доменные/стек-агенты (напр. финансовый `formula-verifier`) — по ситуации, в проектном `.agents/agents/`.

## Хуки-энфорсмент (всегда)

Подключаются плагином в `.agents/plugins/` (события и структура — [agent-platforms.md](agent-platforms.md); состав и сборка — [../../.agents/plugins/standards-hooks/README.md](../../.agents/plugins/standards-hooks/README.md)).

| Хук | Что делает |
|---|---|
| `guard-src` | блок правок `src/**` без активной задачи (`.specify/feature.json` / `.specify/task-spec.active`) |
| `secret-scan` | блок записи вероятных секретов в код |

Стек-хуки (авто-`typecheck`, авто-тест) — по ситуации, после настройки тестов.

## Поиск существующих сервисов (всегда)

Любая новая возможность или внешняя интеграция сначала проверяется в GitLab и в каталоге сервисов — см. [service-discovery.md](service-discovery.md). Используются два MCP, развёрнутых на сервере компании, см. [mcp-installation.md](mcp-installation.md).

| Инструмент | Назначение |
|---|---|
| **GitLab MCP** | Поиск по проектам, файлам, issues и MR в GitLab. Находит упоминания возможности даже в репозиториях, в которых запись `docs/service-catalog-entry.yml` ещё не заполнена. |
| **Service Catalog MCP** | Поиск по агрегированному индексу: `capabilities`, `keywords`, `tags`. Читает `docs/service-catalog-entry.yml` из каждого проекта в GitLab. |

Триггер вызова — автоматический: внутри `speckit-plan` phase 0 при обнаружении новой интеграции и внутри `speckit-clarify` при вопросе о внешней возможности.

## Специализированные скиллы по стеку (по ситуации)

Подключаются после того, как `speckit-plan` зафиксировал выбор стека в `research.md`. Включать всё сразу — шум.

### Go / backend

| Скилл | Когда |
|---|---|
| `cc-skills-golang` | Общий Go-скилл: язык, тесты, безопасность, observability. |
| `go-microservice-scaffold` | Стартовая структура Go-микросервиса с clean architecture. |
| `repository-pattern` | Repository-слой на sqlx/pgx для PostgreSQL. |
| `db-migrations` | SQL-миграции в формате golang-migrate. |
| `grpc-proto` | `.proto` файлы и генерация gRPC клиента/сервера, grpc-gateway. |
| `kafka-patterns` | Kafka producer/consumer, DLQ, outbox pattern. |
| `event-sourcing` | Event store, агрегаты, проекции, снапшоты (CQRS). |

### Frontend / React

| Скилл | Когда |
|---|---|
| `mantinedev` | Коллекция скиллов для компонентов Mantine (Combobox и прочие). |
| `material-3-skill` | Material Design 3 UI-система. |

### 1С

| Скилл | Когда |
|---|---|
| `cc-1c-skills` | Полный цикл разработки на 1С:Предприятие 8.3 — конфигурации, расширения, обработки, публикация, тестирование через веб-клиент. |

## Когда вызывать скиллы

Привязка к фазам работы. Если скилл не указан — он не нужен на этом шаге.

### При старте проекта (один раз)

| Шаг | Скилл | Зачем |
|---|---|---|
| Инициализация git | `speckit-git-initialize` | Создать репозиторий и первый коммит. |
| Фиксация принципов | `speckit-constitution` | Цели, non-negotiable правила, governance. |

### При старте новой фичи

| Шаг | Скилл | Зачем |
|---|---|---|
| Создать рабочую ветку (опц.) | `speckit-git-feature` | Ветка внутри форка; в модели двух контуров можно работать прямо в `main` форка. |
| Черновик спеки | `speckit-specify «описание»` | Превратить идею в spec.md. |
| Опрос пробелов | `speckit-clarify` | До 5 точечных вопросов, ответы в spec. |
| План и research | `speckit-plan` | `research.md` с выбором стека + `data-model.md` + `contracts/`. |
| Разбиение на задачи | `speckit-tasks` | `tasks.md` с зависимостями. |
| Проверка качества требований | `speckit-checklist` | Для среднего и высокого риска. |
| Экспорт задач в GitLab | `gitlab-issue` | По каждой задаче из `tasks.md`. |

### При разработке задачи

| Шаг | Скилл | Зачем |
|---|---|---|
| Исполнение | `speckit-implement` | Следование `tasks.md` с учётом spec и plan. |
| Работа со стеком | Стековые скиллы | `cc-skills-golang`, `db-migrations`, `grpc-proto`, `kafka-patterns`, `mantinedev`, `cc-1c-skills` — только те, что активны в `project-profile.md`. |

### Перед Merge Request

| Шаг | Скилл | Зачем |
|---|---|---|
| Кросс-проверка артефактов | `speckit-analyze` | Согласованность `spec ↔ plan ↔ tasks`. |
| Самопроверка ИИ | — | По [ai/self-checks.md](../../ai/self-checks.md) — без скилла, ручной проход. |
| Валидация имени ветки | `speckit-git-validate` | Ветка соответствует соглашению. |
| Авто-коммит (опционально) | `speckit-git-commit` | Настраивается как хук `after_*` в `git-config.yml`. |

### Merge и деплой

На этом этапе скиллы не нужны. Работает стандартная цепочка: работа в `main` форка → MR `origin/main → upstream/main` при обновлении версии → автодеплой кандидата на тест (MR-пайплайн) → merge в upstream `main` → ручной прод-деплой.

### Памятка по триггерам

- **«Новая идея/баг»** → `speckit-git-feature` + `speckit-specify`.
- **«Спека есть, но многое непонятно»** → `speckit-clarify`.
- **«Спека ясна, надо выбрать стек/БД/паттерн»** → `speckit-plan`.
- **«План готов, нужны задачи»** → `speckit-tasks`.
- **«Требования сырые»** → `speckit-checklist`.
- **«Много артефактов, проверить согласованность»** → `speckit-analyze`.
- **«Задачи надо завести в GitLab»** → `gitlab-issue`.
- **«Пишу Go-код»** → подключить соответствующий стек-скилл (`cc-skills-golang`, `repository-pattern`, и т.д.).

## Как онбординг-поток ложится на наш процесс

```
1. specify init .                     (spec-kit + ядровые скиллы)
2. speckit-constitution              → цели, принципы, границы проекта
3. Первая фича:
   speckit-specify «описание»         → specs/NNN-*/spec.md
   speckit-clarify                    → до 5 вопросов, ответы в spec
   speckit-plan                       → research.md (выбор стека), data-model, contracts
   speckit-tasks                      → tasks.md
   /gitlab-issue ... (по каждой)      → задачи в GitLab
4. Дальше — наш стандарт:
   - task-spec (на основе tasks.md)
   - самопроверка → MR форк → upstream `main` → прод вручную
```

Шаги 2–3 — это и есть «опрос разработчика перед началом разработки»: `constitution` фиксирует рамки проекта, `clarify` закрывает пробелы в постановке, `plan` подбирает стек с обоснованием.

## Где скиллы физически живут

- **Канон goose — `.agents/skills/` репозитория стандарта** (фронтматтер `name`+`description`, тела
  вендоренного spec-kit с патчами — [DIVERGENCE](../../.agents/skills/DIVERGENCE.md)). В проект
  копируются целиком: `cp -r .agents/skills/* <проект>/.agents/skills/`. Команда `specify init .`
  разворачивает `.specify/` (шаблоны, скрипты), но кладёт скиллы в платформенную структуру (у Claude Code — `.claude/skills/`; канон goose — `.agents/skills/`) —
  после ре-инита применить патчи DIVERGENCE и перенести тела в `.agents/skills/`.
- **Гейт-рецепты** — `.goose/recipes/` канона (`speckit-verify.yaml`, `speckit-review.yaml`), копируются в
  `<проект>/.goose/recipes/`.
- **Агенты и хуки** — `.agents/agents/` и плагин `.agents/plugins/standards-hooks/` канона, копируются
  как есть (структура плагина — [agent-platforms.md](agent-platforms.md); см. [`.agents/agents/README.md`](../../.agents/agents/README.md),
  [`.agents/plugins/standards-hooks/README.md`](../../.agents/plugins/standards-hooks/README.md)).
- **Результаты работы скиллов** (spec.md, plan.md, tasks.md, research.md) — коммитятся в репозиторий проекта и проходят стандартный MR-процесс.

## Правила подключения

- **Не включайте всё подряд.** Лишние скиллы растягивают контекст ИИ и создают шум. Добавляйте стек-скилл только после того, как решение по стеку принято в `research.md`.
- **Ядро всегда фиксированное.** Ядро не зависит от стека и не меняется от проекта к проекту.
- **Изменение ядра фиксируется в конституции.** Если ядро расширяется, это отражается в `speckit-constitution` с увеличением версии.
- **Стековые скиллы — в `project-profile.md`.** Список активных стековых скиллов перечисляется в профиле проекта, чтобы новый человек в проекте быстро понял, что подключать.
