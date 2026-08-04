# Data Model (Phase 1) — Единый момент данных (`as_of`)

Только модели, добавляемые/меняемые фичей 003. Существующие (`TabRow`, `PlanLine`, `RequestLine`,
`ReconciliationSection`) не меняются по составу полей.

## `SourceKindClass` (enum-строка)

`"fact" | "dimension"` — класс таблицы-источника.

- `fact` — документы и таблицы регистров; участвуют в `MIN` при расчёте `as_of`.
- `dimension` — справочники-измерения; свежесть фиксируется, но в `MIN` **не** входит
  (research §1: иначе `as_of` = дата последней правки редкого справочника).

## `SourceTable` (`src/config/source_registry.py`, frozen dataclass)

| Поле | Тип | Смысл |
|---|---|---|
| `name` | `str` | имя таблицы без префикса БД, напр. `РегистрыНакопления.ОстаткиЗаявок` |
| `kind` | `SourceKindClass` | `fact` / `dimension` |
| `blocks` | `tuple[str, ...]` | блоки-потребители (`B1`…`B9b`, `ctx`, `recon`) — для отчёта |
| `in_as_of` | `bool` | участвует в `MIN` (по умолчанию `kind == "fact"`) |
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
| `vintage` | `datetime \| None` | `MAX(AdmInserted)`; `None` — таблица пуста |
| `measured_at` | `datetime` | `SYSDATETIME()` сервера БД на момент замера |
| `lag_seconds` | `int \| None` | `measured_at − vintage`; `None` при `vintage is None` |

Инварианты: `vintage <= measured_at` (иначе — ошибка данных, поднимается); `lag_seconds >= 0`.

## `AsOfPolicy` (enum-строка)

`"strict" | "latest"`.

- `strict` (по умолчанию): `as_of = MIN(vintage)` по таблицам с `in_as_of = True`; отсечка применяется.
- `latest`: `as_of = None`, отсечка не применяется; **обязательная** пометка «несогласованный срез —
  только для диагностики» во всех артефактах.

## `AsOfDecision` (`src/models/freshness.py`, frozen dataclass)

| Поле | Тип | Смысл |
|---|---|---|
| `policy` | `AsOfPolicy` | применённая политика |
| `as_of` | `datetime \| None` | момент прогона (`None` только в `latest`) |
| `source` | `Literal["min_fact", "cli", "none"]` | откуда взят `as_of` |
| `limiting_tables` | `tuple[str, ...]` | таблицы, чья свежесть определила `as_of` (и опустила его) |
| `freshness` | `tuple[SourceFreshness, ...]` | свежесть **всех** таблиц реестра |
| `warnings` | `tuple[str, ...]` | предупреждения (порог WARN; деградация до утреннего батча — FR-031; `latest`) |
| `measured_at` | `datetime` | серверное «сейчас» замера |

Правила (FR-001…FR-005, FR-018, FR-019):

1. `strict` + любая `fact`-таблица с `vintage is None` → `FreshnessError` с именем таблицы.
2. `as_of` из CLI имеет приоритет над `MIN` (`source = "cli"`) — для воспроизводимого повторного
   прогона; при этом `as_of` из CLI **не может** быть новее `MIN(fact)` (иначе часть данных ещё не
   загружена) → `FreshnessError`.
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
| `scope` | `Literal["block", "row"]` | уровень: агрегат блока (блокирующий) или строка (диагностика) |
| `block` | `str` | блок (`B6`, `B9a`, …) |
| `period` | `date \| None` | период агрегата |
| `key` | `str \| None` | ключ строки (`Заявка × Номенклатура × КлючиАналитики`) — только для `row` |
| `left` / `right` | `Decimal` | стороны тождества |
| `delta` | `Decimal` | `left − right` |

`scope = "block"` с `delta != 0` → `InvariantError` (прогон падает, FR-023).
`scope = "row"` → только в отчёт о сверке (FR-024a).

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
| `FreshnessError` | неопределимая свежесть фактовой таблицы; `as_of` из CLI новее `MIN(fact)` | 2 |
| `StaleDataError` | `as_of` старше порога отказа или старше границы периода | 3 |
| `InvariantError` | нарушено тождество баланса на уровне блока | 4 |
| `FreshnessChangedError` | свежесть на финише ≠ свежести на старте | 5 |

Все — подклассы `FinplanRunError`; ни одно не приводит к публикации частичного результата
(принцип V, FR-020).
