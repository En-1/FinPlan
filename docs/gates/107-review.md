# Вердикт гейта — окно `107` «Новый сигнал не доживает до паспорта и не защищён»

> Файл живёт в `docs/gates/107-review.md`.
> Круги **дописываются сверху**, прошлые сохраняются дословно — расхождение записей фиксируется, а не
> редактируется. Незакоммиченный вердикт не существует.
> Зачем, когда и какие гейты нужны — [quality-gates.md](../process/quality-gates.md).

> **Процессное примечание (записано круга 2, задним числом по факту):** круг 1 был прогнан субагентом
> `code-reviewer` 2026-09-09 и дал `FAIL`, но вердикт не был закоммичен файлом до начала волны правок
> — правило «незакоммиченный вердикт не существует» было нарушено фиче-чатом. Найдено самим кругом 2
> (must-fix 1 круга 2, процессный, не кодовый). Текст круга 1 ниже восстановлен из полного ответа
> субагента, сохранённого в транскрипте разговора, максимально дословно; отчёт в чате вердиктом не
> является, и эта запись задним числом такой статус ему не придаёт — она фиксирует то, что было
> найдено, для последующих окон.

## Круг `2` — АКТУАЛЬНЫЙ ВЕРДИКТ (последний: предел двух прогонов исчерпан)

verdict: **PASS** (по предмету гейта — коду и тестам инкремента; см. процессное примечание выше и
must-fix 1 этого круга про сам файл вердикта)
commit: `c076ee2` (волна — `20f1806`; сверху docs-only коммит заморозки `c076ee2`; `src/**`/`tests/**`
между ними не менялся — сверено самим гейтом: `git diff --name-only 20f1806..c076ee2 -- src tests`
пусто)
base: `083a0a8` (бриф окна, без изменений)
предыдущий круг: `df5373e` — **FAIL** (архив ниже, дословно)
gate: `/speckit-review` → субагент `code-reviewer` (Opus, high), **один** прогон, без перезапусков
run: 2026-09-09, область — `git diff 083a0a8..c076ee2 -- src tests docs` (вся база инкремента) плюс
отдельно диф самой волны `git diff 20f1806~1..c076ee2 -- src tests`
suite (**свои прогоны**, числа не переписаны из заморозки):
* целевые пять файлов предмета — **65 passed**, 0,97 с;
* `.venv/Scripts/pytest.exe -m "not data_dependent" -q -p no:randomly -rs` → **755 passed / 0 failed /
  0 skipped / 49 deselected**, 595,55 с — сходится с заморозкой (755) до единицы;
* `ruff check src tests` → All checks passed; `mypy --strict src` → Success, 78 файлов.

### Ограничения утверждения

- **Набор данных этим кругом не перегонялся** — волна не меняла ни один `data_dependent`-файл и ни
  один src-модуль настолько, чтобы это было содержательно (см. should-fix 2 — обоснование в заморозке
  об этом сформулировано неточно, хоть вывод и верен: правка `store.py` семантически no-op).
- **Четыре мутации круга 1 перепроверены лично, бинарной подменой, каждая применена и полностью
  откачена** (`git diff --numstat` до и после, `git status --porcelain` пуст в конце) — не приняты на
  слово из заморозки.

## must_fix

**1 (процессный, не кодовый).** `docs/gates/107-review.md` отсутствовал в дереве и в истории на
момент прогона круга 2 — вердикт круга 1 существовал только как ответ субагента в разговоре, а волна
правок по нему уже была сделана и закоммичена. Это нарушение правила «нет свежей заморозки/вердикта —
гейты не запускаются» пост-фактум: волна опиралась на решение, которое не было зафиксировано файлом.
**Закрыт этим коммитом** — файл записан, круг 1 восстановлен дословно из транскрипта ниже.

Кодовых/тестовых must-fix в этом круге нет: все находки круга 1 (1 must-fix, 3 should-fix) закрыты
и перепроверены собственной мутацией (таблица ниже), новых must-fix волна не внесла.

### Четыре мутации круга 1 — перепроверены заново, независимо

| находка круга 1 | мутация | было в круге 1 | стало в круге 2 |
|---|---|---|---|
| must-fix 1 | `service.py:173` `decision.as_of` → `server_now(conn)` | 669 passed, молча | **1 failed** (`test_check_readiness_measures_timeliness_at_the_decision_moment`) / 727 passed |
| should-fix 2 | `store.py:135` `.get("timeliness")` → `["timeliness"]` | молча | **1 failed** (`test_a_pre_107_meta_json_without_the_timeliness_key_at_all_still_reads`, `KeyError`) / 14 passed |
| should-fix 3 | `readiness.py:372` обезличивание пары в `detail` | молча | **1 failed** (`test_timeliness_detail_names_the_actually_overdue_pairs`) / 727 passed |
| should-fix 4 | `readiness.py:278` `== 0` → `< documents_checked` (частичный лаг блокирует) | фикстура 1/1 была слепа | **2 failed**, в т.ч. `test_the_blocking_probe_does_not_fire_on_a_healthy_fixture` |

Содержательность новых зондов проверена, а не принята на слово: фикстура REQ-5 не тавтологична
(`documents_checked=2 / with_movements=1` → `status == "lag"`, ветка `lagging` в `propagation_result`
реально задействована); архивный тест round-trip несёт собственную охрану
(`assert "timeliness" in data["readiness"]` — если писатель перестанет писать ключ, тест скажет об
этом явно, а не станет молча зелёным); `_SERVER_NOW = _AS_OF + 5ч` устраняет именно тождество значений
(зонд теперь чувствителен и к `None`, и к серверному «сейчас»).

## deferred / should-fix (в волну не входят — `PASS`, правка запрещена; строкой в `docs/backlog.md`)

1. **`src/capture/service.py:176` — проводка `server_now(conn)` в `decided_at` не покрыта.** Мутант
   `verdict(stability, propagation, thresholds_check, decision.as_of, timeliness=timeliness)` (подмена
   `decided_at` на `decision.as_of`) → **728 passed**, молча. Волна уже завела нужную оснастку
   (`_SERVER_NOW = _AS_OF + 5ч` в `test_check_readiness_wiring.py`) — закрывается одной строкой
   `assert verdict.decided_at == _SERVER_NOW`. В мандат `REQ-2` эта ось не входила (проводка
   `timeliness`, а не `decided_at`).
2. **`tests/integration/test_freshness_live.py:113` — живой тест переписывает блокирующее правило
   второй копией**, а не через `propagation_result`: `documents_checked > 0 and
   documents_with_movements == 0` продублировано вместо вызова продуктивной функции. Мутация правила в
   `readiness.py` этот тест не покрасит. До окна 107 это не входило в его предмет; после разведения
   REQ-5 копия избыточна — тест мог бы звать `propagation_result` и утверждать `status != "failed"`.
3. **`tests/unit/test_propagation_probe_window.py:298-299` — `_ARRIVED_REF`/`_LAGGING_REF` в
   SCREAMING_SNAKE внутри функции**, тогда как аналог в том же файле (`doc_ref`, строка 67) — нижним
   регистром. Косметика, ruff не ловит.
4. **`docs/backlog.md`, запись «Проводка второй пробы…» (блок «ЗАКРЫТО окном 107») — след находки
   круга 1 неполон.** Запись говорит, что тест красит подмену `decision.as_of` на `None`, но после
   волны он красит ЕЩЁ и подмену на `server_now(conn)` — ровно ту, что в круге 1 круга ревью проходила
   молча (669 passed). Дописать вторую ось в запись.
5. **`docs/handoff/107-freeze.md` (раздел «ВОЛНА 1», обоснование неперегона набора данных) —
   формально неточно.** Написано «ни один src-модуль, который они используют, волной не менялся»;
   волна меняла `src/capture/store.py` (`20f1806`), а `tests/integration/test_capture_equals_live.py`
   импортирует `LocalCaptureStore` оттуда же. Вывод («перегонять не нужно») верен по другой причине:
   правка семантически no-op (`CheckResult` — frozen dataclass без `__bool__`/`__len__`, `if x` ≡
   `if x is not None`). Формулировка в заморозке исправлена этим же коммитом (см. ниже) — не
   откладывается, это правка её собственной точности, а не работы по предмету.

## nit

Не заведено отдельно — все замечания этого уровня из круга 1 (стиль, дублирующий импорт) закрыты
волной; единственный оставшийся (консолидация `_capture_queries`) — объявленное решение НЕ трогать
(риск для пяти чужих тестов), см. `docs/handoff/107-freeze.md`, «НЕ ВЗЯТО В ВОЛНУ».

## Критерии приёмки из спеки

| Критерий | Итог | Чем подтверждён |
|---|---|---|
| `REQ-1` — persist/restore `timeliness`, повтор с тем же ключом отдаёт просрочку | PASS | `tests/contract/test_capture_meta.py::test_timeliness_survives_a_round_trip` + архивный round-trip (`test_a_pre_107_meta_json_without_the_timeliness_key_at_all_still_reads`, круг 2); оба зонда перепроверены мутацией |
| `REQ-2` — проводка обеих проб в `check_readiness` покрыта | PASS (одна ось вне мандата не покрыта — deferred 1) | `tests/unit/test_check_readiness_wiring.py`, оба мутанта круга 1 (снятие `timeliness=`, подмена `decision.as_of` на `None`/`server_now(conn)`) перепроверены и красят |
| `REQ-3` — строгость границы `over_limit` | PASS | `test_the_boundary_is_strict_lag_exactly_at_the_limit_stays_out`, лаг ровно 24 ч |
| `REQ-4` — `detail` не утверждает «всё доехало» при непустых `pairs`, называет пару | PASS | `test_timeliness_detail_names_the_actually_overdue_pairs`, мутант обезличивания красит |
| `REQ-5` — свойство кода живой пробы отделено и проверяется без BI, живая проба — `data_dependent` | PASS | `test_the_blocking_probe_does_not_fire_on_a_healthy_fixture` (частичный доезд 1/2, не идеал), живой тест помечен `@pytest.mark.data_dependent` |
| Мандат — публикуемые числа отчёта не двигаются | PASS | `git diff --name-only 083a0a8..c076ee2 -- src/extract/ src/transform/` пусто |
| Мандат — набор кода не меньше базы, `skip` назван, ruff/mypy чисты | PASS | 755 ≥ 748 базы; 0 skip в наборе кода; ruff/mypy чисты |
| Границы мандата (посторонних предметов нет) | PASS | диф — `src/capture/store.py`, `src/config/source_registry.py`, `src/db/freshness.py` (документно), тестовые файлы предмета, `docs/backlog.md`, `.specify/task-spec.active`; регистр (`publisher.py`/`db_reader.py`) сознательно не тронут (заморозка) |

Подтверждение чтением кода подтверждением не считается: каждая из четырёх находок круга 1 закрыта
собственной мутацией, перепроверенной независимо в круге 2, а не пересказом заморозки.

## Архив

Ниже — **круг 1 дословно** (восстановлен из полного ответа субагента в разговоре — см. процессное
примечание вверху файла), включая его собственный заголовок в том виде, в каком он был получен.

## Круг `1` — АКТУАЛЬНЫЙ ВЕРДИКТ

verdict: **FAIL** (1 must-fix)
commit: `1b2e177` (реализация — `df5373e`; заморозка — `1b2e177`, docs-only, `src/**`/`tests/**` между
ними не менялся)
base: `083a0a8`
предыдущий круг: нет — это первый круг
gate: `/speckit-review` → субагент `code-reviewer` (Opus, high), **один** прогон, без перезапусков
run: 2026-09-09, область — `git diff 083a0a8..1b2e177 -- src tests docs`
suite: целевые пять файлов предмета — 64 passed; полный набор кода не перегонялся кругом (числа приняты
из заморозки, оговорка ниже)

### 1. Вердикт (дословно)

Не готово к MR — один must-fix. Предмет закрыт по существу: четыре зонда мандата я перепроверил
своими мутациями, каждый краснеет ровно один тест, продуктивный путь REQ-1 реален (не гипотетичен).
Но один из двух зондов REQ-2 не ловит именно тот класс, который сам же называет в докстринге
(«сдвинутый момент» — принцип X называет его MUST): мутант выживает зелёным, замер — **669 passed**.
Правка на одну строку, проверена мной. Плюс три should-fix того же типа «утверждение шире, чем зонд».
Всё — в тестах; `src/**` этого окна корректен как есть, публикуемых чисел не касается (пропуск
`verify` обоснован).

Одна волна: must-fix + should-fix + nit вместе, один перезапуск.

### 2. Находки (дословно)

#### must-fix

**1. `tests/unit/test_check_readiness_wiring.py:63` — «сдвинутый момент» проходит молча**

`server_now` замокан тем же значением, что и `decide_as_of`:

```python
monkeypatch.setattr("src.capture.service.decide_as_of", lambda *a, **k: SimpleNamespace(as_of=_AS_OF))
monkeypatch.setattr("src.capture.service.server_now", lambda conn: _AS_OF)
```

Поэтому `calls["timeliness_as_of"] == _AS_OF` (строка 104) не различает `decision.as_of` и серверное
«сейчас». Мой прогон мутанта `propagation_timeliness(conn, server_now(conn))` в
`src/capture/service.py:173`: **669 passed** на всём наборе `tests/unit + tests/contract`. Докстринг
теста (строка 93) утверждает обратное: «обязана мериться от `decision.as_of`, а не от `None`/
серверного «сейчас»». Это ровно тот класс, для которого принцип X требует падающую мутацию, и ровно
тот дефект, о котором говорит `docs/gates/106-review.md`, deferred 4 (при `strict` срок плыл бы по
времени суток прогона — принцип IX).

Фикс (проверен мной: с фиксом мутант краснеет, чистый код — 2 passed):

```python
from datetime import datetime, timedelta
...
monkeypatch.setattr("src.capture.service.server_now", lambda conn: _AS_OF + timedelta(hours=5))
```

Заодно `decided_at` вердикта перестаёт совпадать с `as_of` — это честнее относительно продуктива.

#### should-fix

**2. `src/capture/store.py:133` + `tests/contract/test_capture_meta.py:203` — ветка обратной
совместимости без зонда**

Мутант `readiness["timeliness"]` вместо `readiness.get("timeliness")`: **669 passed**. То есть
заявленная в `docs/handoff/107-freeze.md:39-40` и в `docs/backlog.md` («`.get` — совместимость со
старыми `meta.json`») совместимость не доказана. `test_a_verdict_without_a_timeliness_probe_restores_none`
проверяет другое: новый писатель всегда пишет ключ со значением `null`, а пре-107 артефакт ключа не
имеет вовсе. Регресс здесь — `KeyError` в `audit_versions()`/`latest()` на уже лежащих на диске
каталогах, то есть падение всего пути захвата, а не потеря сигнала.

Фикс — доработать этот же тест (~4 строки): после `save` прочитать `meta.json`,
`data["readiness"].pop("timeliness")`, записать обратно и утверждать, что `store.latest("summary")`
возвращает вердикт с `timeliness is None`, а не роняет разбор.

**3. `tests/unit/test_propagation_lag_signal.py:239` — имя теста шире зонда**

Тест называется `test_timeliness_detail_names_the_actually_overdue_pairs`, но какие пары названы в
`detail`, не утверждает. Мутант, который оставляет ветку, но выбрасывает имена
(`"; ".join("неизвестная пара" for r in overdue)` в `src/capture/readiness.py:371-374`): **669
passed**. REQ-4 («не утверждает "всё доехало" при непустых `pairs`») закрыт, а «names the pairs» —
нет.

Фикс — одна строка к первому блоку:

```python
assert "Документы.План → РегистрыНакопления.РазмещениеВПланы.Обороты: 19/20" in overdue_check.detail
```

**4. `tests/unit/test_propagation_probe_window.py:280-310` — фикстура не воспроизводит то, что
охранял живой тест**

Живой тест краснел/зеленел на данных с ЧАСТИЧНЫМ доездом (`Документы.План` 19/20) — именно
«частичный лаг не блокирует» и было свойством механизма, которое он держал. Фикстура же отдаёт один
документ с движениями (1/1), то есть идеальный доезд; ветка `lagging` в `propagation_result` не
задействована. Дыры в покрытии нет (`tests/unit/test_readiness.py:143
test_propagation_partial_lag_is_disclosed_not_blocking` держит эту ветку синтетически), но заявка
«свойство МЕХАНИЗМА живого теста перенесено на фикстуру» шире факта.

Фикс — вернуть в фикстуру форму живых данных: отдавать два документа (`b"\x01\x02"`, `b"\x03\x04"`),
движения только по первому, и утверждать `check.status == "passed"` вместо `!= "failed"` (позитивная
форма).

#### nit

5. `src/capture/store.py:115` — `asdict(...) if meta.readiness.timeliness else None` использует
   истинностность; привести к `is not None`.
6. `tests/unit/test_propagation_probe_window.py:293` — локальный `from src.config.source_registry
   import PROPAGATION_PAIRS` дублирует модульный импорт (строка 45); удалить.
7. `tests/unit/test_propagation_probe_window.py:296-300` — вторая копия диспетчера по тексту SQL
   рядом с `_capture_queries`; лучше параметризовать существующий хелпер.
8. `tests/contract/test_capture_meta.py:180` — `CaptureMeta(**{**_meta().__dict__, "readiness": ...})`;
   `dataclasses.replace(_meta(), readiness=...)` читается прямее (конвенция репозитория,
   `store.py:258`).

### 3. Что проверено и выглядит корректно (дословно, сокращено до сути)

Зонды (мутации, бинарная подмена + откат, дерево чистое): убрать ключ `"timeliness"` в
`_meta_to_json` → красный ровно `test_timeliness_survives_a_round_trip`; убрать `timeliness=timeliness`
в `_meta_from_json` → тот же тест; убрать `, timeliness=timeliness` в `service.py:176` → красный ровно
`..._wires_the_timeliness_probe_into_the_verdict`; `propagation_timeliness(conn, None)` → красный ровно
`..._measures_timeliness_at_the_decision_moment`; `lag >= limit_hours` → красный ровно
`..._boundary_is_strict_lag_exactly_at_the_limit_stays_out`; `overdue = []` → красный ровно
`test_timeliness_detail_names_the_actually_overdue_pairs`; `documents_with_movements=0` в фикстуре
здоровых данных → красный ровно `..._does_not_fire_on_a_healthy_fixture`.

Продуктивный путь REQ-1 подтверждён, а не предположен: `src/capture/service.py:354 publish_local`
возвращает результат `store.save` (на повторе — `existing`, прочитанный с диска), и именно этот `meta`
уходит в `capture_passport` (`src/cli.py:906, 917`).

Числа и инструменты сходятся с заморозкой: `--collect-only -m "not data_dependent"` → 754/803 (49
deselected); `-m "data_dependent"` → 49/803 (= 45 passed + 4 skipped заморозки). `ruff check src
tests` — All checks passed; `mypy --strict src` — Success, 78 files; затронутые файлы — 64 passed;
весь `tests/unit + tests/contract` — 669 passed.

Безопасность: секретов, токенов, строк подключения и ПД в диффе нет; фикстуры синтетические;
`.env`, `.mcp.json`, `Выборка.sel`, `Выборка.sql` не тронуты; маркер `.specify/task-spec.active` на
месте.

Отложенное — отложено правильно: `src/capture/publisher.py:210-214` по-прежнему отправляет `checks`
без `timeliness` и без `facts` — вопрос владельца, записан в ГРАБЛИ заморозки и в бэклоге; расширять
его этим окном было бы выходом за мандат.

## Архив (продолжение)

Предыдущих кругов, кроме круга 1 выше, нет.
