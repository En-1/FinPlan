# Quickstart: единый readiness на поезд (М2)

## Поезд (как сегодня, поведение для оператора не меняется)

```bash
# CI (run-batch.sh) — без изменений; локальный эквивалент план-контура (publication off):
CAPTURE_PUBLISH=0 BALANCES_CAPTURE=1 SALES_CAPTURE=1 \
FINPLAN_SYNC_JOURNAL=out/tmp-journal.jsonl \
python -m src.capture.scheduled run
```

Поезд: ожидание батча → **один** readiness (пробы, скан, propagation, своевременность) → бандл
`out/readiness-bundle.json` (env `FINPLAN_READINESS_BUNDLE`) → три зерна с `--readiness`.
Отказ готовности: статус `readiness_failed`, код 17 — зерна не стартуют.

## Зерно с готовым вердиктом (вручную, диагностика/повтор)

```bash
python -m src.cli capture --date1 … --date2 … --date3 … --shipping-end1 … --shipping-end2 … \
    --grain summary --readiness out/readiness-bundle.json
python -m src.cli capture-balances --readiness out/readiness-bundle.json
python -m src.cli capture-sales    --readiness out/readiness-bundle.json
```

`--readiness` принимает вердикт как есть: пробы не выполняются, `as_of` фиксирован бандлом.
ВНИМАНИЕ: бандл вчерашнего прогона повторяет старый срез (состав строк, не значения) — это
осознанный инструмент, не «почти свежий» прогон.

## Проверка фичи

- юнит-канон: `.venv\Scripts\pytest.exe -m "not data_dependent"`;
- A/B: прогоны поезда на базовом и новом коде (publication off), сравнение `fingerprint`/`as_of`
  трёх зерён из `meta.json` обоих каталогов захвата — протокол в `research.md` R7.
