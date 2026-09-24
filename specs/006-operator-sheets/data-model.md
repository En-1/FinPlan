# Data Model — окно 110, Э1-Б: листы-источники и масса в чистоте

**Phase 1** маршрута `/speckit-plan`. Решения обоснованы в [research.md](research.md); конкретные
классы/имена файлов — ориентир для `/speckit-tasks`, не жёсткая спецификация кода.

## 1. Расширение `AggRow` (`src/transform/aggregate.py`)

Существующий класс (не переписывается — **добавляется поле**):

| Поле | Тип | Новое? | Источник |
|---|---|---|---|
| … (все существующие поля) | — | нет | без изменений |
| `qty_fine` | `Decimal` | **да** | сумма `qty_fine` по всем входным `TabRow` этого ключа (R8) |

**Инвариант:** `qty_fine ≤ qty` для любой строки `AggRow` (соответствует инварианту приёма соседей,
`0 ≤ mass_fine_g ≤ mass_g`) — MUST проверяться на этапе агрегации, а не только на приёме сервиса
(«передать пригодно», принцип III); нарушение — сигнал дефекта расчёта, а не сервиса.

**Ключ группировки** — БЕЗ ИЗМЕНЕНИЙ (см. `aggregate.py:86-90`, `research.md` R8): `channel,
analytic_group_ref, source, auto_placement, auto_reservation, warehouse_sender_ref, birom, vid_dogovor_d,
pole3, actuality_month, ruchnik, period, plan_ref, cw_field3_ref, request_ref`.

## 2. Новая сущность — Проба номенклатуры (`src/extract/nomenclature.py`, расширение)

Батчевый LEFT JOIN по образцу `NOMENCLATURE_EXT_QUERY` (уже LEFT JOIN'ит `НоменклатурныеГруппы`/
`ГруппыКПодгруппамРаруса`), ключ — набор `nomenclature_ref`, встречающихся в прогоне (те же GUID, что
уже собираются для батча групп — переиспользовать набор, не строить второй).

```sql
SELECT n.Ссылка AS nomenclature_ref, kp.Содержание AS soderzhanie
FROM Справочники.Номенклатура AS n
LEFT JOIN Справочники.КлассификаторПроб AS kp ON kp.Ссылка = n.ОсновнаяПроба
WHERE n.Ссылка IN (...)
```

- **Атрибутивный `LEFT JOIN`** — принцип IX: не отсекается по `as_of`, факт (`TabRow`) не может
  исчезнуть из-за пустого лукапа пробы.
- `Справочники.Номенклатура` в этом запросе **не фильтруется по `AdmDeleted`** — колонки `AdmDeleted` у
  него нет ни в описании таблицы (`describe_table`, 2026-09-23), ни в списке источников с этим правилом
  (`src/extract/sources/__init__.py`); фильтровать нечем. Проверить это же для `КлассификаторПроб` при
  реализации (`describe_table` подтвердил отсутствие `AdmDeleted`, есть `ПометкаУдаления` — фильтр
  `ПометкаУдаления = 0x00` MUST применяться на стороне `КлассификаторПроб`).
- `soderzhanie` — `Decimal | None` (`numeric(6,2)`, может быть `NULL`, если `ОсновнаяПроба` не задана или
  запись классификатора отфильтрована `ПометкаУдаления`).

## 3. Новая функция — доля чистоты (`src/transform/fineness.py`, чистая, без BI-вызовов)

```
def fine_fraction(soderzhanie: Decimal | None, metal: Literal["Золото", "Серебро"]) -> FineResult:
    ...

class FineResult:
    fraction: Decimal   # доля [0, 1]
    is_fallback: bool   # True, если применён fallback (наблюдаемость, FR-010)
```

**Правило (research.md R1, R2; spec.md FR-007–FR-009):**

```
if soderzhanie is not None and FINENESS_LOWER_BOUND < soderzhanie <= FINENESS_UPPER_BOUND:
    fraction = soderzhanie / 100
    is_fallback = False
else:
    fraction = FALLBACK_GOLD if metal == "Золото" else FALLBACK_SILVER
    is_fallback = True
```

Константы — `src/config/resolved_params.py` (по образцу `CONTRACT_TYPE_WITH_TOLLER`,
`PLAN_BALANCES_FROM_DOCS`, одна именованная копия, не литерал по месту):

| Имя | Значение | Смысл |
|---|---|---|
| `FINENESS_LOWER_BOUND` | `Decimal("0")` (было `50` до окна 113 — `research.md` R11, `docs/handoff/113-freeze.md`) | нижняя граница (строго `>`), «пробы нет» (`0`/`NULL`) |
| `FINENESS_UPPER_BOUND` | `Decimal("100")` | верхняя граница (нестрого `≤`), проба `1000 ‰` |
| `FALLBACK_GOLD_FRACTION` | `Decimal("0.585")` | 58,5 % — fallback для `Золото` |
| `FALLBACK_SILVER_FRACTION` | `Decimal("0.925")` | 92,5 % — fallback для `Серебро` |

## 4. Новая функция — металл строки (`src/transform/fineness.py` или `src/transform/operator_sheets.py`)

```
def metal_from_group_name(group_name: str) -> Literal["Золото", "Серебро"]:
    return "Серебро" if "Серебро" in group_name else "Золото"
```

Тотальная функция (research.md R3) — без `NULL`/третьего значения. **Вход — уже резолвленное имя
группы** (текст), не `analytic_group_ref` (GUID); резолв имени — существующий механизм (тот же, что
использует текущий отчёт для колонки `Группа`).

## 5. Новая сущность — Строка листа-источника (`src/transform/operator_sheets.py`)

| Поле (колонка листа) | Тип | Источник |
|---|---|---|
| `Поле2` (канал) | `str`, 8 значений | `AggRow.channel` (уже отчётное имя, §4.5 — без изменений) |
| `Группа` | `str` | резолв `AggRow.analytic_group_ref` (существующий механизм) |
| `Поле1` (блок) | `str`, 9 значений | правило сборки (spec.md, FR-002/FR-002.1–FR-002.4) |
| `Период` | `date` | `AggRow.period` (или `actuality_month` — уточнить на `/speckit-tasks` по правилу `period` контракта регистра, §4.1) |
| `Масса` | `Decimal` | `AggRow.qty` (сумма по правилу группы А1–А6) |
| `Монтировка` | `None`/`0` | всегда пусто (FR-006) |
| `Металл` | `str`, 2 значения | `metal_from_group_name(Группа)` (п. 4) |
| `Масса в чистоте` | `Decimal` | `AggRow.qty_fine` (сумма по тому же правилу, что и `Масса`) |

**Ключ единственности:** `(Поле2, Группа, Поле1, Период, Металл)` — MUST быть уникальным (FR-003).
Поскольку `Металл` — функция от `Группа`, а `Группа` уже входит в ключ, добавление `Металл` в ключ не
меняет мощность в сравнении с `(Поле2, Группа, Поле1, Период)` — это переформулировка того же
требования, а не дополнительное ограничение.

**Правило сборки (группы А1–А6)** — перенесено из PowerQuery оператора буквально, см. spec.md, раздел
«Правило сборки листа», FR-002/FR-002.1–FR-002.4. **Не переоткрывается на `/speckit-tasks`** — это
факт, а не решение проектирования.

## 6. Наблюдаемость (FR-010)

```
class FinenessObservability:
    fallback_rows: int
    fallback_mass_g: Decimal          # сумма mass_g по строкам fallback
    measured_rows: int
    measured_mass_g: Decimal
```

Формируется параллельно построению листа/капчура, выводится рядом с результатом (лог/summary прогона —
форма определяется `/speckit-tasks`, обязательное содержание — эти четыре числа).

## 7. Расширение `CaptureRow` (`src/capture/model.py`, `src/capture/grains.py`)

| Поле | Тип | Новое? |
|---|---|---|
| … (все существующие поля, включая `mass_g`) | — | нет |
| `mass_fine_g` | `Decimal` | **да**, суммируется в `to_capture_row()`/`fold()` параллельно `mass_g`, из того же `AggRow.qty_fine` |

**Инвариант приёма (сторона соседей, F8.4):** `0 ≤ mass_fine_g ≤ mass_g` — MUST выполняться уже на
нашей стороне (см. п.1, инвариант `AggRow`), передача заведомо валидной величины — часть «передать
пригодно» (принцип III).

## 8. Расширение отпечатка (`src/capture/fingerprint.py`)

- `_FIELDS` — `mass_fine_g` добавляется в порядок полей CSV-сериализации (`rows_csv`,
  `src/capture/publisher.py:152-165`).
- `checksums()` — новая контрольная сумма `sum_mass_fine_g`, входит в `meta_payload` наравне с
  `sum_qty_pcs`/`sum_mass_g` (`src/capture/publisher.py:178-239`).

## 9. Резолв имени склада (`СкладОтправитель`, FR-002.1)

Новый (или расширяющий `contractor_warehouse_attrs.py`) батчевый LEFT JOIN к `Справочники.Склады` по
`warehouse_sender_ref` (простой GUID, не составной `КонтрагентСклад` — разбирать на Склад/Контрагент не
нужно). Правило исключения — `Наименование` содержит подстроку «емонт» или «секц» (регистр —
подтвердить при реализации, Power Query по умолчанию регистронезависим; SQL/Python-эквивалент MUST
воспроизводить это явно, не предполагать совпадение регистра). `NULL`/неразрешённый склад → строка
**не исключается** (см. spec.md, edge case).

## Связи (итоговый поток данных)

```
1С (BI) ──▶ src/extract/* (без изменений Выборка.sql)
              │
              ├─▶ TabRow (nomenclature_ref жив)
              │     │
              │     ├─▶ [новое] проба (п.2) ──▶ fine_fraction() (п.3) ──▶ qty_fine на TabRow
              │     │
              │     └─▶ aggregate() [РАСШИРЕН] ──▶ AggRow (+ qty_fine, п.1)
              │                                       │
              │           ┌───────────────────────────┼───────────────────────────┐
              │           ▼                                                       ▼
              │   operator_sheets.py [НОВЫЙ]                              to_capture_row()/fold()
              │   (правило сборки, п.5)                                   [РАСШИРЕН] (п.7)
              │           │                                                       │
              │           ▼                                                       ▼
              │   excel/operator_sheets_writer.py [НОВЫЙ]                CaptureRow (+ mass_fine_g)
              │           │                                                       │
              │           ▼                                                       ▼
              │   лист-источник (.xlsx)                              fingerprint/publisher [РАСШИРЕНЫ]
              │                                                                   │
              │                                                                   ▼
              │                                                    POST /capture/load (без изменений пути)
              │
              └─▶ (существующий, без изменений) build_report() → write_report_xlsx() — отчёт этапа 2
```

Оба новых выхода (лист-источник и `mass_fine_g` в капчуре) строятся из **одного и того же** `AggRow`
одного прогона — общий `as_of`/отпечаток входов гарантированы по построению, не отдельной сверкой
(принцип IX).
