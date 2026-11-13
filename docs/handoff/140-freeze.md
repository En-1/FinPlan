# Заморозка и передача — окно `140` (task-spec: mass_fine_g на проводе balances — пустая ячейка)

> Маршрут task-spec, гейт review. Мандат — `docs/handoff/140-task-spec.md` (коммит 493ccb7).
> Вход гейта — этот файл, SHA ниже.

```text
БАЗА: 493ccb7
ФАЗА: реализация завершена; гейт review — по этой заморозке
SHA: 8b4a26c (инкремент — 493ccb7..8b4a26c, диф гейту: tmp/140-diff.patch)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto -> 1047 passed / 1 skipped / 0 failed
       + 52 deselected (2694,54 с; полный набор кода)
  SKIP: test_run_batch_script_fails_before_the_run_on_empty_credentials — bash недоступен на станции
        (норма, docs/process/testing-baseline.md)
СОСТАВ ЧИСЛА: 1040 базы + 7 новых (tests/unit/test_balances_mass_fine_wire.py) = 1047;
              collect-only входа 1041/1093 (52 deselected), сверено 13.11 до правки
СОСТАВ КОММИТА: src/capture/fingerprint.py, src/capture/publisher.py, src/capture/store.py,
                src/capture/service.py, tests/unit/test_balances_mass_fine_wire.py
СДЕЛАНО:
  REQ-1 провод: fingerprint.wire_value(row, name, grain) — для balances mass_fine_g -> None -> ""
       в rows_csv/rows_csv_gz и локальном архиве (store._row_to_record стал grain-aware);
       колонка в заголовке BALANCES_FIELDS/_FIELDS остаётся.
  REQ-2 мета: publisher.meta_payload — итоговые checksums без ключа mass_fine_g у balances;
       по-источникам (checksums_by_source) ключ только при c.mass_fine_declared — семантика
       окна 121, прецедент store.py meta.json (ключ выпадает при declared=False).
  REQ-3 declared: fingerprint.checksums(rows, grain=None) — fine_declared = grain != "balances";
       service._capture_balances передаёт "balances"; ЗЗ-путь (без grain) — declared=True,
       INV-5 семантика существующих зёрен не тронута (пины зелёные).
  REQ-4 отпечаток: fingerprint.row_to_line(..., grain) через wire_value — balances даёт пустое
       значение, не "0.000". СЛЕДСТВИЕ: SHA всех balances-версий меняется — одноразовый слом
       дедупликации со старыми партиями; живых публикаций balances не было (publish 11.11
       отвергнут 422 до входа в регистр) — осознанно, отмечено в task-spec.
  REQ-5 модель: CaptureRow.mass_fine_g остаётся не-Optional Decimal (default 0) — читатели
       архива/отчётов (store, db_reader, report_from_capture, operator_sheets) не тронуты.
  REQ-6 round-trip: архив пишет пустую ячейку (10-я колонка _FIELDS), чтение даёт Decimal(0)
       в памяти — тест (механика чтения не менялась, окно 110).
  Мутационное зондирование (tmp/mutations140.py, откат обратной заменой — правки не были
  закоммичены, git checkout не применялся): M1 declared=True для balances -> 1 красный
  (test_checksums_declared_flag_is_grain_scoped); M2 wire без balances-ветки -> 3 красных
  (провод/отпечаток/архив); откат -> 7 зелёных.
ОСОБЕННОСТИ ОКНА:
  - делегаты implementer умирали на квоте действий станции (два пуска; первый не оставил
    изменений, второй успел только fingerprint.py — свёрстан и принят после досмотра);
    реализация продолжена контуром планировщика по правилу «хвост забирай себе» (урок 139).
  - канон-прогон упёрся в таймаут shell 30 мин — повторён с лимитом 60 мин (итог 44:54).
ГЕЙТ: review (code-reviewer, диф файлом tmp/140-diff.patch) -> docs/gates/140-review.md.
      FAIL -> одна волна правок -> один перезапуск; предел три прогона.
      PASS -> свёртка строки роадмапа, снятие маркера, push без запроса (мандат 13.11).
```
