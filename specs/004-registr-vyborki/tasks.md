# Tasks: Регистр выборки — захват входных данных (этап 2.5)

**Feature**: `specs/004-registr-vyborki` · **Plan**: [plan.md](plan.md) · **Spec**: [spec.md](spec.md)
**Контракт**: [../../docs/contracts/capture-register-v1.md](../../docs/contracts/capture-register-v1.md)

Тесты **обязательны** (риск высокий; `docs/process/testing-baseline.md`, конституция V/VIII).
Команды: `bash scripts/ci/check.sh` (ruff + mypy --strict), `bash scripts/ci/test.sh` (pytest).

> **Экспорт в GitLab не выполнен.** `/gitlab-issue` требует `GITLAB_TOKEN`, `PROJECT_ID`, `GITLAB_URL`
> в окружении — **ни одна не задана** (проверено), и в `.env`/`.env.example` их нет; MCP-каналы
> `gitlab` и `service-catalog` в этой среде также не сконфигурированы (см. `research.md` §1). Issues по
> задачам ниже создаются, когда появятся учётные данные; выдумывать их нельзя. Прогресс ведётся здесь.

---

## Phase 1: Setup

- [X] T001 Добавить настройки регистра (`FINPLAN_REGISTER_*`, `FINPLAN_CAPTURE_DIR`) в `src/config/settings.py` и в `.env.example` — read-only подключение к `app_fin_plan_db`, секреты только из окружения
- [X] T002 [P] Завести пакет `src/capture/__init__.py` с кратким модульным докстрингом (назначение, ссылка на контракт)

---

## Phase 2: Foundational — конституционные правки (блокируют все истории)

**Цель**: привести код к конституции 1.4.0 до того, как захват начнёт фиксировать числа. Захват,
снятый на отменённой оси, пришлось бы пересобирать.

- [X] T003 Перевести ось отсечки на `AdmInserted` в `src/db/cutoff.py` (`CUT_COLUMNS`, `cut_expression`), переписать докстроку под конституцию 1.4.0; границу `< as_of + 1 мкс` **не трогать**
- [X] T004 [P] Тест-регресс находки приёмки в `tests/unit/test_as_of_cutoff.py`: строка, созданная до `as_of` и изменённая после, **остаётся** в отсечке (падает на прежней оси `COALESCE`)
- [X] T005 [P] Проверка «атрибутивные join'ы — только `LEFT` и без отсечки» в `tests/unit/test_dimension_joins.py`: по исходникам `src/extract/**` для таблиц `_DIMENSION` реестра
- [X] T006 [P] Гейт `AdmDeleted` по схеме в `src/reconcile/admdeleted_gate.py` + тест `tests/integration/test_admdeleted_gate.py`: колонка определяется через `INFORMATION_SCHEMA`, а не списком в коде (у шапок `Документы.Заявка`/`.План` и справочников её нет)
- [X] T007 [P] Модели захвата в `src/capture/model.py`: `CaptureRow`, `CaptureMeta`, `SourceStamp`, `Checksum`, `ReadinessVerdict` (data-model.md §1–§3)
- [X] T008 Замерить и записать A/B «ось `COALESCE` → `AdmInserted`» на одном `as_of` в `docs/data-freshness.md` (новый раздел замеров этой фичи) — изменение чисел ожидаемо и должно быть зафиксировано, а не обнаружено на гейте

**Checkpoint**: `check.sh` зелёный, ось соответствует конституции, изменение чисел задокументировано.

---

## Phase 3: US3 — переименование каналов и сходящаяся сверка (P1)

**Independent test**: сверка по каналам против `golden_baseline.json` даёт расхождения прежнего
порядка (единицы процентов), а не 100 %.

- [X] T009 [P] [US3] Словарь каналов в `src/capture/channels.py`: прямое (8→8) и обратное отображение + константа списка отчётных значений
- [X] T010 [US3] Перевести `src/transform/channel.py::classify_channel` на возврат **отчётных** имён (внутренние значения остаются только в комментариях-ссылках на `.sel`)
- [X] T011 [US3] Привести к отчётным именам зависящие от канала места: `_POLE3_CHANNELS` в `src/transform/aggregate.py:26` и правила канала в `src/transform/launch.py::compute_birom`
- [X] T012 [US3] Применить обратный словарь к стороне golden в `src/reconcile/launch_reconcile.py` (сверка `by_channel`)
- [X] T013 [P] [US3] Тесты в `tests/unit/test_channels.py`: биекция 8→8 в обе стороны; все значения `classify_channel` ∈ списку восьми; каждое разрешается в `dict_plan_direction` (список направлений — фикстура из замера research §6)
- [X] T014 [P] [US3] Обновить таблицу каналов в `specs/002-otchet-po-zapusku/acceptance-launch-report.md`: прежнее имя → отчётное, со сноской о словаре (REQ-12)

**Checkpoint**: US3 самостоятельна и проверяема без захвата.

---

## Phase 4: US1 — ежедневный захват на едином моменте (P1)

**Independent test**: `capture --grain summary` на живой BI даёт версию с метаданными; при
непройденной проверке завершённости версия не создаётся, предыдущая цела.

### Свёртка и валидация

- [X] T015 [P] [US1] Свёртка гранулярностей в `src/capture/grains.py`: ключи `summary`/`detail` (data-model.md §4), переиспользование `qty_pcs > 0`, `classify_channel`, `compute_birom`, правила `ВидДоговораД` — **без копирования логики**
- [X] T016 [P] [US1] Лукап кодов аналитических групп из BI в `src/capture/analytic_groups.py` + проверка против `dict_analytic_group` (существует и активен); у `Справочники.АналитическиеГруппы` нет `AdmDeleted` — отметить явно
- [X] T017 [P] [US1] Отпечаток и контрольные суммы в `src/capture/fingerprint.py`: канонизация (data-model.md §5), SHA-256, суммы по источникам
- [X] T018 [US1] Инварианты захвата INV-1…INV-7 в `src/capture/validate.py` (data-model.md §8) — нарушение возвращает отказ с перечислением конкретных значений, а не «невалидно»

### Проверки завершённости

- [X] T019 [P] [US1] Проба стабильности в `src/capture/readiness.py`: два замера свежести **и счётчиков** с интервалом, повторы, дедлайн; параметры конфигурируемые (60 с / 10 / 45 мин)
- [X] T020 [US1] Агрегатор вердикта в `src/capture/readiness.py`: проба + доезд (`freshness.propagation_check`, **блокирующий**) + пороги; успешные проверки тоже сохраняются
- [X] T021 [US1] Оркестрация захвата в `src/capture/service.py`: вердикт → `as_of` → чтение → свёртка → валидация → метаданные → сохранение; неудача не публикует и не затирает предыдущее

### Хранилище и CLI

- [X] T022 [P] [US1] Протокол хранилища и `LocalCaptureStore` в `src/capture/store.py`: `CSV.gz` + `meta.json`, канонический порядок строк, операции «последняя» / «последняя заданной `grain`»
- [X] T023 [US1] Команда `capture` в `src/cli.py`: `--grain`, параметры пробы, коды возврата (0 / 17 — завершённость / 18 — валидация; 16 занят SourceClassError)

### Тесты

- [X] T024 [P] [US1] `tests/unit/test_grains.py`: свёртка даёт те же суммы, что агрегация отчёта, на синтетическом `#таб`; `summary` не содержит `use_flag = 0`
- [X] T025 [P] [US1] `tests/unit/test_fingerprint.py`: отпечаток не зависит от порядка строк и от формы `Decimal`; меняется при изменении любой меры
- [X] T026 [P] [US1] `tests/unit/test_readiness.py`: нестабильная проба → `failed`; исчерпание дедлайна → `failed`; успех фиксируется в вердикте
- [X] T027 [P] [US1] `tests/contract/test_capture_meta.py`: `meta.json` содержит все поля контракта §5 (в т.ч. класс каждого источника и остаточные разрывы)
- [X] T028 [US1] `tests/integration/test_capture_live.py`: захват на живой BI — 7 источников, ~700–1000 строк, все коды групп разрешены, `as_of` совпадает с применённым в отсечке

**Checkpoint**: MVP — ежедневный захват работает и защищён от недособранного батча.

---

## Phase 5: US2 — отчёт строится из регистра (P1)

**Independent test**: `capture-verify --capture latest` — расхождение 0 строк и 0 по мерам.

- [X] T029 [P] [US2] Чтение регистра из БД в `src/capture/db_reader.py` (read-only, `app_fin_plan_db`), тот же протокол, что у локального хранилища
- [X] T030 [US2] Построение сводных данных отчёта из захвата в `src/transform/report_from_capture.py`
- [X] T031 [US2] Отдельная команда `report-from-capture --from-capture` (`latest` | `latest:grain` | `capture_id`) в `src/cli.py`; отчёт объявляет `as_of` **версии**, в том числе вчерашний. **Отступление от плана:** сделано отдельной командой, а не опцией `build-report` — из регистра строятся сводные данные и сверка, а не сырьевой лист «Запуск» (нет `Резерв`/`Ручник`/`Поле3`), поэтому смешивать два разных выхода в одной команде значило бы обещать невыполнимое
- [X] T032 [US2] Команда `capture-verify` в `src/cli.py`: сводные из захвата vs из живой BI на том же `as_of`, построчно и по числу строк
- [X] T033 [P] [US2] `tests/unit/test_version_selection.py`: «последняя заданной `grain`» не отдаёт `detail` там, где просили `summary`
- [X] T034 [US2] `tests/integration/test_capture_equals_live.py`: равенство «регистр == живая BI» на одном `as_of` (SC-001)
- [X] T035 [P] [US2] `tests/unit/test_stale_capture_declaration.py`: при вчерашней версии отчёт объявляет вчерашний `as_of`, а не сегодняшнюю дату (FR-022)

---

## Phase 6: US4 — недельная детальная гранулярность (P2)

**Independent test**: `capture --grain detail` содержит строки `use_flag = 0` и заполненные
дополнительные измерения.

- [X] T036 [US4] Детальная свёртка в `src/capture/grains.py`: + `request/plan/cw/nomenclature/plan_type`, включая `use_flag = 0`
- [X] T037 [P] [US4] Конвенция пустой ссылки (`0x00…00`) в `src/capture/model.py` и сериализации `store.py`
- [X] T038 [P] [US4] `tests/unit/test_detail_grain.py`: `use_flag = 0` присутствует; пустая ссылка — 16 нулевых байт, не `None`

---

## Phase 7: US6 — ретенция и пиннинг (P3)

**Independent test**: превышение лимитов удаляет только сводные; закреплённая версия уцелела.

- [X] T039 [P] [US6] Чистая функция ретенции в `src/capture/retention.py`: раздельные лимиты (60 / 6), пиннинг
- [X] T040 [P] [US6] `tests/unit/test_retention.py`: раздельный счёт; закреплённая версия не удаляется; метаданные истёкшей версии сохраняются
- [X] T041 [US6] Команда `capture-prune` в `src/cli.py` (применяет правило к локальному хранилищу; в БД исполняет владелец записи)

---

## Phase 8: US5 — публикация через сервис (P2) — **блокировано внешним предусловием**

Начинать **только** после согласования bulk-эндпоинта с контуром `fin-plan`
([contracts/capture-publish.md](contracts/capture-publish.md)).

- [ ] T042 [US5] Клиент публикации в `src/capture/publisher.py`: `multipart` (`meta` + `rows` `CSV.gz`), токен из окружения, ретраи
- [ ] T043 [US5] Обработка ответов `201` / `200` (идемпотентный повтор — успех) / `409` (тот же момент, другой отпечаток — отказ с диагностикой) / `422`
- [ ] T044 [US5] Опция `--publish` у команды `capture` в `src/cli.py`; журналирование полученного `capture_id`
- [ ] T045 [P] [US5] `tests/contract/test_publish_payload.py`: формат `rows` и `meta` соответствует контракту (заголовок, порядок колонок, нормализация значений)
- [ ] T046 [P] [US5] `tests/unit/test_publish_idempotency.py`: повтор с тем же ключом возвращает тот же `capture_id`, второй версии не появляется

---

## Phase 9: Polish & Cross-Cutting

- [X] T047 [P] Дописать результаты замеров фичи (A/B оси, равенство «регистр == живая BI», объём и время захвата) в `docs/data-freshness.md`
- [X] T048 [P] Отметить в `specs/002-otchet-po-zapusku/acceptance-launch-report.md`, что после этапа 2.5 сверка идёт из захвата, и назвать ограничение по листу «Запуск» (research §8)
- [X] T049 Обновить `docs/service-catalog-entry.yml`: новая производимая возможность «захват входных данных отчёта (регистр выборки)»
- [X] T050 Прогнать `bash scripts/ci/check.sh` и `bash scripts/ci/test.sh` — зелёные (SC-011)
- [X] T051 Обновить строку этапа 2.5 в `docs/roadmap.md` → `done` (только свою строку)

---

## Dependencies

```
Setup (T001–T002)
   └─▶ Foundational (T003–T008)  ← блокирует всё: захват на отменённой оси пришлось бы пересобирать
          ├─▶ US3 каналы (T009–T014)
          │      └─▶ US1 захват (T015–T028)   ← нужны отчётные имена каналов
          │             ├─▶ US2 отчёт из регистра (T029–T035)
          │             ├─▶ US4 detail (T036–T038)
          │             ├─▶ US6 ретенция (T039–T041)
          │             └─▶ US5 публикация (T042–T046)  ← + внешнее предусловие
          └─▶ Polish (T047–T051)
```

## Параллельные возможности

- **Foundational**: T004, T005, T006, T007 — разные файлы, независимы.
- **US3**: T009 и T013 параллельно с T014 (документ).
- **US1**: T015, T016, T017, T019, T022 — разные модули; тесты T024–T027 параллельны между собой.
- **US4 / US6** независимы друг от друга и от US2 после завершения US1.

## MVP

**Foundational + US3 + US1** — ежедневный воспроизводимый захват с доказанной завершённостью батча.
US2 делает его полезным (отчёт перестаёт читать живую BI), но захват уже имеет ценность как
неизменяемый аудит входов (принцип III).

## Definition of Done фичи

- [X] SC-001 равенство «регистр == живая BI» на одном `as_of` — 0 расхождений (прогон 2026-08-14, `as_of = 09:00:42`)
- [X] SC-004 тест-регресс оси отсечки — зелёный
- [X] SC-007 сверка по каналам сходится 8→8 (8 каналов, 0 строк без пары)
- [X] `ruff` + `mypy --strict` + тесты — зелёные (292 юнит/контрактных, интеграционные на живой BI)
- [ ] `/speckit-analyze` → `/speckit-verify` → `/speckit-review` → `formula-verifier` — PASS
- [ ] строка этапа 2.5 в `docs/roadmap.md` → `done`
