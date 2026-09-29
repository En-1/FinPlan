#!/usr/bin/env bash
# Сторож регулярной выгрузки (окно 109): журнал + пробы живости и своевременности окна 106.
# Код 31 — красный. Запускается отдельным расписанием ПОСЛЕ дедлайна выгрузки.
set -euo pipefail
cd "$(dirname "$0")/../.."
for v in MSSQL_HOST MSSQL_USER MSSQL_PASSWORD; do
  if [ -z "${!v:-}" ]; then echo "$v не задан." >&2; exit 1; fi
done
exec python -m src.capture.scheduled watchdog
