# standards-hooks — процессные хуки-энфорсменты (goose)

Плагин goose — порт ядра хуков стандарта (историческая Claude-версия каталога `hooks/` удалена из
платформа). Их исполняет **харнесс, а не модель** — поэтому правила становятся гарантией, а не
«советом в промпте». Плагин лежит в каноне и копируется в `<проект>/.agents/plugins/standards-hooks/`;
goose подхватывает его при старте сессии в этом проекте (локации плагинов: пользователь
`~/.agents/plugins/<имя>/` и проект `<project>/.agents/plugins/<имя>/`).

Общая механика (платформа): `plugin.json` + `hooks/hooks.json` + скрипты; событие → payload JSON
на stdin скрипта; `matcher` — regex по имени инструмента; блокирующие решения — только у событий
`PreToolUse` и `Stop` (exit 2 + stderr либо `{"decision":"block"}` на stdout); `PostToolUse`,
`SessionStart`, `SessionEnd` — наблюдательные.

## Состав

| Скрипт | Событие | matcher | Решение | timeout | Что делает |
|---|---|---|---|---:|---|
| `guard-src.mjs` | PreToolUse | `^(edit\|write)$` | **блок** (exit 2) | 10 с | Правки исходного кода (`src/**`) без активной задачи (`.specify/feature.json` / `.specify/task-spec.active`) |
| `secret-scan.mjs` | PreToolUse | `^(edit\|write)$` | **блок** (exit 2) | 10 с | Запись вероятных секретов (пароль/токен/ключ/креды в URL) в код |
| `read-guard.mjs` | PreToolUse | `^shell$` | **блок** (exit 2) | 15 с | Повторное чтение неизменённого файла; чтение целиком сверх порога 600 строк |
| `task-spec-complete.mjs` | PostToolUse | `^(edit\|write)$` | наблюдение | 10 с | Незаполненный бриф: маркеры `<< … >>`, остатки подстановок, отсутствующие разделы |
| `process-set-budget.mjs` | PostToolUse | `^(edit\|write)$` | наблюдение | 10 с | Процессный набор (AGENTS.md + .goosehints + `ai/`) сверх 50k — просит строку в backlog |
| `posttool-check.mjs` | PostToolUse | `^(edit\|write)$` | наблюдение | 60 с | Проверочная команда после правки (конфиг проекта, см. ниже) |
| `session-start.mjs` | SessionStart | — | наблюдение | 10 с | Маячок живости цепочки `sh -c` + node (см. Windows) |
| `session-end.mjs` | SessionEnd | — | наблюдение | 10 с | Чистит per-session кэш read-guard в tmp |

Инструменты goose: `edit` (`tool_input.path`/`before`/`after`), `write` (`path`/`content`),
`shell` (`command`); каталог сессии — `working_dir`. Скрипты толерантны к полям Claude Code
(`file_path`, `new_string`, `cwd`) — самотест и перенос payloads не ломаются.

## Обоснование блоков (каждого)

Мандат миграции требует fail-open и явного обоснования каждого блокирующего решения.

- **guard-src** — блок только при совпадении ОБЕИХ условий: путь под `src/**` (regex, правится
  под стек) и нет признака активной задачи. Блок не уничтожает работу — модель получает причину
  и путь к разрешению (создать фичу/task-spec). Отказ «мимо регламента» здесь дешевле, чем
  правки кода вне задачи: это ядро spec-driven процесса.
- **secret-scan** — блок только на узкие паттерны (присваивание в кавычках после
  password/token/api_key…, известные префиксы AKIA/ghp_/glpat-/xox*, креды в URL, PEM-ключ).
  Широкие эвристики намеренно не добавлялись: ложное срабатывание на строке подключения в тесте
  стоило бы дороже пропуска. Первичный контроль секретов — env/CI variables; гейт — страховка.
- **read-guard, проверка 1 (дедуп)** — блок только при точном совпадении файла (путь), метаданных
  (mtime+size) и сигнатуры диапазона; git-команды исключены (их результат живёт вне mtime файлов).
  Отказ не добавляет обращений к модели: содержимое уже в контексте.
- **read-guard, проверка 2 (порог)** — блок только «чтения целиком» (без offset/limit у Read,
  без ограничивающих флагов у cat/type/Get-Content/less/sort) файла длиннее 600 строк.
  Ограниченные по природе читатели (head/tail/sed -n/wc/grep/findstr/find/ls/dir/stat/tree,
  Get-Content -TotalCount/-Tail) порогу не подчиняются. Нераспознанная команда всегда
  пропускается: умолчание «пропустить», а не «отказать» — ложный отказ на непонятой команде
  дороже пропущенной проверки.

## Fail-open: почему `on_failure: allow` у всех PreToolUse-хуков

`on_failure: block` закрыл бы сессию при любом сбое хука (битый payload, таймаут, нет node) —
баг хука не должен останавливать работу. Риск «хук тихо не работает» закрывается не блоком при
сбое, а маячком `session-start.mjs`: нет строки `[standards-hooks] активен` в журнале на старте
сессии — цепочка сломана, это видно сразу. Внутри скриптов fail-open тоже: любая ошибка разбора —
exit 0.

## Отличия от версии Claude Code (осознанные)

1. **PostToolUse в goose наблюдательный**: exit 2 не возвращает сообщение модели. Поэтому
   `task-spec-complete`, `process-set-budget`, `posttool-check` пишут замечание в stderr (журнал
   goose) с exit 0. Жёсткая проверка тех же условий — у гейтов (Ф3: гейт `verify` зовёт эти же
   скрипты и возвращает вывод в сессию), ранний сигнал — в журнале для человека.
2. **`posttool-check` конфигурируется файлом проекта** `.agents/posttool-check.json`
   (массив `[{"path": "<regex>", "cmd": "<shell-команда>"}, …]`), а не аргументами команды в
   settings: hooks.json плагина един для всех проектов, а стек-команды — предмет проекта. Нет
   файла — no-op: плагин в каноне не тащит npm-специфику. Правила включения прежние: замерить
   (суммарно дольше ~15 с — не включать), детерминированность, узкий срез, никогда — полный
   набор тестов.
3. **read-guard парсит Windows-читатели**: `type`, `dir`, `findstr`, `where`, `sort`, `more`,
   `Get-Content`/`gc` (+ `-TotalCount/-Head/-First/-Tail/-Last`), PS-алиас `cat` с теми же
   флагами. `powershell -Command "Get-Content …"` внутрь не разбирается — пропускается (fail-open
   по направлению). POSIX-набор (cat/head/tail/sed/…) сохранён — актуален при `GOOSE_SHELL=bash`.
4. **Кэш дедупликации** — `os.tmpdir()/goose-read-guard/<session_id>.json`, подчищается
   `session-end.mjs`. Запись живёт `TTL_MS` (v1.1, 6 ч): session_id переживает нештатное завершение
   и resume (эскалация loader 2026-11-18), SessionEnd при этом не приходит — просроченные записи
   не блокируют повторы (fail-open) и выпадают при следующей записи кэша.
5. **Процессный набор** для `process-set-budget` = AGENTS.md + `.goosehints` + ярус `ai/`
   (в Claude — CLAUDE.md/AGENTS.md + `ai/`); порог 50k / цель 35k и база яруса 10906 байт —
   без изменений.

## Windows (риск R7 миграции)

Хуки исполняются через `sh -c` → нужен Git Bash в PATH и `node` в PATH. `session-start.mjs` —
живой детектор: если строка маячка есть в журнале сессии, цепочка цела на этой станции.
Команды хуков не требуют exec-bit (вызов `node <скрипт>`), пути — через `${PLUGIN_ROOT}`.

## Прямой вызов из гейта verify (CLI-режим `--gate`)

Наблюдательные скрипты (`task-spec-complete`, `process-set-budget`, `posttool-check`) принимают
второй режим вызова — из гейт-рецепта `verify` (компенсация наблюдательности PostToolUse: гейт
возвращает их замечания модели):

```bash
node .agents/plugins/standards-hooks/scripts/task-spec-complete.mjs --gate <cwd> <файл-мандата>
node .agents/plugins/standards-hooks/scripts/process-set-budget.mjs --gate <cwd>
node .agents/plugins/standards-hooks/scripts/posttool-check.mjs --gate <cwd> [файл]
```

В `--gate`-режиме замечания пишутся в **stdout** (его читает рецепт гейта); пустой вывод —
замечаний нет. Файл у `posttool-check` опционален: без него прогоняются все пары конфига
`.agents/posttool-check.json` (гейт проверяет состояние инкремента, а не событие правки); у
`process-set-budget` файл не нужен вовсе. Хук-режим без изменений: payload JSON на stdin,
замечание в stderr (журнал), exit 0.

## Установка и проверка

```bash
# в новый проект (шаг инициализации делает это автоматически):
cp -r .agents/plugins/standards-hooks <new-project>/.agents/plugins/
# самотест read-guard (25 проверок, включая Windows-читатели):
node <new-project>/.agents/plugins/standards-hooks/scripts/test-read-guard.mjs
```

Проверить «на красном» после установки: зелёный сценарий (правка не под `src/` без задачи —
проходит) и красный (правка `src/x.js` без `.specify/` — блок с причиной). Хук, который не
проверили на красном, обычно не работает.

Отключение: имя плагина в `disabledPlugins` настроек goose
(`~/.config/goose/settings.json` или `<project>/.config/goose/settings.json`).

## Настройка под стек

- `guard-src.mjs`: путь к исходникам — `GUARDED_RE` (по умолчанию `src/`; для Go —
  `/(^|\/)(cmd|internal|pkg)\//`).
- `read-guard.mjs`: порог `RANGE_LIMIT` (600 строк; 0 — выключить порог), дедупликация `DEDUP`.
- `posttool-check.mjs`: пары путь→команда — `.agents/posttool-check.json` проекта.
