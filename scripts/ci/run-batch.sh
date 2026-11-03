#!/usr/bin/env bash
# Регулярная выгрузка слепков (окно 109): ждёт батч BI, зовёт `finplan capture`, пишет журнал, сигналит.
# Логика — src/capture/scheduled.py; здесь только fail-fast до прогона и пробросы.
# Коды: 0 · 17 батч не пришёл до дедлайна · 30 принято, но момент вышел за окно (job жёлтый) · прочее —
# код `finplan capture`.
set -euo pipefail
cd "$(dirname "$0")/../.."

# Fail-fast: без кредов и периодов падаем ДО ожидания, а не через два часа.
# Даты периода с окна 120 выводятся кодом из серверного момента (scheduled.derive_period) —
# CAPTURE_DATE1..3 / CAPTURE_SHIPPING_END1/2 больше не существуют.
missing=""
for v in MSSQL_HOST MSSQL_USER MSSQL_PASSWORD \
         FINPLAN_REGISTER_HOST FINPLAN_REGISTER_USER FINPLAN_REGISTER_PASSWORD; do
  if [ -z "${!v:-}" ]; then missing="$missing $v"; fi
done
# Публикация в сервис fin-plan (CAPTURE_PUBLISH=1); без неё слепок остаётся локально в out/captures.
if [ "${CAPTURE_PUBLISH:-0}" = "1" ]; then
  if [ -z "${FINPLAN_SERVICE_URL:-}" ]; then missing="$missing FINPLAN_SERVICE_URL"; fi
  if [ -z "${FINPLAN_SERVICE_TOKEN:-}" ]; then
    for v in FINPLAN_SERVICE_USER FINPLAN_SERVICE_PASSWORD; do
      if [ -z "${!v:-}" ]; then missing="$missing $v"; fi
    done
  fi
fi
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

# Не exec: выход с явным rc. Раннер (gitlab-runner 18.11, docker/bash) исполняет строку job'а внутри
# `: | eval '<команды>'` под `set -o errexit` — падение дочернего процесса в этой обёртке bash
# схлопывает любой код в 1 (окно 130: 30→1 в job 106252, 18→1 в 105994). Печать rc в stderr —
# телеметрия звена (остаётся навсегда); `|| rc=$?` гасит errexit самого скрипта, чтобы печать
# успела случиться; финальный `exit $rc` передаёт код вызывающей строке CI (`|| exit $?` в
# .gitlab-ci.yml превращает его в builtin-exit обёртки eval — единственный вид, который она
# пробрасывает дословно).
rc=0
python -m src.capture.scheduled run || rc=$?
echo "run-batch: exit=$rc" >&2
exit $rc
