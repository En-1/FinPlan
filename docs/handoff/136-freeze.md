# Заморозка окна `136` (М-НС) — применение резолва «Не согласован»

Мандат: строка роадмапа М-НС ([docs/roadmap.md:109](../roadmap.md)) + бриф
[docs/handoff/136-task-spec.md](136-task-spec.md). Гейт: **review** (запускает планировщик по
отчёту окна).

```text
БАЗА: 62669bc (135 verify круг 2 PASS — канон 1007/0/1)
ФАЗА: реализация, завершена; гейт review — следующий шаг
SHA: 646f819 (диапазон инкремента 62669bc..646f819)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto -q -> 1011 passed / 0 failed / 1 skipped
  SKIP: тот же единственный, что на входе окна (test_ci_config.py::test_run_batch_script_fails_
        before_the_run_on_empty_credentials — WSL-лаунчер без дистрибутива на Windows-станции,
        на Linux CI зелёный); новых скипов нет.
  DESELECTED: 52 (--collect-only -q: 1012/1064, 52 deselected). На входе тоже 52 (сверено на
        worktree 62669bc: 1008/1060) — бриф называл «~49» по числу ДО окна 135 (+3 data_dependent
        ФЗ-теста test_balances_fd.py в 135, см. заморозку 135). Окно 136 data_dependent не добавляло.
СОСТАВ ЧИСЛА: было 1007 + 4 новых (tests/unit/test_requests_status_resolution.py: оба GUID в
        параметрах запроса IN (?, ?) / отсутствие warning / covered requests через apply_coverage
        с идентичностью объекта / пустой pending-набор) = 1011. Ослаблений нет: прежнего
        not_covered-теста не существовало (пометка жила в поведении, не в тестах) — добавлен
        позитивный covered-тест. Существующие тесты не правились и не удалялись.
  ДОП. ПРОВЕРКИ: ruff check src tests -> All checks passed; mypy --strict src -> Success, 84 файла.
СОСТАВ КОММИТА (646f819): src/config/resolved_params.py (+1: STATUS_NOT_APPROVED) ·
        src/config/pending_params.py (−8/+3: запись и комментарий сняты, набор пуст, история) ·
        src/extract/requests.py (IN (?, ?), импорт, −warning, −комментарий, докстринги) ·
        src/reconcile/coverage.py (requests: (), история в докстринге) ·
        docs/calc-assumptions.md (счётчик 344=205/130/9; B1–B9/П6, Э1/П8, Сверка/П5) ·
        tests/unit/test_requests_status_resolution.py (+85, новый) ·
        docs/handoff/136-task-spec.md · .specify/task-spec.active (маркер guard-src)
СДЕЛАНО: весь мандат — резолв 06.11 применён: GUID 0xa167…51ca = STATUS_NOT_APPROVED в
        resolved_params.py; REQUESTS_QUERY IN (?, ?) с параметрами
        (STATUS_APPROVED, STATUS_NOT_APPROVED, date1); pending-маркер и warning сняты;
        SECTION_DEPENDENCIES["requests"] = (); реестр допущений закрыт по факту (3 строки,
        счётчик пересчитан скриптом и сверен: 344 = 205/130/9); замер масштаба (планировщик,
        BI 10.11, read-only): «Не согласован» 2 768 заявок / 190 699 строк; «Утвержден»
        1 851 726 / 18 219 070; доля новых строк ≈ 1,05 % — население US-выгрузки растёт,
        расчётные числа не меняются.
НЕ СДЕЛАНО: живой прогон выгрузки — вне мандата (граница в task-spec).
ОТЛОЖЕНО: нет.
ОТКРЫТО (вне мандата, решение за планировщиком): источник сверки cli.py:_reconcile_requests
        остаётся на одном статусе (r.Статус = ? в CTE и основном WHERE, «несогласована не
        резолвлена» в filter_description): после снятия not_covered раздел requests на живых
        данных получит дифференциал ~190,7 тыс. строк выгрузки против источника (diff_documented).
        Симметричная правка IN (?, ?) + 2 параметра в двух местах — кандидат в волну этого окна
        или отдельную строку; в мандат из 5 файлов не входила.
ДАЛЬШЕ: планировщик запускает гейт review (диф 62669bc..646f819); push — после гейта.
ГРАБЛИ: (1) файлы проекта смешивают CRLF/LF — многострочные правки только скриптом с выбором
        EOL по якорю; (2) полный самотест идёт в живую BI через .env — 35 мин, таймаут shell
        900 с не хватает; (3) deselected «49» в брифах-источниках — число до окна 135.
```
