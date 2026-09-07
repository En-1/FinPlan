#!/bin/sh
# Замер входного набора проекта.
#
# Запускать из корня проекта:  sh scripts/measure-cold-start.sh
#
# ОДНА ПРОВЕРКА — процессный набор, с гистерезисом: порог 50k, цель 35k. Внутри полосы печатается
# расстояние до цели, красным становится только на пороге. То же автоматически проверяет хук
# hooks/process-set-budget.mjs — при правке CLAUDE.md и ai/, то есть в момент, когда набор растёт.
#
# Почему одна. Ограничивать имеет смысл то, что НЕ растёт вместе с задачей: процессный набор
# (CLAUDE.md + входной ярус ai/) одинаков для любой работы, поэтому каждый лишний килобайт в нём —
# чистая потеря, от которой ни одна задача не выигрывает. Мандат наоборот СОРАЗМЕРЕН работе: пачка
# из трёх предметов честно втрое больше одного, и потолок на него заставляет либо ужимать прозу
# (наблюдалось: шесть проходов усадки, ~8% пятичасового лимита, содержание то же), либо резать план
# не по делу. Подробно — templates/agent-workflow.template.md.
#
# Прежние потолки (холодный старт, task-spec, «Контекст эпика», голова spec.md) СНЯТЫ: независимые
# числа на связанные величины обязаны конфликтовать, и за одну сессию столкнулись дважды.

set -u

PROCESS_TRIGGER=50000     # предохранитель: достигли — компонуем до PROCESS_TARGET
PROCESS_TARGET=35000      # цель: где хотим жить, а не где едва выживаем
ROADMAP_TRIGGER=65000     # предохранитель: достигли — сокращаем до ROADMAP_TARGET
ROADMAP_TARGET=40000
AI_ENTRY_BASELINE=10906   # входной ярус ai/ в стандарте; отклонение печатаем, не судим

fail=0

size() { [ -f "$1" ] && wc -c < "$1" | tr -d ' ' || echo 0; }

sum_glob() {
  total=0
  for f in "$@"; do
    [ -f "$f" ] || continue
    total=$((total + $(size "$f")))
  done
  echo "$total"
}

echo "Входной набор — $(basename "$(pwd)")"
echo

# --- ЕДИНСТВЕННАЯ ПРОВЕРКА: процессный набор ---
claude=$(size CLAUDE.md)
[ "$claude" -eq 0 ] && claude=$(size AGENTS.md)
ai_entry=$(sum_glob ai/constraints.md ai/allowed-tools.md ai/anti-patterns.md \
                    ai/escalation-rules.md ai/output-format.md)
ai_all=$(sum_glob ai/*.md)
process=$((claude + ai_entry))

echo "ПРОЦЕССНЫЙ НАБОР (платится каждым окном на каждом ходу)"
printf '  %-44s %8d\n' "CLAUDE.md (или AGENTS.md)" "$claude"
if [ "$AI_ENTRY_BASELINE" -gt 0 ] && [ "$ai_entry" -gt 0 ]; then
  drift=$(( (ai_entry - AI_ENTRY_BASELINE) * 100 / AI_ENTRY_BASELINE ))
  printf '  %-44s %8d  (база стандарта %d, %+d%%)\n' \
    "ai/ — входной ярус, 5 файлов" "$ai_entry" "$AI_ENTRY_BASELINE" "$drift"
else
  printf '  %-44s %8d\n' "ai/ — входной ярус, 5 файлов" "$ai_entry"
fi
printf '  %-44s %8d  (не всё на входе)\n' "ai/*.md — всего" "$ai_all"
if [ "$process" -ge "$PROCESS_TRIGGER" ]; then
  printf '  %-44s %8d  СРАБОТАЛ предохранитель (порог %d)\n' "ИТОГО" "$process" "$PROCESS_TRIGGER"
  echo "  Скомпоновать до ~$PROCESS_TARGET: в CLAUDE.md и ai/ оставить только нужное КАЖДОМУ окну."
  echo "  Правила роли — в промпт роли; читаемое по надобности — в предметные документы."
  fail=1
else
  over=$((process - PROCESS_TARGET))
  if [ "$over" -gt 0 ]; then
    printf '  %-44s %8d  в полосе (цель %d, выше на %d; порог %d)\n' "ИТОГО" "$process" "$PROCESS_TARGET" "$over" "$PROCESS_TRIGGER"
  else
    printf '  %-44s %8d  ок (цель %d, порог %d)\n' "ИТОГО" "$process" "$PROCESS_TARGET" "$PROCESS_TRIGGER"
  fi
fi
echo

# --- РОАДМАП: предохранитель с гистерезисом ---
roadmap=$(size docs/roadmap.md)
if [ "$roadmap" -gt 0 ]; then
  echo "РОАДМАП (читает только планирующий чат)"
  if [ "$roadmap" -ge "$ROADMAP_TRIGGER" ]; then
    printf '  %-44s %8d  СРАБОТАЛ предохранитель (порог %d)\n' \
      "docs/roadmap.md" "$roadmap" "$ROADMAP_TRIGGER"
    echo "  Сократить до ~$ROADMAP_TARGET. И проверить дисциплину закрытия: свёртка закрытого шага"
    echo "  входит в закрытие шага, поэтому рост до порога означает, что шаги закрывались без неё."
    fail=1
  else
    printf '  %-44s %8d  ок (порог %d → цель %d)\n' \
      "docs/roadmap.md" "$roadmap" "$ROADMAP_TRIGGER" "$ROADMAP_TARGET"
  fi
  echo
fi

# --- СПРАВОЧНО: мандаты. Потолка НЕТ — мандат соразмерен работе ---
echo "МАНДАТЫ — справочно, потолка нет"
found=0
seen=""
for f in docs/task-spec*.md docs/*task-spec*.md; do
  [ -f "$f" ] || continue
  case " $seen " in *" $f "*) continue ;; esac
  seen="$seen $f"
  found=1
  printf '  %-44s %8d\n' "$(basename "$f")" "$(size "$f")"
done
[ "$found" -eq 0 ] && echo "  (не найдено)"
echo "  Крупный мандат — повод посмотреть на СОСТАВ ПАЧКИ, а не ужимать прозу."
echo "  Усадка прозы запрещена: содержание то же, сигнал уничтожен, проходы оплачены."
echo

# --- СПРАВОЧНО: SDD-артефакты ---
if [ -d specs ]; then
  echo "SDD — справочно. Каталог specs/NNN-*/ целиком во входной набор не входит."
  echo "  Вход продолжающего окна: заморозка + ГОЛОВА spec.md. tasks.md — по надобности."
  if command -v python >/dev/null 2>&1 && [ -f scripts/measure-spec-split.py ]; then
    python scripts/measure-spec-split.py specs | sed 's/^/  /'
  else
    echo "  деление на голову и журнал — scripts/measure-spec-split.py (скопировать из стандарта)"
  fi
  echo
fi

# --- ЗАПИСКА ПЕРЕДАЧИ: свежесть, а не размер ---
hp=""
for c in docs/process/planning-handoff.md docs/planning-handoff.md; do
  [ -f "$c" ] && hp="$c" && break
done
if [ -z "$hp" ]; then
  echo "ЗАПИСКА ПЕРЕДАЧИ: не найдена (ожидается docs/process/planning-handoff.md)"
  fail=1
elif command -v git >/dev/null 2>&1 && [ -d .git ]; then
  last=$(git log -1 --format=%H -- "$hp" 2>/dev/null)
  if [ -n "$last" ]; then
    behind=$(git rev-list --count "$last"..HEAD 2>/dev/null || echo 0)
    if [ "$behind" -gt 10 ]; then
      echo "ЗАПИСКА ПЕРЕДАЧИ: ОТСТАЛА на $behind коммитов ($hp)"
      echo "  Ведётся непрерывно, а не пишется при ротации: заброшенный файл выглядит актуальным."
      fail=1
    else
      echo "ЗАПИСКА ПЕРЕДАЧИ: свежая, отставание $behind коммитов"
    fi
  fi
fi
echo

if [ "$fail" -eq 0 ]; then
  echo "Чисто."
else
  echo "Есть что поправить — см. выше. Правила: templates/agent-workflow.template.md."
fi
exit "$fail"
