#!/usr/bin/env bash
# Сторож регулярной выгрузки: пробы живости и своевременности окна 106 + свежесть РЕГИСТРА (окно 120,
# вариант А: истина — GET /batches сервиса, кэш раннера с журналом — производное).
# Код 31 — красный. Запускается отдельным расписанием ПОСЛЕ дедлайна выгрузки.
set -euo pipefail
cd "$(dirname "$0")/../.."
for v in MSSQL_HOST MSSQL_USER MSSQL_PASSWORD; do
  if [ -z "${!v:-}" ]; then echo "$v не задан." >&2; exit 1; fi
done
# Чтение регистра — через сервис fin-plan: нужны сервисные настройки (токен или логин/пароль).
if [ -z "${FINPLAN_SERVICE_URL:-}" ]; then echo "FINPLAN_SERVICE_URL не задан." >&2; exit 1; fi
if [ -z "${FINPLAN_SERVICE_TOKEN:-}" ]; then
  for v in FINPLAN_SERVICE_USER FINPLAN_SERVICE_PASSWORD; do
    if [ -z "${!v:-}" ]; then echo "$v не задан." >&2; exit 1; fi
  done
fi
exec python -m src.capture.scheduled watchdog
