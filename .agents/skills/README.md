# Обязательные скиллы (goose)

Каталог `.agents/skills/` — канон скиллов goose (историческая Claude-версия каталога `skills/`
удалена на Ф5 миграции 2026-10-30; тела — те же, с заменой `$ARGUMENTS` → «аргумент из запроса
пользователя»; гейты `speckit-verify`/`speckit-review` живут рецептами в `.goose/recipes/`).
Расхождения с пиновым upstream spec-kit — [DIVERGENCE.md](DIVERGENCE.md).

Набор подключается к **каждому** проекту. Стековые скиллы (Go, React, 1С, DB и т.п.) здесь не
живут — они подключаются по ситуации, см. [docs/process/skills-map.md](../../docs/process/skills-map.md).

## Как подключить в новый проект

Скопируйте каталог в `.agents/skills/` проекта (goose подхватывает скиллы оттуда автоматически;
загрузка в окне — по имени скилла):

```bash
cp -r .agents/skills/* <new-project>/.agents/skills/
```

Раскатка обновлений в действующие проекты — реестром
[standard-copies.md](../../docs/process/standard-copies.md) (режим «точно»: у SKILL.md нет H1,
врезка «КОПИЯ СТАНДАРТА» не ставится).

## Состав (15 скиллов)

### Ядро spec-driven (9)

| Скилл | Когда вызывать |
|---|---|
| [speckit-constitution](speckit-constitution/SKILL.md) | Один раз при старте проекта — зафиксировать принципы. |
| [speckit-init-env](speckit-init-env/SKILL.md) | Один раз при старте проекта (или при добавлении нового инструмента в стек) — создать/проверить ignore-файлы. |
| [speckit-specify](speckit-specify/SKILL.md) | Старт каждой новой фичи — превратить описание в `spec.md`. |
| [speckit-clarify](speckit-clarify/SKILL.md) | После `specify` — до 5 уточняющих вопросов в `spec.md`. |
| [speckit-plan](speckit-plan/SKILL.md) | После `clarify` — `research.md` с выбором стека, `data-model.md`, контракты. |
| [speckit-tasks](speckit-tasks/SKILL.md) | После `plan` — `tasks.md` с зависимостями. |
| [speckit-checklist](speckit-checklist/SKILL.md) | Для среднего и высокого риска — проверить качество требований. |
| [speckit-analyze](speckit-analyze/SKILL.md) | Перед MR — согласованность spec/plan/tasks. |
| [speckit-implement](speckit-implement/SKILL.md) | Исполнение задач из `tasks.md`. |

### Git-обвязка spec-kit (5)

| Скилл | Когда вызывать |
|---|---|
| [speckit-git-initialize](speckit-git-initialize/SKILL.md) | Один раз при старте — инициализировать git-репозиторий. |
| [speckit-git-feature](speckit-git-feature/SKILL.md) | Старт новой фичи — рабочая ветка (опционально; в модели двух контуров можно работать прямо в `main` форка). |
| [speckit-git-commit](speckit-git-commit/SKILL.md) | Хук `after_*` — авто-коммит после spec-kit команд (настраивается в `git-config.yml`). |
| [speckit-git-validate](speckit-git-validate/SKILL.md) | Перед MR — проверить имя текущей ветки. |
| [speckit-git-remote](speckit-git-remote/SKILL.md) | Служебный — определить URL origin для интеграций. |

### Мост к GitLab (1)

| Скилл | Когда вызывать |
|---|---|
| [gitlab-issue](gitlab-issue/SKILL.md) | После `tasks` — по каждой задаче создать GitLab issue. Заменяет штатный `speckit-taskstoissues` (тот умеет только GitHub). |

## Что должно быть подключено дополнительно

- **MCP GitLab** и **Service Catalog MCP** — развёрнуты на сервере компании, подключаются в goose
  как remote extensions; см. [docs/process/mcp-installation.md](../../docs/process/mcp-installation.md).
- **Гейт-рецепты** `speckit-verify` / `speckit-review` — `.goose/recipes/` (не скиллы); запуск —
  обвязкой `scripts/run-gate.ps1`.
- **Стековые скиллы** — отдельно, по результатам `speckit-plan`. Полный список — в
  [docs/process/skills-map.md](../../docs/process/skills-map.md), раздел «Специализированные
  скиллы по стеку».

## Обновление набора

- Замена или добавление обязательного скилла — только через MR в этот репозиторий-стандарт.
- Смена версии ядра — с увеличением версии в `speckit-constitution` проекта, который использует новый набор.
- Если скилл устарел — помечается `status: deprecated` в SKILL.md (или в сопроводительной записке) и удаляется следующим плановым MR.

## Источники

- Ядро `speckit-*` и git-обвязка — `github/spec-kit` (см. `metadata.author` в каждом SKILL.md).
- `gitlab-issue` — внутренняя сборка, адаптирована под GitLab API и наш формат задач.
- `speckit-init-env` — не из апстрима: выделен из `speckit-implement` (Ш7, эпик «расход
  лимитов»). Расхождения с пиновым upstream spec-kit и что делать при ре-init — [DIVERGENCE.md](DIVERGENCE.md).
