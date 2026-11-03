# Заморозка окна `125` — unixODBC + msodbcsql18 в CI для pyodbc

Мандат: `docs/task-spec-ci-odbc.md` (мини-задача Э1-А слой 3, маршрут task-spec). Гейт: `125-review`.

```text
БАЗА: 5bede7bf2c85210878163a704875ea50888c7bcf (HEAD на старте; ожидаемый предок 5bede7b — совпал;
      сам мандат-коммит лежит на 3c1a95e)
ФАЗА: реализация, завершена
SHA: ae7f5f74078b67c8b92b108fcb9200e71565d01d (диапазон инкремента 5bede7b..ae7f5f7;
      заморозка — следующим коммитом)
ТЕСТЫ: набор станции не гонялся и не менялся (мандат: правка только CI-обвязки). Точечно:
       pytest tests/unit/test_ci_config.py -v → 21 passed, 1 skipped (skip — bash-WSL-лаунчер,
       известная станционная ловушка окон 115→118, существовал до правки; был 17 passed + 1 skipped);
       bash -n scripts/ci/install-odbc.sh → exit 0 (bash Git for Windows — системный bash станции
       нерабочий); контроль: bash -n run-batch.sh → 0;
       ruff check tests/unit/test_ci_config.py → All checks passed (0).
СОСТАВ КОММИТА: scripts/ci/install-odbc.sh (новый) · .gitlab-ci.yml · scripts/ci/README.md ·
       tests/unit/test_ci_config.py
СДЕЛАНО:
  1. install-odbc.sh: set -euo pipefail; apt-get update → curl ca-certificates gnupg unixodbc
     (--no-install-recommends) → ключ microsoft.asc (gpg dearmor в /usr/share/keyrings/
     microsoft-prod.gpg + копия в /etc/apt/keyrings/microsoft.gpg) → официальный лист
     packages.microsoft.com/config/debian/<N>/prod.list → apt-get update → ACCEPT_EULA=Y
     apt-get install -y --no-install-recommends msodbcsql18. N выводится из VERSION_CODENAME
     /etc/os-release честным маппингом (bullseye/bookworm/trixie → 11/12/13; незнакомое кодовое
     имя — exit 1, стоп и эскалация, не угадываем). Идемпотентен: повторный запуск безопасен.
  2. .gitlab-ci.yml: job-level before_script (pip install + bash install-odbc.sh) добавлен в
     test/run_batch/watchdog; job-level заменяет default ЦЕЛИКОМ, поэтому pip install повторён
     в каждом. Порядок pip→apt — комментарий-обоснование на месте (кэш раннера → ранний отказ;
     apt и pip независимы, мандат). check/observe/greenfield и семантика rules/cache/guard —
     не тронуты (диф только добавления).
  3. tests/unit/test_ci_config.py: статический регресс (окно 125) — эффективный before_script
     трёх pyodbc-job'ов содержит install-odbc.sh (проверка по распарсенному YAML, не по тексту);
     носитель-скрипт существует. Отрицательных проверок про check/observe сознательно нет:
     оброс ли job pyodbc — факт живого кода, не конфигурации (иначе хрупко).
  4. scripts/ci/README.md: две строки про install-odbc.sh (формат README — комментарии-строки).
НЕ СДЕЛАНО (вне рамок окна):
  - Прогон установки на реальном образе, доступность packages.microsoft.com с раннера и фактическая
    версия debian unsuffixed-тега python:3.13-slim — post-push контроль job'а test (мандат,
    «Открытые вопросы»; при недоступности репозитория Microsoft — стоп и эскалация
    владельцу/архитектору, не самовольная замена на FreeTDS/зеркало).
ГРАБЛИ:
  - Зонд со станции (03.11): официальный prod.list ссылается signed-by=/usr/share/keyrings/
    microsoft-prod.gpg (НЕ /etc/apt/keyrings) — ключ кладётся в оба стандартных места, подпись
    найдётся при любом signed-by; config/debian/13 (trixie) в репозитории Microsoft существует,
    маппинг trixie→13 заложен: unsuffixed python:3.13-slim может перебазироваться на trixie без
    смены тега job'ов.
  - Системные пакеты gitlab-кэшем не кэшируются (мандат) — установка идёт в каждом прогоне.
ДАЛЬШЕ: гейт 125-review на SHA ae7f5f7 (предмет — инкремент 5bede7b..ae7f5f7); push по слову
        владельца; post-push — test в CI зелёный (integration по живой БД впервые; падение
        на кредах/сети — слой 4, фиксируется отдельно, не открывает это окно).
```
