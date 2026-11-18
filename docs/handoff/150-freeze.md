# Заморозка и передача — окно `150` (task-spec: пачка should-fix/nit гейтов 146–149)

> Маршрут task-spec, гейт **review** (числа домена не меняет: пины/комментарии/текст лог-строки).
> Мандат — `docs/handoff/150-task-spec.md`.

```text
БАЗА: e92dc69
ФАЗА: реализация завершена (sync-делегат implementer; задача начата ночью 19.11)
SHA: 56dc7f2 (диф гейту: tmp/150-diff.patch — src+tests+docs)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -q -n auto -> 1077 passed / 1 skipped / 0 failed
       + 52 deselected (2478,02 с, cmd-файл tmp/150-run.cmd -> tmp/150-canon.log; collect 1078/1130)
СОСТАВ ЧИСЛА: 1072 канона 149 + 5 (test_ust_dedup_proveden_predicate_mutation_is_red,
       test_ust_dedup_admdeleted_predicate_mutation_is_red,
       test_alias_pin_not_quenched_by_comment_mention,
       test_kzh_nullks_counter_mirrors_b10_exactly,
       test_kzh_nullks_mirror_mutation_is_red); точечные 3 файла — 38 passed; скип 1 = базовый.
СОСТАВ КОММИТА: tests/unit/test_goods_balances_catalog_materialization.py (пин _require_ust_dedup
       +2 assert +2 мутации; хелпер _obl_into ×3 вызова), tests/unit/test_adm_counts_aliases.py
       (regex-пин SELECT-списка + санити-мутация «гасился бы подстрокой»),
       tests/unit/test_goods_balances_src.py (_kzh_subquery + пин симметрии зеркала + мутация;
       пин формата лог-строки в spy-тесте), src/extract/sources/goods_balances_src.py
       (два комментария: «родитель ПОДРАЗДЕЛЕНИЯ», тай-брейк Ссылка DESC; лог счётчика —
       плейсхолдеры ветка %d/%d %s), docs/handoff/146-task-spec.md:47 («лог наблюдаемости,
       вне meta_payload»).
СДЕЛАНО: REQ-1..6 мандата (пины предикатов #ust, regex-пин алиасов, хелпер split, комментарии,
       лог idx, пин симметрии, docs-правка).
ЧИСЛА: канон 1072 -> 1077 (+5); данные/провод — без изменений; текст лог-строки счётчика
       NULL-ks меняется (наблюдаемость, осознанно).
ОТКЛОНЕНИЯ: пин #ust и хелпер живут в test_goods_balances_catalog_materialization.py (фактическое
       место находок гейтов; в task-spec назван соседний файл — оба предмета тронуты).
       Предсуществующий mypy attr-defined на test_goods_balances_src.py:386 (код 149) — не регресс
       окна (воспроизведён на базе), фикс — отдельной строкой backlog.
ГЕЙТ: review (tmp/150-diff.patch; канон уже прогнан — tmp/150-canon.log, свой полный прогон не
       нужен) -> docs/gates/150-review.md. FAIL -> одна волна -> перезапуск; предел три.
       PASS -> снятие маркера, push (сеть до gitlab была недоступна ночью 19.11 — коммиты
       e92dc69, d7951bc..HEAD локальны; доставить при восстановлении).
```
