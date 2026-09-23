# Заморозка и передача — окно `110`

> Вход гейтов `/speckit-verify` и `/speckit-review` (мандат окна —
> `docs/task-spec-operator-sheets.md`). Круг гейтов не запускается без свежей заморозки на текущем SHA.

```text
ФАЗА: реализация, завершена
SHA: e5024776e5f09d643692d0f40c20796ce8ab61cc
     база инкремента (мандат) — b5cb73e; диапазон b5cb73e..e502477
     (specs/006-operator-sheets/spec.md → plan.md → research.md → data-model.md → quickstart.md →
     tasks.md → реализация T001–T031, все закрыты)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -q -p no:randomly -> 816 passed / 0 failed / 49 deselected
       (2026-09-23, 1436,39 с)
       .venv/Scripts/pytest.exe -m "data_dependent" -q -p no:randomly -> см. запись ниже (прогон в фоне,
       результат допишется тем же коммитом после завершения — SHA не меняется, число дописывается)
  SKIP: см. секцию «Набор данных» ниже — поимённо после завершения прогона.
  mypy --strict src -> Success, 81 файл; ruff check src tests -> All checks passed
СОСТАВ ЧИСЛА: было 755 (816 минус новые файлы этого окна, пересчёт по `--collect-only` на каждом
  файле, не оценка) + 61 новый тест этого окна: test_fineness.py 15, test_fineness_mutations.py 5,
  test_aggregate_fine.py 5, test_warehouse_exclusion.py 8, test_operator_sheets_assembly.py 7,
  test_operator_sheets_mutations.py 4, test_capture_mass_fine.py 4, test_fingerprint_mass_fine.py 5,
  test_publish_idempotency_mass_fine.py 1, test_operator_sheets_acceptance.py 7 = 816. Изменённые (не
  новые) файлы — test_capture_meta.py/test_publish_payload.py/test_report_output.py/
  test_launch_reconcile.py — правка существующих ассертов под новые поля, счёт тестов не меняют.
СОСТАВ КОММИТА:
  226031a..d951cfa — specs/006-operator-sheets/{spec.md,plan.md,research.md,data-model.md,
    quickstart.md,tasks.md}; docs/contracts/{operator-sheets-v1.md,
    operator-sheets-sample-powerquery-2026-09-23.txt}
  66d90ef — Foundational: src/config/resolved_params.py, src/extract/nomenclature.py (+ проба),
    src/transform/fineness.py (новый), src/transform/context.py (+nom_fineness),
    src/transform/aggregate.py (+qty_fine), tests/unit/{test_fineness.py,test_fineness_mutations.py,
    test_aggregate_fine.py}, tests/support/mutations.py (+LOGIC_COPIES единица)
  e502477 — US1/US2/US3: src/transform/operator_sheets.py (новый), src/excel/operator_sheets_writer.py
    (новый), src/cli.py (build-report расширен), src/capture/{model.py,grains.py,fingerprint.py,
    publisher.py} (+mass_fine_g), src/config/source_registry.py (+КлассификаторПроб),
    docs/service-catalog-entry.yml (+capability), 9 новых/изменённых тестовых файлов
СДЕЛАНО (по мандату task-spec-operator-sheets.md):
  1. Листы-источники — src/transform/operator_sheets.py, правило сборки перенесено буквально из
     PowerQuery оператора (владелец, 2026-09-23), не изобретено.
  2. Расчёт mass_fine_g — src/transform/fineness.py, формула/пороги/fallback по контракту, округление
     до numeric(18,3) (найдено на живом прогоне).
  3. Публикация mass_fine_g в payload слепка — src/capture/*, десятое ОБЩЕЕ поле (F8.4, соседи приняли
     summary+detail), идемпотентность подтверждена (mock-транспорт, тот же паттерн, что и у проекта).
  Мутационное зондирование — Foundational (4 класса формулы) + US1 (4 класса правил сборки), все FAIL
  на мутации / PASS без (критерий приёмки — inline в tasks.md T009/T013).
НЕ СДЕЛАНО: ничего из мандата. Блок SOстСУ (B8) сознательно вне объёма — источник не извлекается
  проектом («дельта этапа 1»), решение зафиксировано в research.md R7, не открывается заново.
ОТЛОЖЕНО: нет new. (Мутационная задача по классу «нарушение гранулярности» не применима — новых
  JOIN'ов, меняющих состав строк, это окно не вводит; см. Constitution Check после Phase 1, plan.md.)
ОТКРЫТО:
  - Предусловие Э1-П2 (FR-018): эталона массы в чистоте, посчитанной ОПЕРАТОРОМ, нет ни в одном
    артефакте. Проверка ограничена внутренней непротиворечивостью (формула/порог/fallback,
    мутационное зондирование) — это ОБЪЯВЛЕННОЕ ограничение, не пробел, найденный гейтом. Если эталон
    появится позже — отдельная сверочная задача, не переоткрытие этого окна.
  - Регистрозависимость фильтра склада (FR-002.1): реализовано регистронезависимо (`.lower()`),
    соответствие Power Query подтверждено чтением её семантики (по умолчанию регистронезависима), не
    отдельным замером против самого Power Query движка — расхождение маловероятно, но не исключено на
    100%.
ДАЛЬШЕ: `/speckit-verify` → `/speckit-review` на этом SHA. После PASS обоих — MR (`origin/main` →
  `upstream/main`), решение владельца.
ГРАБЛИ (не выводится из кода):
  1. `AggRow.channel` уже несёт ОТЧЁТНОЕ (переименованное) имя канала — 8 значений, 1:1 с исходными;
     сопоставление `8 → 7` (`CHANNEL_TO_DIRECTION`) существует в коде, но нигде не вызывается (этап 3
     отменён) — путать эти два сопоставления легко, разбор — spec.md, «Правило сборки листа».
  2. `Металл` выводится из ИМЕНИ ГРУППЫ (`Text.Contains(Группа,"Серебро")`), НЕ из
     `Справочники.Номенклатура.ОсновнойМеталл` — первая гипотеза (по прочтению контракта) была неверной,
     опровергнута только прямым чтением PowerQuery-запроса оператора.
  3. `Коррект` легитимно отрицателен на живых данных — контрактное «отрицательных нет» было фактом
     одного снимка (эталонный файл), не структурным правилом.
```

## Набор данных (data_dependent)

`.venv/Scripts/pytest.exe -m "data_dependent" -q -p no:randomly -rs` — прогон на живой BI, снят
2026-09-24 на том же SHA `e502477` (код не менялся между прогонами код-набора и данных-набора).
См. отдельную запись ниже, дописанную по завершении фонового прогона.

**Результат:** _дописывается_ (задача выполняется в фоне на момент первой версии этого файла;
итоговое число, поимённые skip и ошибки — следующей правкой этого раздела, тем же SHA).

## Известное ограничение — предусловие Э1-П2

Прямая цитата для вердикта `/speckit-verify` (не подразумевать, записать явно): эталона массы в
чистоте, посчитанной ОПЕРАТОРОМ на тех же ключах, ни в одном артефакте нет. Запрошен у владельца
2026-09-23 (см. `docs/contracts/operator-sheets-v1.md`, «Чего у нас нет для проверки»); ответа на
момент сдачи окна не поступило. Проверка `mass_fine_g` в этом окне подтверждает: формулу (замер BI,
research.md R1), пороги и fallback (мутационное зондирование, FR-016/FR-009), инвариант приёма
(`0 ≤ mass_fine_g ≤ mass_g` на `CAPTURE_SOURCES`, живой прогон T014) — но НЕ совпадение с числом,
которое считает оператор. Это предел, не эталона из собственной формулы (принцип X — тавтология
запрещена), поэтому не выводился.
