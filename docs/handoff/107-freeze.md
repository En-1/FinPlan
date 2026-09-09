# Заморозка и передача — окно `107` «Новый сигнал не доживает до паспорта и не защищён»

> Файл живёт в `docs/handoff/107-freeze.md`. Вход гейт-прогона `review` (единственный назначенный
> гейт — `verify` намеренно не запускается, публикуемые числа не меняются).
> Мандат — [docs/task-spec-timeliness-signal-coverage.md](../task-spec-timeliness-signal-coverage.md).
> **АКТУАЛЬНОЕ СОСТОЯНИЕ — раздел «ВОЛНА 1» ниже** (вход круга 2, последнего). Блок «Круг 1» сохранён
> дословно ниже — так, как он был записан перед первым прогоном гейта.

## ВОЛНА 1 — по `FAIL` круга 1 `review`, одна волна, один перезапуск

```text
ФАЗА: волна правок по FAIL круга 1, завершена; вход круга 2 (ПОСЛЕДНЕГО)
SHA: 20f1806 (волна); заморозка коммитится следующим docs-only коммитом, src/**/tests/** между
     ними не меняется
base: df5373e (реализация круга 1, без изменений — волна правит только тесты + одну строку стиля
     в store.py)
РЕШЕНИЕ, ПО КОТОРОМУ СДЕЛАНА ВОЛНА: docs/gates/107-review.md, круг 1 (`FAIL`, 1 must-fix,
     3 should-fix, 4 nit — все найдены субагентом `code-reviewer`, каждый перепроверен им
     собственной мутацией).
ЗАКРЫТО ВОЛНОЙ:
  must-fix 1 (`tests/unit/test_check_readiness_wiring.py`): `server_now` был замокан ТЕМ ЖЕ
     значением, что и `decision.as_of` (`_AS_OF`), поэтому мутант «мерить своевременность от
     `server_now(conn)` вместо `decision.as_of`» (`service.py:173`) проходил молча — **669 passed**
     на `tests/unit + tests/contract`. Фикс: `server_now` мокан ЗАВЕДОМО другим значением
     (`_AS_OF + timedelta(hours=5)`). Проверено: тот же мутант теперь красит РОВНО
     `test_check_readiness_measures_timeliness_at_the_decision_moment` (1 failed / 726 passed),
     откачен.
  should-fix 2 (`tests/contract/test_capture_meta.py`): новый тест
     `test_a_pre_107_meta_json_without_the_timeliness_key_at_all_still_reads` симулирует АРХИВНЫЙ
     `meta.json` (ключа `"timeliness"` нет вовсе, а не `null`) — прежний тест проверял только
     текущего писателя, где ключ есть всегда. Мутант `readiness["timeliness"]` вместо
     `readiness.get("timeliness")` в `_meta_from_json` теперь красит этот тест `KeyError`
     (1 failed / 14 passed на `test_capture_meta.py`), откачен.
  should-fix 3 (`tests/unit/test_propagation_lag_signal.py`): добавлено утверждение, что `detail`
     называет КОНКРЕТНУЮ недоехавшую пару и числа (`"Документы.План → …Обороты: 19/20"`), а не
     только факт «просрочка есть». Мутант, обезличивающий имена пар в `readiness.py:371-374`
     (`"неизвестная пара"` вместо `f"{r.document} → {r.register}: …"`), теперь красит ровно этот
     тест, откачен.
  should-fix 4 (`tests/unit/test_propagation_probe_window.py`): фикстура
     `test_the_blocking_probe_does_not_fire_on_a_healthy_fixture` переписана — два документа на
     пару, движения только у одного (частичный доезд 1/2), как было на живых данных
     (`Документы.План` 19/20), вместо идеального 1/1, где ветка `lagging` не задействована.
     Утверждение — позитивное (`check.status == "passed"`), а не `!= "failed"`.
  nit 5 (`store.py:115`): `if meta.readiness.timeliness else None` → `is not None` (семантика поля
     — «`None` — проба не выполнялась», не «пустая проба»).
  nit 6 (`test_propagation_probe_window.py`): снят дублирующий локальный импорт
     `PROPAGATION_PAIRS` (уже есть на уровне модуля); `propagation_result` берётся через уже
     импортированный `readiness_module`.
  nit 8 (`test_capture_meta.py`): `CaptureMeta(**{**_meta().__dict__, ...})` →
     `dataclasses.replace(_meta(), ...)` — конвенция репозитория (`store.py:258`).
НЕ ВЗЯТО В ВОЛНУ (сознательно, косметика с риском для чужих тестов):
  nit 7 — консолидация диспетчера `fetch_all` в фикстуре REQ-5 с существующим хелпером
     `_capture_queries` (параметризовать `arrived_refs`). Хелпер разделяют пять других тестов
     файла, которые проверяют только текст SQL, а не значения `PropagationResult` — риск правки
     общего хелпера превышает выгоду чисто стилистического слияния. Оставлено как есть, названо
     здесь, а не молчанием.
ТЕСТЫ (свой прогон, 2026-09-09, чистое дерево):
  .venv/Scripts/pytest.exe -m "not data_dependent" -q -p no:randomly -rs
    -> 755 passed / 0 failed / 0 errors / 0 skipped / 49 deselected, 948,28 с
  .venv/Scripts/pytest.exe -m "data_dependent" -q -p no:randomly -rs
    -> НЕ ПЕРЕГОНЯЛСЯ волной. **Уточнение по находке круга 2 гейта `review`, should-fix 5:**
       предыдущая формулировка здесь («ни один src-модуль, который они используют, волной не
       менялся») была НЕВЕРНА — `src/capture/store.py` волна меняла (`20f1806`), а
       `tests/integration/test_capture_equals_live.py` (`data_dependent`) импортирует
       `LocalCaptureStore` именно оттуда. Настоящая причина, по которой перегон не нужен: правка —
       `is not None` вместо истинностной проверки (nit 5 круга 1) — семантически **no-op**:
       `CheckResult` (`src/capture/model.py`) — `frozen`-датакласс без `__bool__`/`__len__`, поэтому
       `if x` и `if x is not None` эквивалентны для любого его экземпляра. Число круга 1
       (45 passed / 4 skipped / 0 failed, `docs/handoff/107-freeze.md`, круг 1) остаётся в силе не
       потому, что src не менялся, а потому, что менявшаяся строка не меняет поведение.
  ruff check src tests -> All checks passed
  mypy --strict src -> Success, 78 файлов
СОСТАВ ЧИСЛА (код): 754 круга 1
      + 1 (tests/contract/test_capture_meta.py::test_a_pre_107_meta_json_without_the_timeliness_key_at_all_still_reads
           — should-fix 2)
      = 755. Остальные правки волны меняли СУЩЕСТВУЮЩИЕ тесты (усиливали зонд), новых тестов не
      добавляли. Проверено `--collect-only` по изменённым файлам.
СОСТАВ КОММИТА (20f1806): `src/capture/store.py` (nit 5), `tests/contract/test_capture_meta.py`
     (should-fix 2, nit 8), `tests/unit/test_check_readiness_wiring.py` (must-fix 1),
     `tests/unit/test_propagation_lag_signal.py` (should-fix 3),
     `tests/unit/test_propagation_probe_window.py` (should-fix 4, nit 6).
ЗАКРЫТО: круг 1 review — FAIL (1 must-fix, 3 should-fix, 4 nit; сам код `src/**`, кроме одного
     стилевого nit, дефекта не содержал — все находки были в силе ЗОНДОВ, не в продуктивном пути).
     ОДНА волна (`20f1806`), готовится ОДИН перезапуск (круг 2, последний).
ДАЛЬШЕ: гейт `review`, круг 2, на SHA (после коммита этой заморозки), база диффа — та же `083a0a8`
     (волна не меняет границу мандата). При `PASS` — маркер `.specify/task-spec.active` снимается,
     роадмап (строка 107) сворачивается, `docs/backlog.md` не правится. Третий прогон не
     назначается по правилу окна.
ГРАБЛИ ВОЛНЫ:
  1. Мокать `server_now`/`decision.as_of` ОДНИМ И ТЕМ ЖЕ значением в тесте проводки — типовая
     ловушка: зонд перестаёт различать «взято из decision» и «взято из server_now», хотя обе
     подмены выглядят настоящими вызовами. Разные значения — минимальная защита от этого класса.
  2. `code-reviewer` перепроверял КАЖДУЮ находку собственной мутацией, а не утверждением по коду —
     все 8 (1+3+4) числа выше из его прогона, а не из моего пересказа находок.
```

## Круг 1 — сохранено дословно

```text
ФАЗА: реализация, завершена
SHA: df5373e (реализация; заморозка коммитится следующим docs-only коммитом, src/**/tests/**
     между ними не меняется)
base: 083a0a8 (бриф окна, без изменений src/tests)
ТЕСТЫ (свой прогон, 2026-09-09, чистое дерево):
  .venv/Scripts/pytest.exe -m "not data_dependent" -q -p no:randomly -rs
    -> 754 passed / 0 failed / 0 errors / 0 skipped / 49 deselected, 811,96 с
  .venv/Scripts/pytest.exe -m "data_dependent" -q -p no:randomly -rs
    -> 803 собрано: 45 passed / 0 failed / 0 errors / 4 skipped, 748,64 с (живая BI)
  SKIP (набор данных, все 4 названы — состав НЕ изменился этим окном):
    * 3 — tests/integration/test_plan_balances_netto.py:197, дрейф населения (нет ключей с ростом
      от знакового фильтра; файл этим окном не трогался);
    * 1 — tests/integration/test_reserve_acceptance.py:231 (вырождение приёмочных случаев второго
      знака фичи 005, та же строка, что в заморозках 105/106).
  ruff check src tests -> All checks passed
  mypy --strict src -> Success, 78 файлов
СОСТАВ ЧИСЛА (код): 748 базы (verify 106, круг 2)
      + 2 (tests/contract/test_capture_meta.py: test_timeliness_survives_a_round_trip,
           test_a_verdict_without_a_timeliness_probe_restores_none — REQ-1)
      + 2 (tests/unit/test_check_readiness_wiring.py, новый файл — REQ-2)
      + 2 (tests/unit/test_propagation_lag_signal.py: test_the_boundary_is_strict_lag_exactly_at_the_limit_stays_out
           — REQ-3, test_timeliness_detail_names_the_actually_overdue_pairs — REQ-4)
      + 1 (tests/unit/test_propagation_probe_window.py::test_the_blocking_probe_does_not_fire_on_a_healthy_fixture
           — REQ-5, свойство кода, новый тест в наборе кода)
      − 1 (tests/integration/test_freshness_live.py::test_the_blocking_probe_does_not_fire_on_healthy_data
           помечен `data_dependent` и перешёл в набор ДАННЫХ — REQ-5, свойство данных; этот тест уже
           входил в базу 748, поэтому здесь вычитается, а не учитывается как новый)
      = 748 + 7 − 1 = 754. Проверено поштучно `--collect-only` по каждому изменённому файлу.
      Набор данных: 44 (verify 106, круг 2) + 1 (перемещённый живой тест) = 45. Сходится.
СОСТАВ КОММИТА (df5373e):
  src/capture/store.py                    (REQ-1: `_meta_to_json`/`_meta_from_json` — сериализация
                                            и восстановление `readiness.timeliness`, `.get` для
                                            обратной совместимости со старыми meta.json)
  src/config/source_registry.py           (документно: `PropagationPair.sample_size` — предел меры
                                            своевременности объявлен явно)
  src/db/freshness.py                     (документно: докстринг `propagation_check` синхронизирован
                                            с тем, что `no_data` не блокирует с окна 106)
  tests/contract/test_capture_meta.py     (REQ-1 — round-trip своевременности, включая случай
                                            timeliness=None)
  tests/unit/test_check_readiness_wiring.py  (новый — REQ-2, проводка обеих проб в check_readiness)
  tests/unit/test_propagation_lag_signal.py  (REQ-3 — строгость границы; REQ-4 — текст detail)
  tests/unit/test_propagation_probe_window.py (REQ-5 — свойство кода на фикстуре)
  tests/unit/test_readiness.py            (документно: обоснование пустой пробы переписано под
                                            две пробы, окно 106 копировало обоснование своевременности
                                            на живость по ошибке)
  tests/integration/test_freshness_live.py   (REQ-5 — живой тест помечен `data_dependent`)
  docs/backlog.md                         (четыре записи окна 106 закрыты окном 107; sample_size и
                                            обоснование закрыты документно; интеграционные тесты —
                                            частичное снятие для одного теста, общий вопрос открыт)
  .specify/task-spec.active               (маркер окна; снимается при закрытии)
СДЕЛАНО: все четыре предмета пачки закрыты зондами (REQ-1…REQ-5); попутные документные правки
  (`sample_size`, обоснование пустой пробы) сделаны.
НЕ СДЕЛАНО: ничего из состава пачки не осталось несделанным.
ОТЛОЖЕНО: регистр (`src/capture/publisher.py`/`src/capture/db_reader.py`) НЕ тронут — тот же вопрос
  владельца из находки окна 106 («своевременность в регистр или только в паспорт создающего
  прогона») остаётся нерешённым; фиксация REQ-1 ограничена локальным хранилищем, которым сегодня и
  пользуется `check_readiness`. Строка — в `docs/backlog.md` (внутри записи предмета 1).
  Общий вопрос «интеграционные тесты — класс кода, а не один тест» — не решался, остаётся открытым
  (владелец, не эта волна).
ОТКРЫТО: нет нового сверх мандата.
ДАЛЬШЕ: гейт `review` на SHA (после коммита заморозки), база диффа 083a0a8. Вердикт —
  `docs/gates/107-review.md`. При `PASS` — маркер `.specify/task-spec.active` снимается, роадмап
  (строка 107) сворачивается. `verify` не запускается — решение зафиксировано в брифе.
ГРАБЛИ:
  1. Регистр (`publisher.py`/`db_reader.py`) сериализует `checks` БЕЗ `facts` (по всем трём проверкам,
     не только для гипотетической своевременности) — даже добавление `timeliness` туда не сделало бы
     `propagation_lag_report` работоспособным на прочитанной из регистра версии без facts (`due_by`,
     `pairs`). Это отдельный, более широкий предел регистра, не предмет этого окна.
  2. Мутационные зонды применялись бинарной подменой (Edit) с прогоном `git diff --stat` до и после
     возврата — ни одна мутация в дереве не осталась (см. коммит `df5373e`, дерево чисто).
```
