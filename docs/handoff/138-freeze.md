# Заморозка и передача — окно `138` (task-spec: проба стабильности по as_of-ядру)

> Маршрут task-spec, гейт review. Мандат — `docs/handoff/138-task-spec.md` (в составе коммита
> инкремента). Вход гейта — этот файл на SHA ниже.

```text
БАЗА: 8a5a2b9
ФАЗА: реализация, завершена; гейт review — не запущен в этом окне (см. ДАЛЬШЕ)
SHA: 5d9ff8b (инкремент — 8a5a2b9..5d9ff8b, диф гейту: tmp/138-diff.patch)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto --durations=10 -> 1019 passed / 1 skipped
  SKIP: test_run_batch_script_fails_before_the_run_on_empty_credentials — bash недоступен на
        этой станции (WSL-лаунчер без дистрибутива; условие и число — docs/process/testing-baseline.md)
СОСТАВ ЧИСЛА: было 1015 базы + 4 новых = 1019
  (день: инкрементальные меняются/ядро тихо → ПРОЙДЕНА; не-откатываемая меняется → НЕ пройдена;
   дефолт набора пробы = non_rollbackable_tables; дефолт окна наблюдения 06:00–09:15)
СОСТАВ КОММИТА: src/capture/readiness.py, src/capture/service.py, src/capture/scheduled.py,
                .gitlab-ci.yml, tests/unit/test_readiness.py, tests/unit/test_scheduled_capture.py,
                tests/unit/test_ci_config.py, docs/handoff/138-task-spec.md, .specify/task-spec.active
СДЕЛАНО:
  П1 — дефолтный набор пробы стабильности: _fact_tables() (все 22 фактовые) -> _stability_tables()
       = non_rollbackable_tables() (5 не-откатываемых); комментарий «инкрементальные режутся cutoff,
       срез закрывают не-откатываемые, ночная неполнота ловится ядром + propagation + своевременность»;
       комментарий у точки вызова в check_readiness. wait_for_batch_arrival и propagation/живость
       НЕ тронуты (наборы таблиц прежние).
  Окно наблюдения — scheduled.py: DEFAULT_WINDOW_FROM 08:00 -> 06:00 (09:15 без изменений),
       комментарий переписан на замер поезда 11.11 (early 119 мин при as_of 06:12, часы BI = UTC+3).
  П3-а — .gitlab-ci.yml: run_batch timeout 4h -> 6h + строка-обоснование; других изменений CI нет.
  Тесты: 4 новых (две обязательные фикстуры брифа + дефолт набора + дефолт окна); существующие
       скорректированы под новую семантику: столбец моков TABLE -> ОстаткиЗаявок.Итоги (as_of-ядро),
       SourceGap 'incremental' -> 'snapshot', таймаут-тест CI 4h -> 6h. wait_arrival/propagation
       тесты не правились и зелёные.
  Мутационное зондирование (критерий приёмки: откат каждого поведения красит целевой тест):
       M1 набор пробы -> все фактовые: 2 красных (daytime..., defaults_to_as_of_core);
       M2 окно 6:00 -> 8:00: 1 красный (default_window_follows_the_measured_batch_close);
       M3 таймаут 6h -> 4h: ловится статически тестом test_run_batch_timeout_covers_arrival_probe_and_capture.
  Линт/типы: ruff check src tests — PASS; mypy --strict src — PASS (84 файла, 0 замечаний).
НЕ СДЕЛАНО: живой smoke днём — выполняет планировщик после PASS (у окна нет санкции на запись в прод).
ОТЛОЖЕНО: ничего (should-fix не поступало — гейт не запускался).
ОТКРЫТО: вердикт review не существует — окно завершено до гейта, delegate субагента недоступен
         из фиче-окна (правила субагента запрещают порождать субагентов).
ДАЛЬШЕ: планировщик запускает гейт review (субагент code-reviewer) с дифом tmp/138-diff.patch
        (8a5a2b9..5d9ff8b) и этой заморозкой; вердикт — docs/gates/138-review.md. При PASS:
        строка роадмапа FR-032w+138 сворачивается одной строкой со ссылкой на вердикт, маркер
        .specify/task-spec.active снимается, commit+push одной командой. При FAIL — одна волна
        правок, один перезапуск, предел три прогона.
ГРАБЛИ:
  - edit-инструмент в CRLF-файлах не матчит многострочные якоря: все правки однострочными якорями,
    при блочной замене коммента легко потерять строку (ловится перечитыванием блока после правки).
  - git checkout -- для отмены мутации сносит и НЕЗАКОММИЧЕННУЮ правку окна: мутационное
    зондирование только через Copy-Item бэкап, пока инкремент не закоммичен.
  - полный прогон -n auto на этой станции ~32–42 мин; вывод обязательно в файл, стрим таймаутится.
```

> Замер входа (до правок): collect 1016/1068, deselected 52; полный прогон 1015 passed / 1 skipped —
> канон брифа сходится. После правок: collect 1020/1072, deselected 52; 1019/0/1.
