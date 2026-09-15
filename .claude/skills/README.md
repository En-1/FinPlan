# Обязательные скиллы

Каталог содержит полный набор скиллов, которые подключаются к **каждому** проекту. Стековые скиллы (Go, React, 1С, DB и т.п.) здесь не живут — они подключаются по ситуации, см. [docs/process/skills-map.md](../docs/process/skills-map.md).

## Как подключить в новый проект

Скопируйте содержимое в `.claude/skills/` нового проекта (или целевого каталога, откуда Claude Code подхватывает скиллы на вашей машине):

```bash
cp -r skills/* <new-project>/.claude/skills/
```

После копирования скиллы становятся доступны как `/speckit-*`, `/gitlab-issue`, и автоматически используются в рамках spec-driven потока.

## Состав (15 скиллов)

### Ядро spec-driven (9)

| Скилл | Когда вызывать |
|---|---|
| [speckit-constitution](speckit-constitution/SKILL.md) | Один раз при старте проекта — зафиксировать принципы. |
| [speckit-init-env](speckit-init-env/SKILL.md) | Один раз при старте проекта (или при добавлении нового инструмента в стек) — создать/проверить ignore-файлы. Не часть `/speckit.implement`. |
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

- **GitLab MCP** и **Service Catalog MCP** — развёрнуты на сервере компании, см. [docs/process/mcp-installation.md](../docs/process/mcp-installation.md). MCP — это не скиллы; они подключаются через `claude_code_config.json`.
- **Стековые скиллы** — отдельно, по результатам `speckit-plan`. Полный список — в [docs/process/skills-map.md](../docs/process/skills-map.md) в разделе «Специализированные скиллы по стеку».

## Обновление набора

- Замена или добавление обязательного скилла — только через MR в этот репозиторий-стандарт.
- Смена версии ядра — с увеличением версии в `speckit-constitution` проекта, который использует новый набор.
- Если скилл устарел — помечается `status: deprecated` в SKILL.md (или в сопроводительной записке) и удаляется следующим плановым MR.

## Источники

- Ядро `speckit-*` и git-обвязка — `github/spec-kit` (см. `metadata.author` в каждом SKILL.md).
- `gitlab-issue` — внутренняя сборка, адаптирована под GitLab API и наш формат задач.
- `speckit-init-env` — не из апстрима: выделен из `speckit-implement` (Ш7, эпик «расход
  лимитов»). Расхождения с пиновым upstream spec-kit и что делать при ре-init — [DIVERGENCE.md](DIVERGENCE.md).
