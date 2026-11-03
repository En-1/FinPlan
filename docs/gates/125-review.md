# Вердикт гейта — окно `125` «CI: unixODBC + msodbcsql18 для pyodbc»

> Мандат: `docs/task-spec-ci-odbc.md` · заморозка: `docs/handoff/125-freeze.md` (коммит
> `92dc274`) · круги дописываются сверху, прошлые сохраняются дословно.

## Круг 1 — АКТУАЛЬНЫЙ ВЕРДИКТ

verdict: **PASS**
commit: `ae7f5f74078b67c8b92b108fcb9200e71565d01d`
base: `5bede7bf2c85210878163a704875ea50888c7bcf`
предыдущий круг: — (круг первый)
gate: `/speckit-review` → субагент review, **один** прогон, без перезапусков
run: 2026-11-03, область — инкремент `5bede7bf2c85210878163a704875ea50888c7bcf..ae7f5f74078b67c8b92b108fcb9200e71565d01d`
вне предмета: строк нет — в диапазоне ровно один коммит (`ae7f5f7`); родитель подтверждён
`git log`; заморозка `92dc274` — прямой потомок `ae7f5f7`, дерево на прогоне чистое
(HEAD = `92dc274`, `git status --short` пуст)
suite: канонический набор НЕ гонялся — оговорено мандатом («правка — только CI-обвязка,
контроль чисел post-push») и заморозкой. Реально прогоняно этим кругом:
`bash -n scripts/ci/install-odbc.sh` → exit 0 (bash Git for Windows; WSL-стаб на станции
нерабочий — как в заморозке); контрольный `bash -n scripts/ci/run-batch.sh` → exit 0;
`.venv/Scripts/pytest.exe tests/unit/test_ci_config.py -v` → **21 passed / 0 failed /
0 errors / 1 skipped** (skip назван: `test_run_batch_script_fails_before_the_run_on_empty_credentials`
— bash-WSL-ограничение станции, окна 115–118, до инкремента; 18 прежних + 4 новых);
`& .venv/Scripts/ruff.exe check tests/unit/test_ci_config.py` → All checks passed (0);
`git diff 5bede7b..ae7f5f7 -- .gitlab-ci.yml` → 17 добавлений, **0 удалённых строк**
(Compare-Object против `git show 5bede7b:.gitlab-ci.yml` — удалений нет).

### Ограничения утверждения

- Реальная установка (apt-прогон на debian-образе, доступность `packages.microsoft.com`,
  наступление EULA) этим кругом НЕ подтверждалась — реального CI-прогона нет. Закрывается
  пост-push контролем job `test` (критерий мандата «Дальше», заморозка).
- Подлинность ключа Microsoft не пинится к отпечатку: ключ dearmor'ится как скачанный,
  без сверки fingerprint; проверка checksum'ов/отпечатков мандатом вынесена из объёма
  («Не в объёме»), риск зафиксирован в заморозке. TLS до официального endpoint — единственная
  защита на этом круге.
- `bash -n` проверяет синтаксис, не исполнение; на станции это Git-bash, в CI скрипт
  исполняется linux-bash в контейнере `python:3.13-slim` — окружения различаются.
- Семантика GitLab «job-level before_script заменяет default ЦЕЛИКОМ» принята по
  документации GitLab и отражена повтором pip-шага во всех трёх job'ах; живой пайплайн
  этим кругом не наблюдался.

## must_fix

пусто

## deferred

- `tests/unit/test_ci_config.py:234-240` — регресс окна 125 проверяет наличие
  `install-odbc.sh` в эффективном before_script, но НЕ пинит pip-шаг. Ловушка, которую
  обходит инкремент (job-level before_script затирает default целиком), останется
  непокрытой: правка, потерявшая `python -m pip install -r requirements-dev.txt` при
  сохранённом install-odbc.sh, оставит регресс зелёным до push. Падение в CI громкое
  (ImportError на import pyodbc), не тихое, инкремент сам корректен — поэтому не must_fix.
  Конкретный фикс: в `test_pyodbc_jobs_install_odbc_driver` добавить второе утверждение —
  первый шаг эффективного before_script равен
  `python -m pip install -r requirements-dev.txt` (для всех трёх job'ов). Предмет в
  `docs/backlog.md` планирующему/владельцу; при `PASS` этим кругом не правится.

## Правки после `PASS`

пусто (круг первый; правок после `PASS` не было)

## Критерии приёмки из task-spec

| Критерий | Итог | Чем подтверждён |
|---|---|---|
| `install-odbc.sh` написан, вызывается из before_script job'ов с pyodbc; синтаксис строг | PASS | Diff: job-level `before_script` добавлен ровно в `test` (`.gitlab-ci.yml:93-95`), `run_batch` (`156-158`), `watchdog` (`187-189`); `check`/`observe`/`greenfield` не тронуты; `bash -n scripts/ci/install-odbc.sh` → 0 |
| Идемпотентность, честный маппинг codename→номер, EULA, no-install-recommends, set-strict | PASS | `install-odbc.sh:7` `set -euo pipefail`; `:15-17` bullseye/bookworm/trixie→11/12/13, `:18-22` незнакомое имя → exit 1 с сообщением (не угадываем); `:34` `gpg --dearmor --yes` + перезапись листа/копии ключа — повторный запуск безопасен; `:44` `ACCEPT_EULA=Y`; `:27` и `:44` оба apt-get install с `--no-install-recommends`; `:13` версия из `VERSION_CODENAME` образа, не хардкод «12» |
| Семантика CI не тронута (rules N6/N7, guard, cache, resource_group, image) | PASS | Diff инкремента по `.gitlab-ci.yml`: 0 удалённых строк; добавления только комментарии + before_script трёх job'ов; pip-шаг продублирован во всех трёх (строки 94/157/188) — default не потерян; `.gitattributes` `*.sh text eol=lf` — скрипт уедет в CI с LF |
| Статический регресс не хрупкий | PASS | `tests/unit/test_ci_config.py:229-231` — эффективный before_script по распарсенному YAML (`yaml.safe_load`), с семантикой замены default (job-ключ сильнее default, пустой список не фолбэчится — как в GitLab); `:226` три именованных job'а; `:243` носитель-скрипт существует; прогон 21 passed / 1 skipped (skip назван выше), ruff — 0 замечаний |
| Секретов нет | PASS | В диффе только публичные URL `packages.microsoft.com` и переменные `DEBIAN_FRONTEND`/`ACCEPT_EULA` — не секреты; паролей/токенов нет |
| Заморозка согласована с диффом и мандатом | PASS | SHA/base совпадают (`git log`); числа заморозки воспроизведены этим кругом дословно (21 passed + 1 skipped; bash -n → 0; ruff → 0); состав файлов заморозки = составу диффа (4 файла, 93 добавления, 0 удалений); README — 2 строки, без расхождений |
| После push: job `test` в CI зелёный (integration на реальном драйвере) | вне круга | пост-push контроль по слову владельца («Дальше» заморозки); гейтом не закрывается |

## Архив

пусто (круг первый).
