# Расхождение с upstream spec-kit (актуальная версия)

> Канон скиллов goose — `.agents/skills/` (исторический каталог `skills/` удалён на Ф5
> миграции 2026-10-30; этот файл — единственная актуальная запись расхождений). Портируемые тела —
> вендоренный spec-kit; правки не апстримятся, при ре-ините возвращаются upstream-версией.

Скиллы `speckit-*` вендорены из `github/spec-kit` пиновано: коммит `292eaa6c`
(spec-kit `0.12.10.dev0`), командой

```
uvx --from git+https://github.com/github/spec-kit.git@292eaa6c specify init . --script sh
```

**Ре-init тем же коммитом молча вернёт то, что перечислено ниже** — правки держатся только
здесь и в раскатанных копиях. История правок: Ш7 эпика «расход лимитов»
(`journal/roadmap-epic-limits.md`, `journal/meta-chat-handoff.md`) и Ф3 миграции goose
(`journal/openings/canon-change-2026-10-13.md`). Записка, не гейт.

## Что расходится

### 1. Удалён блок `Pre-Execution Checks` / `Post-Execution Checks` (и их inline-варианты
   `N. Check for extension hooks`) — восемь скиллов

`speckit-analyze`, `speckit-checklist`, `speckit-clarify`, `speckit-constitution`,
`speckit-implement`, `speckit-plan`, `speckit-specify`, `speckit-tasks`.

Блок читает `.specify/extensions.yml`, фильтрует хуки по `enabled`, выводит `EXECUTE_COMMAND`.
**Файл `.specify/extensions.yml` не существует в проектах** — блок был мёртв целиком,
15 416 символов (13% суммарного объёма скиллов).

Что НЕ тронуто: `speckit-git-*` (git-обвязка, 5 скиллов) хуки *использует* — там же живёт
`speckit-git-commit`, который читает `after_<command>`/`before_<command>` из контекста вызова
(не из `extensions.yml`). `speckit-specify` сохранил упоминания `before_specify` — это ссылка
на реальный git-хук ветки, а не на снятый блок.

**Если апстрим снова добавит блок при ре-init:** удалить его повторно теми же двумя паттернами
(секция `## Pre-Execution Checks` перед первым содержательным заголовком; секция
`## Post-Execution Checks` либо последний пронумерованный шаг `Check for extension hooks` — в
зависимости от скилла) из тех же восьми файлов.

### 2. Шаг 4 `speckit-implement` («Project Setup Verification») вынесен в отдельный скилл
   `speckit-init-env`

Было 2 893 символа (27% файла) внутри `speckit-implement` — проверка/создание `.gitignore` и
дюжины других ignore-файлов на каждый прогон, бесполезная на проекте с уже готовым `.gitignore`.
Текст перенесён без изменений в `speckit-init-env/SKILL.md` (одноразовый скилл), из
`speckit-implement` шаг удалён, оставшиеся шаги перенумерованы (5→4 … 9→8).

**Если апстрим переиграет шаг 4:** снова вырезать его текст из `speckit-implement` (шаг
"Project Setup Verification" сразу после "Load and analyze the implementation context") в
`speckit-init-env`, перенумеровать оставшиеся шаги.

### 3. `research.md` убран из входного набора шага 3 `speckit-implement`

Только из `implement`. В `speckit-plan` (где `research.md` генерируется, Phase 0) и
`speckit-analyze` (где читается для сверки с отвергнутыми альтернативами) чтение **осталось** —
там его удаление стирало бы память об отвергнутых вариантах. `speckit-tasks` не тронут
(опциональный вход для setup-задач).

**Если апстрим переиграет шаг 3:** убрать строку `**IF EXISTS**: Read research.md for technical
decisions and constraints` только из `speckit-implement`, не трогая `speckit-plan` и
`speckit-analyze`.

### 4. `speckit-clarify` — два изменения

**а)** Шаг 5 (интеграция ответа в спеку): было "Save the spec file AFTER each integration
(atomic overwrite)" — полная перезапись файла до пяти раз за прогон. Заменено на точечный
`Edit` (вставка/замена только строки `Clarifications` и затронутого раздела); сохранение после
каждого ответа сохранено, поменялся только механизм записи.

**б)** Шаг 4 (цикл вопросов): было "Present EXACTLY ONE question at a time" — пять отдельных
ходов. Заменено на две волны: Q1–Q3 вместе → ответы → при незакрытых high-impact неясностях и
неисчерпанной квоте — Q4–Q5 вместе → ответы. Ранняя остановка сохранена явно. Полная
пакетизация (все 5 вопросов одним ходом) НЕ сделана: убивает раннюю остановку.

**Если апстрим переиграет шаг 4/5:** повторить оба изменения по этому описанию.

### 5. Порт под goose (Ф3, 2026-10-13): `.agents/skills/` и замена `$ARGUMENTS`

Тела скопированы из `skills/` без изменений, КРОМЕ вычитки на `$ARGUMENTS` — подстановки
аргументов слэш-команд в goose нет (риск R2), аргумент скилл берёт из текста запроса
пользователя:

- блок `## User Input` (`$ARGUMENTS` в ```text```-фence) заменён на пояснение «The user input is
  the request text that triggered this skill …» — 10 файлов;
- `Context for prioritization: $ARGUMENTS` (`speckit-clarify`) и `Context for task generation:
  $ARGUMENTS` (`speckit-tasks`) → «the user's request (see User Input above)»;
- `## Context` `$ARGUMENTS` (`speckit-analyze`) → «The user request text (see User Input above)»;
- упоминания `` `$ARGUMENTS` `` в правилах (`speckit-checklist`, 2 шт.) → «the user's request»;
- абзац `speckit-specify` про «text the user typed after `/speckit.specify`» → «text of the
  user's request that triggered this skill».

Осознанно НЕ менялось (минимум расхождений с upstream): слэш-имена `/speckit.*` в телах (это
имена скиллов, goose загружает по имени без слэша — читается моделью корректно), фронтматтер
`compatibility`/`metadata` (goose требует `name`+`description`, лишние ключи не мешают —
проверено живой сессией Ф3).

### 6. Требование полноты edge-cases в `speckit-specify` (Ф5, 2026-10-30)

Зонд RU/EN Ф4 (R4) показал: на русской постановке модель разворачивает требования сдержаннее
(3 US/6 FR против 4 US/13 FR на идентичной задаче EN) — разница в глубине развёртки, не в языке.
Лечение — явное требование полноты в чек-листе спецификации.

- строка чек-листа «Edge cases are identified» усилена: каждое требование несёт явно
  перечисленные краевые случаи (пустые/нулевые входы, границы диапазонов, локальные форматы
  чисел/дат, кавычки/переносы в значениях, идемпотентность повторных запусков); неперечисленный
  край = не идентифицирован.

**Если апстрим снова вернёт краткую строку:** заменить её на усиленную формулировку выше.

**Гейты ушли из скиллов в рецепты:** `speckit-verify` и `speckit-review` — не скиллы, а рецепты
`.goose/recipes/*.yaml` (параметры, модель, состав расширений, делегирование субагентам
verifier/code-reviewer, вызов наблюдательных скриптов плагина standards-hooks). Ре-инит spec-kit
их не переопределяет; исторические SKILL.md гейтов остаются в `skills/` до Ф5.

**Если ре-init spec-kit:** `specify init` кладёт тела в `.claude/skills/` (Claude-структура) —
применить патчи 1–4 к свежим телам, перенести в `.agents/skills/`, применить $ARGUMENTS-замены
из этого раздела (5-й патч), `.claude/skills/` удалить. Скрипт порта — `scripts/port-skills-to-goose.mjs` (копирование + все замены 5-го патча).

### 7. Шаг 3 `speckit-plan` («Agent context update») пропускается на Hermes (28.12.2026)

Трасса окна ФПЛ 037 (F21): правка `AGENTS.md` из автономного окна на Hermes требует ручного `Approve`
и подвешивает прогон до вмешательства владельца. В шаг 3 добавлен подпункт: на Hermes шаг пропускается,
отложенное обновление контекста фиксируется строкой в `docs/backlog.md` для планирующего или мета-чата.
Норма — `docs/process/agent-platforms.md`, п. 5 («Защитные файлы — не из автономного окна»). На goose
шаг выполняется как раньше.

**Если ре-init вернёт шаг без подпункта:** добавить подпункт дословно (три строки, начиная
`- On Hermes (autonomous window): skip this step`).

## Чего это расхождение не касается

`speckit-git-*` (5 скиллов), `gitlab-issue` — не переопределяются upstream (обвязка, не
вендоренный spec-kit код; переносятся как есть). Гейты `speckit-verify`/`speckit-review` —
рецепты, вне upstream.

## Замер объёма (символы, `String.length`, единый метод)

| | Было (HEAD до Ш7) | После Ш7 (`skills/`) | После Ф3 (`.agents/skills/`, 15 скиллов) |
|---|---|---|---|
| Сумма по канону | 114 018 | 94 779 | 93 837 |

Гейты verify/review (2 344 симв. суммарно) уехали в рецепты — в сумму скиллов не входят.
