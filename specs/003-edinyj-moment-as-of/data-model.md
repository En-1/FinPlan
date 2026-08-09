# Data Model (Phase 1) — Единый момент данных (`as_of`)

Только модели, добавляемые/меняемые фичей 003. Существующие (`TabRow`, `PlanLine`, `RequestLine`,
`ReconciliationSection`) не меняются по составу полей.

## `SourceKindClass` (enum-строка)

`"fact" | "dimension"` — класс таблицы-источника.

- `fact` — документы и таблицы регистров; участвуют в расчёте `as_of`.
- `dimension` — справочники-измерения; свежесть фиксируется, но в расчёт `as_of` **не** входит
  (research §1: иначе `as_of` = дата последней правки редкого справочника).

## `SourceTable` (`src/config/source_registry.py`, frozen dataclass)

| Поле | Тип | Смысл |
|---|---|---|
| `name` | `str` | имя таблицы без префикса БД, напр. `РегистрыНакопления.ОстаткиЗаявок` |
| `kind` | `SourceKindClass` | `fact` / `dimension` |
| `blocks` | `tuple[str, ...]` | блоки-потребители (`B1`…`B9b`, `ctx`, `recon`) — для отчёта |
| `in_as_of` | `bool` | участвует в расчёте `as_of` (по умолчанию `kind == "fact"`) |
| `load_mode` | `LoadMode` | класс загрузки: `incremental` \| `snapshot` \| `upsert_aggregate` |
| `rollbackable` / `in_as_of_max` | `bool` | можно ли откатить отсечкой / участвует ли в `MAX(watermark)` |
| `cutoff` | `bool` | применяется ли `AdmInserted <= as_of` (по умолчанию `True`) |
| `note` | `str \| None` | пояснение для отчёта (напр. «снимок утреннего батча») |

**Правила валидации**

- имена уникальны; `dimension` ⇒ `in_as_of = False`;
- реестр **не содержит** `РегистрыНакопления.РезервированиеТоваровСоСклада.Итоги` (FR-006);
- каждая таблица, встречающаяся в `src/**/*.py`, присутствует в реестре (тест
  `test_source_registry.py`), и наоборот — в реестре нет неиспользуемых таблиц.

## `PropagationPair` (`src/config/source_registry.py`, frozen dataclass)

| Поле | Тип | Смысл |
|---|---|---|
| `document` | `str` | таблица документа-регистратора |
| `register` | `str` | таблица движений/итогов регистра |
| `tref` | `bytes \| None` | `Регистратор_TRef` документа (`None` — если регистр без регистратора) |
| `sample_size` | `int` | сколько свежих проведённых документов проверять (по умолчанию 20) |

Пары (FR-021):

| Документ | Регистр | Примечание |
|---|---|---|
| `Документы.Заявка` | `РегистрыНакопления.ОстаткиЗаявок` | `tref = 0x00002F33` |
| `Документы.РезервированиеТоваровСоСклада` | `РегистрыНакопления.РезервированиеТоваровСоСклада` | `tref = 0x00002F35` |
| `Документы.УстановкаМестаХраненияСерийНоменклатуры` | `РегистрыНакопления.РезервированиеТоваровСоСклада` | `tref = 0x00002F36` |
| `Документы.План` | `РегистрыНакопления.РазмещениеВПланы.Обороты` | `tref = None` — базовой таблицы движений нет, проверка по полю `План` |
| `Документы.План` | `РегистрыНакопления.ОстаткиПланов.Итоги` | `tref = None` — то же |

## `SourceFreshness` (`src/models/freshness.py`, frozen dataclass)

| Поле | Тип | Смысл |
|---|---|---|
| `table` | `str` | имя таблицы |
| `kind` | `SourceKindClass` | класс |
| `vintage` | `datetime \| None` | `MAX(AdmInserted)` — когда загружены строки; `None` — таблица пуста |
| `last_touch` | `datetime \| None` | `MAX(COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted))` — когда касались (поправка 2026-08-06) |
| `watermark` | `datetime \| None` | `last_touch or vintage` — ось решений (`as_of`, отсечка, разрывы) |
| `load_mode` | `LoadMode` | `incremental` \| `snapshot` \| `upsert_aggregate` |
| `is_rollbackable` | `bool` | `load_mode == "incremental"` — можно ли откатить таблицу отсечкой |
| `measured_at` | `datetime` | `SYSDATETIME()` сервера БД на момент замера |
| `lag_seconds` | `int \| None` | `measured_at − watermark`; `None` при пустой таблице |
| `gap_seconds(as_of)` | `int \| None` | остаточный разрыв `as_of − watermark`; `None`, если источник не старше `as_of` |

Инварианты: `vintage <= measured_at` и `last_touch <= measured_at` (иначе — ошибка данных, поднимается);
`lag_seconds >= 0`.

## `AsOfPolicy` (enum-строка)

`"strict" | "latest"`.

- `strict` (по умолчанию): `as_of = MAX(watermark)` по НЕ-откатываемым фактовым (`snapshot` +
  `upsert_aggregate`), fallback — `MIN(watermark)` по инкрементальным фактовым, если не-откатываемых нет;
  отсечка применяется только к инкрементальным. ⚠ Редакция 2026-08-04 (`as_of = MIN(vintage)` по всем
  фактовым) **отменена** конституцией 1.2.0.
- `latest`: `as_of = None`, отсечка не применяется; **обязательная** пометка «несогласованный срез —
  только для диагностики» во всех артефактах.

## `AsOfDecision` (`src/models/freshness.py`, frozen dataclass)

| Поле | Тип | Смысл |
|---|---|---|
| `policy` | `AsOfPolicy` | применённая политика |
| `as_of` | `datetime \| None` | момент прогона (`None` только в `latest`) |
| `source` | `Literal["max_non_rollbackable", "min_incremental", "cli", "none"]` | откуда взят `as_of` |
| `limiting_tables` | `tuple[str, ...]` | таблицы, задавшие `as_of` (не-откатываемые с максимальным `watermark`) |
| `residual_gaps` | `tuple[SourceGap, ...]` | отставшие от `as_of` фактовые источники (FR-036) |
| `max_gap_seconds` | `int \| None` | максимальный остаточный разрыв — агрегат для шапки |
| `freshness` | `tuple[SourceFreshness, ...]` | свежесть **всех** таблиц реестра |
| `warnings` | `tuple[str, ...]` | предупреждения (порог WARN; деградация до утреннего батча — FR-031; `latest`) |
| `measured_at` | `datetime` | серверное «сейчас» замера |

Правила (FR-001…FR-005, FR-018, FR-019):

1. `strict` + любая `fact`-таблица с `vintage is None` → `FreshnessError` с именем таблицы.
2. `as_of` из CLI имеет приоритет (`source = "cli"`) — для воспроизводимого повторного прогона; при этом
   он **не может** быть раньше `MAX(watermark)` не-откатываемых (вернулся бы смешанный срез) и не может
   быть новее серверного времени BI → `FreshnessError`.
2a. Остаточный разрыв считается по каждому **фактовому** источнику (`as_of − watermark > 0`) и попадает в
   `residual_gaps` + предупреждение «ОСТАТОЧНАЯ НЕСОГЛАСОВАННОСТЬ». Справочники-измерения в разрывы не
   входят: они не члены вычитаний, а их редкие правки дали бы разрыв в месяцы.
3. `measured_at − as_of > AS_OF_ERROR_HOURS` → `StaleDataError`.
4. `AS_OF_WARN_HOURS < measured_at − as_of <= AS_OF_ERROR_HOURS` → предупреждение в `warnings`.
5. `as_of.date() < period.date3` (граница запрашиваемого периода) → `StaleDataError`.
6. Если `limiting_tables` содержит таблицу класса «агрегат утреннего батча», в `warnings` добавляется
   текст FR-031: «`as_of` = утренний батч, внутридневные изменения не учтены» + перечень таблиц.

## `PropagationResult` (`src/models/freshness.py`, frozen dataclass)

| Поле | Тип | Смысл |
|---|---|---|
| `pair` | `PropagationPair` | проверяемая пара |
| `documents_checked` | `int` | сколько свежих проведённых документов взято |
| `documents_with_movements` | `int` | у скольких найдены движения в регистре |
| `status` | `Literal["ok", "lag", "no_data"]` | `ok` — все доехали; `lag` — есть отставшие; `no_data` — свежих документов нет (проверка неинформативна) |
| `oldest_missing` | `datetime \| None` | дата самого старого не доехавшего документа |

## `InvariantViolation` (`src/reconcile/invariants.py`, frozen dataclass)

| Поле | Тип | Смысл |
|---|---|---|
| `scope` | `Literal["block", "row", "published"]` | агрегат базы блока (блокирующий), строка (диагностика), публикуемое население (блокирующий, FR-037.2) |
| `block` | `str` | блок (`B6`, `B9a`, …) |
| `period` | `date \| None` | период агрегата |
| `key` | `str \| None` | ключ строки (`Заявка × Номенклатура × КлючиАналитики`) — только для `row` |
| `left` / `right` | `Decimal` | стороны тождества |
| `delta` | `Decimal` | `left − right` |

`scope in ("block", "published")` с `delta != 0` → `InvariantError` (прогон падает; FR-023, FR-037.2).
`scope = "row"` → только в отчёт о сверке (FR-024a).

Член `netto` тождества берётся из **продуктивного** SQL блока (`balances_src.build_balances_netto_sql`),
остальные члены — независимыми запросами (`reconcile/balance_terms.py`). Прежняя конструкция, где `netto`
выводился из тех же членов, была тавтологичной (FR-037.1).

## `RunMetadata` — изменения

| Новое поле | Тип | Смысл |
|---|---|---|
| `as_of_decision` | `AsOfDecision` | момент прогона, политика, свежесть всех источников, предупреждения |
| `propagation` | `tuple[PropagationResult, ...]` | результаты проверки доезда |
| `freshness_end` | `tuple[SourceFreshness, ...]` | повторный замер на финише (FR-020) |
| `result_valid` | `bool` | `False`, если свежесть изменилась к финалу |

Существующие поля (`run_id`, `run_timestamp`, `period_params`, `resolved_guid_params_version`,
`coverage_status`) сохраняются.

## Исключения

| Класс | Когда | Код возврата CLI |
|---|---|---|
| `FreshnessError` | неопределимая свежесть фактовой таблицы; некорректный `--as-of`; нет колонок оси отсечки | 11 |
| `StaleDataError` | `as_of` старше порога отказа или старше границы периода | 12 |
| `InvariantError` | нарушено тождество баланса (база блока или публикуемое население) | 13 |
| `FreshnessChangedError` | `watermark` не-откатываемой таблицы изменился / свежесть уехала назад | 14 |
| `CutoffOrderError` | вычитаемое отсечено строже уменьшаемого (правило 13, FR-035) | 15 |
| `SourceClassError` | класс загрузки не определяется или разошёлся с реестром (FR-033) | 16 |

Все — подклассы `FinplanRunError`; ни одно не приводит к публикации частичного результата
(принцип V, FR-020).
