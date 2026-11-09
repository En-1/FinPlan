# Tasks: Выгрузка товарных остатков в базу захвата (007)

**Input**: Design documents from `/specs/007-balances-capture/` (spec.md, plan.md, research.md,
data-model.md, contracts/balances-grain-extension.md, quickstart.md)

**Prerequisites**: plan.md ✅, spec.md ✅ (US1–US3), research.md ✅, data-model.md ✅, contracts/ ✅

**Tests**: включены — требуются критериями приёмки ТЗ (INV, счётчики, ФЗ-тест, идемпотентность).

**Organization**: по user stories (US1 захват — P1, US2 сверка — P2, US3 наблюдаемость — P3).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: параллелизуемо (разные файлы, нет зависимостей от незакрытых задач)
- **[Story]**: US-фаза задачи
- Канон тестов: `.venv/Scripts/pytest.exe -m "not data_dependent" -n auto` (эталон входа окна:
  981/0/1 + 49 deselected); данные — `-m "data_dependent"`.

---

## Phase 1: Foundational (Blocking Prerequisites)

**Purpose**: параметры и контракт — блокируют и US1, и US2.

- [x] T001 Зафиксировать параметры нового домена с трассой до источника (прецедент T040):
  `src/config/resolved_params.py` — `&ДЖерум` («JeRoom (ДжеРум), ТОО, г. Астана», TODO-запрос к BI
  по имени через MCP `mssql` + подтверждение владельцем; до подтверждения —
  `src/config/pending_params.py` `NOT_RESOLVED`, раздел получает `not_covered` в сверке; угадывание
  запрещено — принцип I). НБ-имена (`Опт`/`Розница`/`Еком` — nvarchar-значения) и `&ТолькоТекМес=Нет`
  — константами нового источника со ссылкой на `out/ПараметрыОстатки_09.11.26.xlsx` в докстринге.
  Переиспользовать уже резолвленные: `WAREHOUSE_SHOP_IN_SHOP`, `WHOLESALE_ROOT`,
  `NOMENCLATURE_TYPE_ITEM`, `CONTRACT_TYPE_WITH_TOLLER`.
- [x] T002 Внести аддитивное расширение в контракт `docs/contracts/capture-register-v1.md` по
  содержанию `specs/007-balances-capture/contracts/balances-grain-extension.md` (§4.6 grain
  `balances`, source_code {Ост,Пути,Резерв}, NULL-семантика `wh_type_rest`, ретенция отдельно,
  INV-B). Существующие разделы не менять.

---

## Phase 2: US1 — Ежедневный слепок товарных остатков (P1)

**Goal**: захват grain `balances` публикуется, INV зелёные, идемпотентен, payload существующих
grain не меняется.
**Independent Test**: `capture --grain balances` на живой BI → `capture_id`, паспорт с КС шт/масса;
повтор → та же версия; `.venv/Scripts/pytest.exe -m "not data_dependent" -n auto` зелёный.

- [x] T003 [P] [US1] Расширить модель grain: `src/capture/model.py` — `Literal` += `'balances'`;
  поля `series_ref`, `warehouse_ref`, `warehouse_rest_ref` (binary(16)), `wh_type`,
  `wh_type_rest` (nvarchar) с `default = None` (прецедент detail-only, `model.py:129–143`);
  `balances_key` по образцу `summary_key`/`detail_key` (data-model §1); `CAPTURE_SOURCES` +=
  значения Поле1 {Ост, Пути, Резерв}. Payload/ключи существующих grain не трогать.
- [x] T004 [P] [US1] Создать источник `src/extract/sources/goods_balances_src.py`: T-SQL товарных
  секций единого запроса (research §1: ДопРозн, ОбластьСкладов, ОстТранз, ПутиТранз,
  ОстДляПроверки, товарные ветки Таб, ПутиКЗХ, таб10, таб2 — БЕЗ ЗЗ и ветвей Планы/ПланыКлейм/
  Заявки; вырез — уровень таб2), паттерн `balances_src.py:243–466` (SQL-константы + `{cut}` →
  `build_goods_balances_sql`/`build_goods_balances_params` строгим порядком `?` →
  `fetch_goods_balances` через `fetch_all`); AdmDeleted-фильтры всех таблиц в WHERE + счётчик
  (симметрия 133); масса = `Вес серии × шт`, NULL-вес → 0 + `zero_mass_rows`; иерархии — по
  прецедентам `src/extract/hierarchies.py` (ОптоваяТорговля) и `src/extract/shish.py` (ШиШ).
- [x] T005 [US1] Ветка grain в `src/capture/grains.py`: `to_capture_row` (`:200`) — сборка
  balances-строки (period=as_of, source_code=Поле1, contract_type_d=Подряд, NULL-колонки
  channel/analytic/use_flag), `fold` (`:293`) — аккумуляция по `balances_key`; существующие ветки
  не менять.
- [x] T006 [P] [US1] INV-инварианты `src/capture/validate.py`: INV-B1 состав source_code ⊆
  {Ост,Пути,Резерв}; INV-B2 КС шт/масса ↔ строки (симметрично INV-5, `:208–219`); INV-B3 ссылки
  16 байт/сентинелы; INV-B4 zero-mass ↔ счётчик. Ветка `if grain == "balances"` (образец INV-4
  `:101–110`), подключение в `assert_valid:276–280`.
- [x] T007 [P] [US1] Отпечаток и провод: `src/capture/fingerprint.py` — `_FIELDS` += новые поля
  **хвостом** (`:42`; значения существующих grain не меняются); `src/capture/publisher.py` —
  `columns_for('balances')` (`:96`), меры в `meta_payload` (`mass_fine_declared = False`).
- [x] T008 [US1] Сервис-слой: `src/capture/service.py` — `_SOURCE_TABLES` (`:73`) += таблицы
  нового домена (data-freshness-карта research §3), паспорт источника; сборка `CaptureMeta`
  (счётчики zero_mass/AdmDeleted), `as_of` по правилу 12 (не-откатываемые: `.Итоги` снимки);
  `src/capture/scheduled.py` НЕ трогать в этой задаче.
- [x] T009 [US1] CLI: `src/cli.py` — `capture --grain balances` (гейты отсечки/гранулярности по
  образцу `:962–974`, `build_tab` → сборка строк из `goods_balances_src`, `build_capture` +
  `CaptureValidationError` → `rejection_summary`, `publish_local`).
- [x] T010 [US1] Классы каденций: `src/config/source_registry.py` — новые таблицы (снимки
  `.Итоги` ТоварыНаСкладах2/ТоварыВПути — не-откатываемые; РезервированиеТоваровСоСклада — живые
  движения, `.Итоги` резерва мертва/запрещена — правило 2; УстановкаМестаХранения.Товары,
  РеализацияТоваровУслуг.Товары, Продажи — класс по замеру) + `check_readiness`/freshness
  переиспользуются.
- [x] T011 [US1] Шаг поезда: `src/capture/scheduled.py` — запуск слепка остатков ПОСЛЕ успешного
  основного слепка (точка `:604–617`, до сигнал-ветки), env-флаг в стиле `_resolve_publish`,
  запись в журнал `build_record`, свой код возврата; `derive_period` не используется.
- [x] T012 [US1] Тесты US1 (`tests/unit/`): INV-B1..B4 (образец `test_inv9_observability.py` —
  ломается ровно один код, видимость через `rejection_summary`); счётчики AdmDeleted/zero-mass
  (мок `fetch_all` в модуле-владельце guard'а — образец `test_zero_mass_counters.py:51–59`);
  grains-balances (фикстуры `test_grains.py`); `columns_for('balances')` и payload существующих
  grain неизменен (`test_publish_wiring.py`, `tests/contract/test_publish_payload.py`);
  идемпотентность (`test_publish_idempotency.py`); шаг поезда (`test_scheduled_capture.py`, БД не
  нужна). Прогон канона зелёный, рост назван числом.
- [x] T013 [US1] Мутационное зондирование (принцип X, конституция): для нового кода (ветки
  grain/INV/счётчики) — назвать мутации, показать красные/выжившие, симметрия наблюдаемости;
  критерий приёмки — в заморозке implement-окна.

---

## Phase 3: US2 — Сверка с эталоном 1С (P2)

**Goal**: сверка rowdiff товарных блоков ≥ 99,8 %, расхождения отнесены.
**Independent Test**: прогон сверки против операторского эталона 1С (день приёмки, REQ-1) → сводка
с долей и классами.

- [x] T014 [US2] Инструмент сверки товарных блоков (ad hoc `rowdiff_*`, прецедент 104/134):
  сопоставление строк захвата (binary16) с эталоном 1С через справочники BI (ref→имя, паттерн
  `launch_reconcile`), итоги Склад × Поле1 + строчно; классы расхождений 104/134 + класс
  «ожидаемое следствие объединения» (research §4).
- [ ] T015 [US2]  *(день приёмки: эталон снимает оператор; инструмент — scripts/rowdiff_balances.py)* — Прогон сверки и протокол: доля ≥ 99,8 % (планка — spec SC-003); каждое
  расхождение отнесено; строки-пересечения областей — отдельным классом; при расхождении по
  ПутиКЗХ (анти-соединение против объединённого Таб) — открытый вопрос владельцу, не молчать.

---

## Phase 4: US3 — Наблюдаемость и гигиена домена (P3)

**Goal**: счётчики в паспорте, свежесть в перечне, ретенция посчитана, реестр допущений пополнен.
**Independent Test**: паспорт прогона несёт счётчики; data-freshness.md содержит новые таблицы;
ретенция `balances` задана числом от замера.

- [x] T016 [P] [US3] `docs/data-freshness.md`: новые таблицы домена в перечень каденций (классы
  из T010), сверка каденции с существующими (утренний батч), правило 2 (мёртвая `.Итоги` резерва)
  — ссылкой.
- [x] T017 [US3] Ретенция: `src/capture/retention.py` — правило `balances` отдельное, от замера
  фактического тела первого прогона (CSV.gz; прецедент решения §4.2 контракта «сначала мерить,
  потом решать»); пиннинг сохраняется.
- [x] T018 [P] [US3] Реестр допущений: строки нового домена тем же коммитом (исключение ЗЗ и
  параметров `&Статус`/`&ТекМес`; ТипСклад розница = направление — решение №2; `wh_type_rest`
  NULL по построению; гейт опт-классификации расширен иерархией — вопрос снят приёмкой).
- [x] T019 [US3] ФЗ-тест производных разрезов (FR-006, data-model §5): `tests/integration/`
  (метка `data_dependent`, живая BI) — Подразделение/Родитель склада, АналитическаяГруппа/
  КатегорияОпт номенклатуры единственны по ключу; нарушение ФЗ → сигнал владельцу.

---

## Phase 5: Polish & Cross-Cutting

**Purpose**: приёмка окна, зелёный канон, роадмап.

- [x] T020 Полный прогон: канон зелёный (рост назван: вход 981/0/1 + 49 deselected, deselected
  сверен `--collect-only -q`); набор данных — по плану implement-окна; self-checks
  `ai/self-checks.md`; чек-лист ревью.
- [ ] T021 Стенд-прогон расписания (или первый поезд со слепком остатков) — SC-004: шаг после
  основного слепка, без его сдвига; журнал поезда несёт запись нового шага.
- [x] T022 Обновить строку роадмапа `docs/roadmap.md` (этап 4, домен 1 → статус по факту) и
  статус `specs/007-balances-capture/spec.md` (Draft → Implemented по итогам приёмки).

---

## Dependency Graph

```text
T001 (параметры) ─┬─► T004 (источник) ─► T005/T008/T009 ─► T011 (поезд) ─► T012/T013
T002 (контракт) ──┤        T003 (модель) ─► T005/T006/T007 ──┘
                  └─► T014 (сверка) ─► T015  [US2 после US1-захвата]
T008/T010 ─► T016/T017 [US3]; T018 параллельно; T019 после T004
T012..T021 ─► T020 ─► T022
```

- US2 зависит от US1 (есть что сверять); US3 — от T008/T010 (паспорт/классы), T018/T019 почти
  независимы.
- Параллельные группы: {T003, T004, T006, T007} после T001/T002; {T016, T018} свободные.

## Implementation Strategy

MVP = US1 (T001–T013): слепок остатков публикуется и идемпотентен. Затем US2 (сверка — доказательство
верности перевода), затем US3 (наблюдаемость/ретенция/реестр). Приёмка окна — T020–T022. Прод-прогон
не запускаем сами (ai/constraints.md).
