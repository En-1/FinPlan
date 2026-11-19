# Заморозка и передача — окно `151` (task-spec: `ЗаяФакт` в `CAPTURE_SOURCES` — Э2-А / F19)

> Маршрут task-spec, гейты **verify + review** (правка меняет числа: состав захвата +`ЗаяФакт`).
> Мандат — `docs/handoff/151-task-spec.md`.

```text
БАЗА: 109b94a
ФАЗА: реализация завершена (sync-делегат implementer; ПРИМЕЧАНИЕ: первый запуск делегата упал
      по rate-limit, оставив незакоммиченный проход — финальный делегат сверил его построчно
      с мандатом, дополнил и закоммитил; в составе инкремента подключение fetch_zaya_fakt в
      transform/sources.py — необходимое следствие REQ-2 (без него ЗаяФакт не попадает в сборку),
      в мандате явно не названо, semantics дословная Выборка.sql B4)
SHA: 3176b8b (диф гейту: tmp/151-diff.patch — 12 файлов)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -q -n auto -> 1079 passed / 1 skipped / 0 failed
       + 52 deselected (3488,12 с, cmd-файл tmp/151-run.cmd -> tmp/151-canon.log, прогон НА SHA 3176b8b —
       гейтам полный повтор не обязателен, лог валиден; точечные 42 passed)
СОСТАВ ЧИСЛА: 1077 канона 150 + 2 (test_zayafakt_rows_reach_summary_without_skipped_counter,
       инверсия FR-008 в составе существующих тестов test_grains.py); мутация «убрать ЗаяФакт из
       CAPTURE_SOURCES» -> 3 красных (пин состава, инверсия, fold); скип 1 = базовый.
СОСТАВ КОММИТА: src/capture/model.py (CAPTURE_SOURCES = 8 + докстринг оси периода),
       src/capture/grains.py (лог/комментарии семь->восемь), src/capture/service.py
       (_SOURCE_TABLES += ЗаяФакт, FR-019 паспорт 8 источников), src/capture/validate.py (INV-3
       текст), src/capture/db_reader.py + src/cli.py (досланные вхождения «семи»),
       src/transform/sources.py (подключение fetch_zaya_fakt — см. ПРИМЕЧАНИЕ),
       docs/contracts/capture-register-v1.md (§4.3: 8 значений, «Исключён: Коррект», примечание
       оси периода; :75 паспорт входов; :150 source_code), tests: test_grains.py (пин+инверсия+fold),
       test_capture_live.py (data_dependent: допущен ЗаяФакт, Коррект запрещён),
       test_capture_mass_fine.py + test_operator_sheets_acceptance.py (докстринги/кортежи),
       test_unknown_group_codes.py (сломанная строка -> Коррект).
СДЕЛАНО:
  REQ-1 CAPTURE_SOURCES = 8, пин литералом, мутация красная (3 теста).
  REQ-2 fold пропускает ЗаяФакт в summary; skipped_sources без ЗаяФакт; Коррект скипается как прежде.
  REQ-3 контракт §4.3 обновлён (+ :75, :150).
  REQ-4 канон 1079/0/1 + 52 (+2), новых скипов нет; mypy/ruff — без новых замечаний
       (30 унаследованных mypy в тестах — кандидаты в backlog).
  REQ-5 (живой шаг, план-контуром, ПОСЛЕ гейтов): тест-публикация capture --grain summary --publish
       с ЗаяФакт = приёмка F19 соседей; компараторы: строк ЗаяФакт ≈ 200-300/батч, unknown_group_codes
       без новых, тройная сверка по их §19. БЛОКЕР: реплика Склады.НаправлениеБизнеса
       (инцидент 19.11 ~12:20-13:09, НБ NULL у 25 872) — каналы заявок строятся от НБ; запуск только
       после контроля реплики живым замером. Статус деплоя приёма соседей — у владельца.
ЧИСЛА: канон 1077 -> 1079 (+2); данные: +ЗаяФакт в summary ≈ 200-300 строк/батч
       (замер 19.11: 2 689 заявок / 65 726 строк ТЧ / 166 173 шт за месяц).
ГЕЙТЫ: verify (трасса REQ->код->проверка; канон уже на SHA — точечные + мутации + collect) +
       review (tmp/151-diff.patch) -> docs/gates/151-{verify,review}.md. FAIL -> одна волна ->
       перезапуск; предел три. PASS -> снятие маркера, push; REQ-5 — отдельным живым шагом
       (без него окно не считается доведённым до приёмки F19).
```
