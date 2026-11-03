# Заморозка окна `123` — CI: работоспособный образ (bash + python)

Мандат: `docs/task-spec-ci-image-fix.md` (мини-задача Э1-А, маршрут task-spec). Гейт: `123-review`.

```text
БАЗА: ac88f0a45c00d4553fc2f19a4e768429c2d67a49 (HEAD на старте, ожидаемый предок совпал)
ФАЗА: реализация, завершена
SHA: 2b306fe68818904a9404904826f3895a7ef99a75 (диапазон инкремента ac88f0a..2b306fe; заморозка — следующим коммитом)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto ->
       911 passed / 0 failed / 1 skipped, 49 deselected (1681.57s; deselected сверен --collect-only: 912/961)
  SKIP: tests/unit/test_ci_config.py::test_run_batch_script_fails_before_the_run_on_empty_credentials —
        станционный WSL-лаунчер bash без дистрибутива (окно 115→118, backlog). Тот же skip, что на входе.
        Появление нового skip в этом файле — смотреть работоспособность bash станции.
СОСТАВ ЧИСЛА: 906 базы + 5 новых = 911
  новые: test_script_jobs_have_bash_python_image[check|test|run_batch|watchdog|observe]
         (параметризация по 5 job'ам со скриптами)
СОСТАВ КОММИТА: .gitlab-ci.yml · tests/unit/test_ci_config.py · docs/deployment-schedule-runbook.md
СДЕЛАНО:
  1. .gitlab-ci.yml: default.image = python:3.13-slim (минор = станции, Python 3.13.3; перебивает
     дефолт раннера docker:27-alpine); default.before_script = pip install -r requirements-dev.txt
     (тянет src/requirements.txt) для всех job'ов, исполняющих scripts/ci/*.sh; кэш pip
     (PIP_CACHE_DIR=$CI_PROJECT_DIR/.cache/pip, key:files по requirements-dev.txt + src/requirements.txt)
     на уровне default — job'ы со своим cache: его НЕ наследуют, кэш журнала finplan-sync-journal
     у run_batch/watchdog не тронут.
  2. test_ci_config.py: статический регресс-тест — эффективный (job/default) image у каждого из
     5 script-job'ов задан, базовый образ python, тег -slim, без alpine/docker; проверка по
     распарсенному YAML (не хрупка к форматированию), digest и registry-префикс допускаются.
  3. runbook: раздел 6 «Повторная проверка включения» — ручной ▶ расписания finplan-capture днём,
     критерий «job живёт дольше секунды», послойная фиксация дальнейших сбоев.
  4. ruff check tests/unit/test_ci_config.py — All checks passed; точечный прогон файла: 17 passed, 1 skipped.
НЕ СДЕЛАНО (вне рамок окна):
  - Повторная проверка включения вместе с владельцем (▶ расписание, «job живёт дольше секунды») —
    критерий мандата на живом раннере, делает владелец по ранбуку §6.
  - Локальная проверка «тот же образ в docker run» — на станции docker-клиент 29.4.3 есть, демон не
    поднят (localhost:2375 connection refused). Доказательство образа — официальный python:*-slim
    (debian, bash по построению) + статический тест; живой прогон даст повторная проверка.
  - Драйвер MS ODBC в образе: python:3.13-slim его не содержит (pyodbc импортируется, connect упадёт
    «Driver not found») — ожидаемый СЛЕДУЮЩИЙ слой после образа/кредов, по мандату фиксируется отдельно.
ОТЛОЖЕНО: нет.
ОТКРЫТО: нет.
ДАЛЬШЕ: гейт 123-review на SHA 2b306fe (предмет — инкремент ac88f0a..2b306fe); затем вместе с
владельцем — повторная проверка включения по docs/deployment-schedule-runbook.md §6.
ГРАБЛИ:
  1. Рабочая копия .gitlab-ci.yml — CRLF (индекс LF, autocrlf): edit-инструмент якоря не матчит,
     править python-скриптом с newline="\r\n".
  2. job-level cache: полностью перебивает default (не мержится) — pip-кэш не достаётся
     run_batch/watchdog сознательно (журнал важнее); вариант «multiple caches» требует GitLab ≥15.
  3. Сводная строка pytest с -n auto не печатает deselected: счёт сверять `--collect-only -q`
     (912/961 collected, 49 deselected).
```
