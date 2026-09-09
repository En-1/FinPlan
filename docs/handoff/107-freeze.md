# Заморозка и передача — окно `107` «Новый сигнал не доживает до паспорта и не защищён»

> Файл живёт в `docs/handoff/107-freeze.md`. Вход гейт-прогона `review` (единственный назначенный
> гейт — `verify` намеренно не запускается, публикуемые числа не меняются).
> Мандат — [docs/task-spec-timeliness-signal-coverage.md](../task-spec-timeliness-signal-coverage.md).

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
