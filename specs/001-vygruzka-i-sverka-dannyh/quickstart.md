# Quickstart: выгрузка и сверка данных (этап 1)

## Предпосылки

- Python 3.12, ODBC Driver 18 for SQL Server установлен локально.
- Доступ к `bigsoft5_bi_storage` (см. `.mcp.json` для параметров хоста/логина — файл не редактировать;
  для локального запуска CLI использовать отдельные переменные окружения, см. ниже).
- `.env` (не коммитится, см. `.env.example`) со значениями:

```
MSSQL_HOST=...
MSSQL_USER=...
MSSQL_PASSWORD=...
MSSQL_DATABASE=bigsoft5_bi_storage
```

## Установка

```bash
python -m venv .venv
source .venv/bin/activate   # либо .venv\Scripts\activate на Windows
pip install -r src/requirements.txt   # pyodbc, click, tenacity, python-dotenv, pytest
```

## Запуск выгрузки + сверки за плановый период

```bash
python -m src.cli extract-and-reconcile \
  --date1 2026-05-01 --date2 2026-06-01 --date3 2026-07-01 \
  --shipping-end1 2026-04-20 --shipping-end2 2026-09-01 \
  --params-version specs/001-vygruzka-i-sverka-dannyh/params.md
```

Параметры дат — относительно месяца прогона (см. `spec.md`/`docs/task-spec-stage-1.md`); в проде
считаются от даты запуска (`@ТД`).

## Повторный прогон на другом периоде (SC-003 — без правки кода)

```bash
python -m src.cli extract-and-reconcile --date1 2026-06-01 --date2 2026-07-01 --date3 2026-08-01 ...
```

## Проверки перед сдачей (Definition of Done)

```bash
scripts/ci/check.sh   # lint + typecheck:strict
scripts/ci/test.sh    # unit + integration (tests/)
```

## Где смотреть результат

- Выгруженные данные — формат хранения фиксируется в `tasks.md`/реализации (см.
  `contracts/extraction-output.md` за обязательными полями).
- Отчёт о сверке — `contracts/reconciliation-report.md`; `overall_status` != `passed` — сигнал
  внимательно прочитать `comment` по каждой непройденной строке перед приёмкой.
