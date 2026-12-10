# Вердикт гейта — фича 010 «publish-register-confirmation» (окно 159, М1б)

## Круг 1 — АКТУАЛЬНЫЙ ВЕРДИКТ

verdict: **PASS**
commit: `61de5cd` (дерево кода/тестов идентично `463bd4f`/`6eb8f1f`: `6eb8f1f..HEAD` — только
проза `docs/handoff/159-freeze.md`, сверено `git diff --stat`)
base: `963eb2f`
предыдущий круг: нет — круг 1
gate: `/speckit-verify` → субагент verify (модель унаследована от окна гейта), **один** прогон, без перезапусков
run: 2026-12-10, область — инкремент `963eb2f..6eb8f1f`
вне предмета: `3cbf415` «заморозка окна 159» — коммит самой заморозки внутри диапазона; задокументирован
в ней самой («+ коммиты заморозки (3cbf415, обновления SHA)»), кода не несёт, файл
`docs/handoff/159-freeze.md` — вход гейта. Правок кода вне предмета нет.
suite: **1194 passed / 0 failed / 0 errors / 1 skipped** — команда
`.venv\Scripts\pytest.exe -m "not data_dependent" -n auto --durations=20` (0:57:21, redirect
`tmp/gate-159/pytest.out`, 16 workers, 1195 items);
ruff `check src tests` — All checks passed; `mypy --strict src` — Success: no issues in 87 source files

Наблюдательные скрипты standards-hooks (CLI-режим `--gate`): `process-set-budget.mjs --gate .` —
пустой вывод, rc 0; `posttool-check.mjs --gate . <5 изменённых py-файлов>` — пустой вывод, rc 0
(конфига `.agents/posttool-check.json` нет — молчание скрипта норма); task-spec файлов в инкременте
нет (полный SDD), `task-spec-complete.mjs` не звался. Замечаний нет.

### Ограничения утверждения

- **skip 1**: `tests/unit/test_ci_config.py:248` — bash-шим станции
  (`C:\WINDOWS\system32\bash.EXE` найден, команды не исполняет, rc=1); тот же skip, что в базе
  158-го окна; на CI не воспроизводится. Подтверждён прицельным прогоном файла (`-rs`).
- Канон — набор `not data_dependent`; `data_dependent`-набор в гейт не входил (не в мандате).
- Мутации M1–M10 сверены гейтом **статически** (таблица ниже): каждой мутации сопоставлен
  конкретный убивающий ассерт; живых мутационных прогонов гейт не делал — правки `src/` вне
  мандата гейта (read-only). Живые прогоны мутаций выполнены окном (T009, запись в заморозке).
- Живой сервис не звался: все поведенческие проверки — `httpx.MockTransport`
  (`tests/unit/test_publish_register_poll.py`), канон — юнит/интеграционный набор.
- SC-001 «≤2 мин» — механизм подтверждён тестами в миниатюре и расчётом из замеров поезда 9.12
  (заморозка, критерий 1); живая валидация — контроль следующего поезда после мержа (у владельца).

## must_fix

пусто

## deferred

пусто — сверхмандатных находок нет, `docs/backlog.md` не трогался.

## Правки после `PASS`

пусто

## Трасса REQ → код → проверка

| REQ | Код (путь:строка) | Проверка (команда + результат) | Итог |
|---|---|---|---|
| FR-001 успех = версия в регистре (as_of+grain+accepted+отпечаток) | `src/capture/publisher.py:582-703` (`_await_confirmation`, `_find_our_version` критерий D4: 655-683; `_register_result` 688-703) | канон 1194/1/0; `test_read_timeout…:153` (успех из регистра), `test_not_accepted…:255`, `test_version_of_another_moment…:355`, `test_register_as_of_with_seven_fractional_digits_matches:365` — зелёные | PASS |
| FR-002 транспортный сбой POST → опрос (период/бюджет) | `publisher.py:532-556` (ветка `TransportError`; `_UNDELIVERED_ERRORS` 104-108 — без опроса), `597-617` (бюджет-стена, период), `_post_once:705-742` | `test_read_timeout…:153`, `test_single_get_failure…:267`, `test_poll_401_relogins…:277`, `test_attempt_zero_post_timeout_is_the_short_one:329` — зелёные | PASS |
| FR-003 живой ответ — прежний путь, 409/422 без опроса | `publisher.py:519-535` (попытка №0 коротким таймаутом), `560` (`_interpret`), `790-849` | `test_live_201…:378` (get_calls==0), `test_live_409…:390`, `test_live_422…:403`; `tests/unit/test_publish_idempotency.py` — тела не правились (диф: только 2 строки фикстуры `poll_budget_seconds=0.0`), в каноне зелёные | PASS |
| FR-004 промах бюджета → страховка; исчерпание → код 19 | `publisher.py:562-580` (`_post_insurance`: attempts−1, 19 при `remaining<=0`), `744-788` (`_post_with_retries`, код 19), `595-596` (бюджет 0 = опрос выключен) | `test_budget_miss…_200:183`, `_409:203`, `test_all_attempts_exhausted_raise_code_19:220` (`exit_code==19`, `load_calls==attempts`), `test_zero_budget…:315`, `test_broken_register_shape…:286` — зелёные | PASS |
| FR-005 чужой отпечаток → конфликт, оба отпечатка | `publisher.py:666-673` | `test_foreign_fingerprint…:168` (оба отпечатка в сообщении, повтор POST не отправлялся) | PASS |
| FR-006 данные идентичны обоим каналам, сентинел вычитается | `publisher.py:688-703` + `_register_unknown_codes:405-428` (сентинел 428), `196-202` (`confirmed_via`/`status_word`) | `test_register_path_carries_the_same_report_as_the_http_path:432` (отчёт CLI бит-в-бит), параметризация `:454-478` (8 кейсов), `test_register_result…:481`; HTTP-путь — `tests/unit/test_publish_idempotency.py:365,383` | PASS |
| FR-007 env-настройки 90/5/600, `FINPLAN_SERVICE_TIMEOUT_SECONDS` не тронут | `src/config/settings.py:247-252` (умолчания), `282-284` (env `FINPLAN_SERVICE_POST_TIMEOUT/_POLL_INTERVAL/_POLL_BUDGET_SECONDS`); диф `timeout_seconds`/`FINPLAN_SERVICE_TIMEOUT_SECONDS` не меняет; конверт 90+600=690 ≥ 660.9 (контракт §2) | ruff/mypy зелёные; `test_zero_budget…:315` и `test_attempt_zero…:329` (значения из настроек доходят до провода) | PASS |
| FR-008 секреты только из env | диф `publisher.py`/`settings.py` литералов секретов не добавляет (учётки — из `PublisherSettings`/env); `posttool-check.mjs --gate` — пусто | наблюдательные скрипты rc 0; чтение дифа | PASS |

US-покрытие: US1 — T004-T006 (`publisher.py` механизм + 14 тестов US1), US2 — T007 (3 теста),
US3 — T008 (3 теста + параметризация). tasks.md T001-T011 все `[x]`.

## Мутационное зондирование — сверка таблицы заморозки с тестами (10/10)

| Мутант | Убивающий ассерт (статическая сверка) | Итог |
|---|---|---|
| M1 инверсия сравнения отпечатка | `:153` → `161-165` (успех, `load_calls==1`) и `:168` → `174-180` (конфликт с обоими) | покрыт |
| M2 выброс проверки `as_of` | `:355` → `361-362` (assert `"response"`, `capture_id==101`) и `:235` → наполнители 241-252 | покрыт |
| M3 выброс `status=='accepted'` | `:255` → `263-264` (assert `"response"`, `load_calls==2`) | покрыт |
| M4 стена бюджета выброшена | `:183` → `199-200`: `get_calls<100` + «за бюджет опроса» в журнале (WARNING, не ERROR — без журнального ассерта мутация выживала бы, см. заморозку) | покрыт |
| M4u бюджет ×1000 | фикстура `:125` (`assert get_calls<1000`) + `:183` → `199` | покрыт |
| M5 страховка удалена (сразу 19) | `:183` → `195-198` (итог 200) и `:203` → `214-216` (409) | покрыт |
| M6 сентинел (регистр) не вычитается | параметризация `:462-464` (3 кейса с `00000`) | покрыт |
| M7 быстрый путь замкнут на опрос | `:378` → `387` (`get_calls==0`) | покрыт |
| M8 короткий таймаут не пробрасывается | `:329` → `352` (`post_timeouts == [13.5, 600.0]`) | покрыт |
| M9 подмена `capture_id`/`confirmed_via` | `:481` → `488-489` (`capture_id==777`) и `:153` → `161-162` | покрыт |
| M10 сентинел в обоих путях | регистр — параметризация `:462-464` (3); HTTP — `tests/unit/test_publish_idempotency.py:365,383` (2) = 5 падений — сходится с «красный (5 упало)» | покрыт |

Живых мутационных прогонов гейтом не делалось (правки `src/` вне мандата гейта); сверка
статическая, сомнений в покрытии ни по одному мутанту нет — выборочный живой прогон не потребовался.

## Критерии приёмки из спеки

| Критерий | Итог | Чем подтверждён |
|---|---|---|
| SC-001 ворота balances: ~11 мин → ≤2 мин | PASS (механизм; живая валидация — контроль следующего поезда, вне окна) | расчёт из замеров поезда 9.12 (заморозка, крит. 1: версия в регистре через 0.6–3 с, read-timeout 90 с, первый цикл GET /batches); тест-миниатюра `:153` проходит цепочку TE → poll → подтверждение |
| SC-002 данные идентичны прежнему поведению | PASS | `test_register_path_carries_the_same_report_as_the_http_path:432` (отчёт CLI бит-в-бит), M10 — сентинел симметрично обоим путям; `_interpret`/`read_rows` вне дифа (T011) |
| SC-003 быстрый ответ — путь не изменился | PASS | `test_live_201…:378` (`get_calls==0`), `:390`/`:403` (409/422 прежние классы); `test_publish_idempotency.py` без правок тел — зелёный в каноне |
| SC-004 таймаут-сценарии тестами | PASS | `test_read_timeout…:153` (poll нашёл версию, повтор не отправлялся) + `test_all_attempts_exhausted_raise_code_19:220` (`exit_code==19`) |
| SC-005 канон: одно число, skip назван | PASS | 1194/1/0 — здесь и в `specs/010-*/tasks.md` (одно число); skip `test_ci_config.py:248` назван; база 1167 + 27 новых = 1194 (19 тестов + 8 параметризаций — сходится с составом файла) |

Границы инкремента `963eb2f..6eb8f1f` (пофайловая сверка): `src/capture/publisher.py`,
`src/capture/scheduled.py` (чистый перенос примитивов + импорт, поведение сторожа не меняется —
сторож-тесты зелёные в каноне), `src/config/settings.py`,
`tests/unit/test_publish_register_poll.py` (новый),
`tests/unit/test_publish_idempotency.py` (2 строки фикстуры), `specs/010-*/` (8 файлов),
`.specify/feature.json`, `docs/handoff/159-freeze.md` (сама заморозка — вне предмета, см. шапку).
Файлов вне этого состава нет.

## Архив

нет — круг 1 первый.
