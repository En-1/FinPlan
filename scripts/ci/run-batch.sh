#!/usr/bin/env bash
# Регулярная выгрузка слепков (окно 109): ждёт батч BI, зовёт `finplan capture`, пишет журнал, сигналит.
# Логика — src/capture/scheduled.py; здесь только fail-fast до прогона и пробросы.
# Коды: 0 · 17 батч не пришёл до дедлайна · 30 принято, но момент вышел за окно (job жёлтый) · прочее —
# код `finplan capture`.
set -euo pipefail
cd "$(dirname "$0")/../.."

# Fail-fast: без кредов и периодов падаем ДО ожидания, а не через два часа.
missing=""
for v in MSSQL_HOST MSSQL_USER MSSQL_PASSWORD CAPTURE_DATE1 CAPTURE_DATE2 CAPTURE_DATE3 \
         CAPTURE_SHIPPING_END1 CAPTURE_SHIPPING_END2; do
  if [ -z "${!v:-}" ]; then missing="$missing $v"; fi
done
if [ -n "$missing" ]; then
  echo "Не заданы переменные:$missing. Settings -> CI/CD -> Variables (MSSQL_* Protected/Masked)." >&2
  exit 1
fi

# Дедлайн ожидания прихода батча и параметры пробы стабильности (readiness.py) — назначаются здесь,
# переопределяются переменными CI. Расписание стартует в 07:30, раньше самого раннего наблюдения (08:09).
export ARRIVAL_DEADLINE_MINUTES="${ARRIVAL_DEADLINE_MINUTES:-120}"
export CAPTURE_PROBE_ATTEMPTS="${CAPTURE_PROBE_ATTEMPTS:-30}"
export CAPTURE_PROBE_DEADLINE_MINUTES="${CAPTURE_PROBE_DEADLINE_MINUTES:-45}"
export FINPLAN_SYNC_JOURNAL="${FINPLAN_SYNC_JOURNAL:-out/sync-journal.jsonl}"

exec python -m src.capture.scheduled run
