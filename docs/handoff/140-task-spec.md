# Окно 140 — task-spec: mass_fine_g на проводе balances — пустая ячейка (мера не объявлена)

Маршрут: task-spec → правка меняет формат провода и меты, но **не расчётные числа** (меры для balances
никогда не было) → гейт **review**.

## Предмет

**Их подтверждение — ТЗ `docs/tz-finplan-balances-capture.md` §8 п.2** (коммит f39ed4e): для grain balances
колонка `mass_fine_g` — опциональная мера; приём 2xx при: колонка в заголовке есть, ячейки пустые (NULL),
**ключа `sum_mass_fine_g` в checksums нет** (`capture_batch.checksum_mass_fine_g` — NULL, не ноль). §6.2: НЕ-NULL
в `mass_fine_g` у balances отвергается CHECK'ом приёмника.

Сегодня это не выполняется в двух местах (карта explorer 13.11):

- `src/capture/balances_grain.py:41` — `mass_fine_g=Decimal(0)` («мера не объявлена», мандат 121); `normalize()`
  (`src/capture/fingerprint.py:100–110`) превращает `Decimal(0)` → «0.000» на проводе (`publisher.rows_csv:171`);
  механика пустой ячейки уже есть — `None → «»` (прецеденты на проводе: `period=None`, `warehouse_rest_ref` веток
  «Пути»);
- `fingerprint.checksums()` не выставляет `mass_fine_declared` → default `True` (`model.py:243`) → ключ
  `sum_mass_fine_g` уходит в meta_payload (`publisher.py:209,251`) со значением «0.000».

## Требования

- `REQ-1` Провод: у grain balances колонка `mass_fine_g` остаётся в заголовке (`BALANCES_FIELDS` не меняется),
  ячейки пустые — `rows_csv`/`rows_csv_gz` и локальный архив (`store.write_rows_csv_gz`).
- `REQ-2` Мета приёмника: в `meta_payload` для balances-версий ключа `sum_mass_fine_g` нет; прецедент механики —
  выпадение ключа при `declared=False` в `store.py:110–113` и null в отчёте прогона `service.py:495–497`.
- `REQ-3` `mass_fine_declared=False` при сборе balances-версии (`checksums()` / `_capture_balances`); семантика
  INV-5 и declared=True у summary/detail не меняется (`test_inv5_rejects_declared_zero_when_rows_carry_fine`
  остаётся зелёным).
- `REQ-4` Отпечаток согласован с проводом: `row_to_line` для balances даёт пустое значение (не «0.000»); смена SHA
  всех balances-версий — одноразовый слом дедупликации со старыми партиями, осознанный (живых публикаций balances
  ещё не было — publish 11.11 отвергнут 422) → отметить в заморозке.
- `REQ-5` Модель `CaptureRow.mass_fine_g` остаётся не-Optional `Decimal`; читатели архива/отчётов не трогать
  (чтение пустой ячейки уже даёт `Decimal(0)`: `store.py:225–227`, `db_reader.py:276`).
- `REQ-6` Round-trip: balances-строка с пустой ячейкой в CSV → `Decimal(0)` в памяти, тест.

## Мутационное зондирование (принцип X)

M1 «declared вернулся True для balances» — красит тест REQ-2. M2 «normalize вернул Decimal-путь для
balances-ячейки» — красит тест REQ-1.

## Границы

Существующие зерна (summary/detail) не трогать; B6/B9/census не задеты (они про `mass_g` / NULL BI-веса); модель,
ретенция и ключи fin-plan — вне окна.

## Числа

- Канон входа: **1040 passed / 0 failed / 1 skipped + 52 deselected** (collect-only 1041/1093, сверено 13.11).
- После: 0 failed, рост passed; CI-эталон (~1040+) сменится первым CI-прогоном — сверить.
- Живых прогонов и изменений данных нет.

## Гейты

review (code-reviewer, диф файлом `tmp/140-diff.patch`). Вердикт `docs/gates/140-review.md`; FAIL → одна волна
правок → один перезапуск; предел три прогона. PASS: свёртка строки роадмапа, снятие маркера, push без запроса
(мандат владельца 13.11).
