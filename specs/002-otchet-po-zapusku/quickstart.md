# Quickstart: отчёт по планированию запуска (этап 2)

## Предпосылки

- Как этап 1: Python 3.12, ODBC Driver 18, `.env` с `MSSQL_*` (см. `specs/001-*/quickstart.md`).
- Каталог вывода отчёта — переменная окружения `REPORT_OUTPUT_DIR` (по умолчанию — см. `src/config`;
  в CI сохраняется как artifact, `docs/deployment-profile.md`).
- Стек этапа 1 переиспользуется + добавляется `openpyxl` (`src/requirements.txt`).

## Установка

```bash
python -m venv .venv
source .venv/bin/activate      # .venv\Scripts\activate на Windows
pip install -r src/requirements.txt   # pyodbc, click, tenacity, python-dotenv, openpyxl, pytest
```

## Построение отчёта по запуску за плановый период

```bash
python -m src.cli build-report \
  --date0 2024-01-01 \
  --date1 2026-05-01 --date2 2026-06-01 --date3 2026-07-01 \
  --shipping-end1 2026-01-01 --shipping-end2 2026-12-31 \
  --output-dir "$REPORT_OUTPUT_DIR"
```

Команда: собирает `#таб` из 9 источников (B1–B9) → классифицирует канал/`Ручник` → вычисляет `Биром` →
агрегирует (`#таб3`) → пишет Excel (`Биром=1`, раздел 6) → выполняет сверку с эталонными агрегатами
`Выборка` и печатает `overall_status`.

## Повторный прогон на другом периоде (SC-005 — без правки кода)

```bash
python -m src.cli build-report --date1 2026-06-01 --date2 2026-07-01 --date3 2026-08-01 ...
```

## Проверки перед сдачей (Definition of Done)

```bash
scripts/ci/check.sh   # lint + typecheck:strict
scripts/ci/test.sh    # unit (формулы/канал/Биром/агрегация/допуск) + integration (source-запросы)
```

## Приёмка «== документ 1С» (частичный golden-master, принцип V)

1. Автоматически: `build-report` печатает отчёт о сверке (посрезово, `contracts/reconciliation-report.md`).
   `overall_status != passed` → читать `comment` по каждой непройденной строке (ожидаемо `not_covered`
   для `src_ЗаяНеСогл` и участков пустого `#ФаактДатаПлан`).
2. Оператором: прогнать `Выборка.sql` в SSMS/sqlcmd на том же периоде, сохранить итоговую таблицу как
   эталон, сверить построчно с Excel-отчётом ФинПлана. Расхождение сверх допуска (`research.md` §3) —
   блокирует MR (`formula-verifier`, opus).

## Где смотреть результат

- Excel-отчёт — `REPORT_OUTPUT_DIR` (колонки — `contracts/report-output.md`).
- Отчёт о сверке — структура в `contracts/reconciliation-report.md`.
