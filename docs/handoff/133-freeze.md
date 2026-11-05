# Заморозка окна `133` (F) — гигиена сверочных выгрузок

Мандат: [task-spec-comparison-hygiene.md](../task-spec-comparison-hygiene.md). Гейт: **review один**
(числа расчёта и payload захвата окно не меняет; предмет — симметрия сверочного контура с расчётом).

```text
БАЗА: 219d00f (мандат + правка про обязательность заморозки; между базой и инкрементом —
      docs-only коммиты мета-чата d3a3ab6/379c409/bcdb2b1/300849d/b8adcb3, код не задет)
ФАЗА: реализация завершена
SHA: 8398210
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto -> 981 passed / 0 failed /
      1 skipped (0:21:03); collect-only -q -> 982/1031, 49 deselected.
      Вход 966/0/1 + 49 -> рост +15, все названы ниже.
  SKIP: тот же единственный станционный WSL bash-лаунчер (test_ci_config); новых нет.
СОСТАВ РОСТА +15: НОВЫЕ test_cli_stage1_reconcile +3 (test_requests_source_sees_corrected_
      population · test_plans_source_filters_soft_deleted_rows · test_null_source_sum_zeroing_
      is_visible) · test_zero_mass_counters +2 (B6 zero_mass_rows в логе блока · B9a счётчик
      в BlockCensus) (=5) · ДОПОЛНЕНЫ test_admdeleted_gate +4 def (test_the_plans/_requests/
      _turnovers/_corrections_filters_are_proven_red — снятие фильтра краснеет) с ростом
      параметризованных итемов +5 · test_corrections +1 (test_extract_filters_series_and_
      binds_empty_guid) · test_launch_reconcile +1 (test_channel_none_is_visible_not_
      silently_dropped) · зеркала адаптированы: test_reconcile_matched (план-зеркало получило
      тот же AdmDeleted-фильтр), test_dimension_joins (сдвиг адресов cli/corrections/plans,
      новая строка CTE `кор`).
СОСТАВ КОММИТА: src/cli.py · src/extract/{plans,requests,turnovers,corrections}.py ·
      src/reconcile/launch_reconcile.py · src/extract/sources/{balances_src,plan_balances_src}.py ·
      tests/unit/{test_admdeleted_gate,test_corrections,test_launch_reconcile,test_dimension_joins,
      test_cli_stage1_reconcile,test_zero_mass_counters}.py · tests/integration/test_reconcile_
      matched.py · docs/calc-assumptions.md · .specify/task-spec.active
СДЕЛАНО (по мандату): №4 — AdmDeleted IS NULL в plans/requests/turnovers выгрузках этапа 1 ·
      Г1 — выгрузка корректировок: серия = пустой GUID (EMPTY_SERIES) + AdmDeleted qual/main,
      отбор дословно из расчёта B7 · Г2 — сверка заявок: CTE `кор` в SQL источника сверки,
      коррекция ЗАМЕНЯЕТ количество (логика продублирована в SQL, не переиспользована из
      apply_corrections — сверка остаётся независимой проверкой расчёта) · Г4 — канал
      None/«None» сворачивается в видимую строку «(без канала)» со статусом not_covered,
      «отсутствующая сторона = 0» обоснована в reconcile_totals + счётчик absent_side_rows
      в логе сверки · А2 — счётчики zero_mass_rows: B6 (лог блока), B9a (BlockCensus переписи,
      печать B9a/B9b), сверка этапа 1 (_log_null_sum_zeroed); значение замены NULL->0 не
      менялось нигде (замер 116: 0 строк на моменте). Реестр: П7/П9/П10/П13 выгрузок и П6
      сверки -> подтверждено, golden П9 -> решение; счётчик 341 = 202 подтверждено / 132
      допущение / 7 решениями.
НЕ СДЕЛАНО: —
ОТЛОЖЕНО: —
ОТКРЫТО: —
ДАЛЬШЕ: гейт review (один, рецепт speckit-review, вердикт docs/gates/133-review.md); после
      PASS — свёртка строки F в roadmap, снятие маркера, push (без запроса — правило владельца).
      Пост-контроль вторника 10.11 не связан с этим окном (числа расчёта не менялись).
ГРАБЛИ: исполнение шло двумя сессиями после тихой смерти фонового делегата (урок 133, канон
      §3в от 05.11: фоновые исполнительные делегаты отменены, sync в ходе планировщика);
      второй делегат упёрся в лимит ходов до прогона — хвост (канон, реестр-сверка, заморозка,
      коммит) закрыт планировщиком сам. max_turns исполнителей поднят до 120 (300849d).
```

SHA инкремента: `8398210` (диапазон инкремента — `219d00f..8398210`).
