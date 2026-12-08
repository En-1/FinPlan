# Мутационное зондирование — окно 158, T013 (принцип X конституции)

**Код**: 7ba8cf1 (T001–T012). **Критерий приёмки** — список зондов из tasks.md T013: каждый зонд
обязан быть красным. Живая БД не участвует: все зонды — по исходнику + юнит-тесты.

**Метод**: якорная замена в исходнике (байтово точная, CRLF сохранён) → прогон точечных тестов →
восстановление исходных байтов. Перед мутациями — санити-прогон всех целевых наборов зелёный
(`test_cli_readiness_wiring.py` 14 passed, `test_readiness_bundle.py` 17 passed,
`test_scheduled_capture.py` 52 passed). Драйвер и сырой отчёт — `tmp/ab/mutation_driver.py`,
`tmp/ab/mutation_driver_report.txt` (не коммитятся, tmp); после последнего зонда дерево
восстановлено байтово идентично (assert драйвера + `git status` чист).

## Зонды

| ID | Класс | Мутация (файл) | Поймали | Итог |
|---|---|---|---|---|
| S1 | **симметричная ×3** (команды) | три команды передают `None` вместо `readiness_path` в `resolve_readiness` (`src/cli.py`, якорь встречен ровно 3 раза) | `test_command_wires_the_bundle_flag_into_resolve_readiness` ×3 параметра (все три команды) | КРАСНЫЙ |
| S2 | **симметричная ×3** (argv-билдеры) | ни один из трёх билдеров не дописывает `--readiness` сабпроцессу (`src/capture/scheduled.py`, 3 вхождения) | `test_capture_argv_flags_carry_readiness_bundle_symmetrically` (внутренний цикл по трём билдерам) | КРАСНЫЙ |
| A1 | асимметричная (`resolve_readiness`) | `decision.freshness` → `()` в возврате бандл-ветки (`src/capture/service.py`) | `test_bundle_replaces_the_probes_and_pins_the_slice` | КРАСНЫЙ |
| A2 | асимметричная (`resolve_readiness`) | период-гейт FR-019 снят: `bundle_period_guard(...)` → `pass` (`src/capture/service.py`) | `test_bundle_older_than_the_requested_period_is_stale` | КРАСНЫЙ |
| A3 | **симметричная ×3** (FAILED-блок команд) | `raise CaptureRejected(readiness)` снят во всех трёх командах (`src/cli.py`, 3 вхождения) | `test_command_still_rejects_a_failed_verdict_after_resolve_readiness` ×3 параметра | КРАСНЫЙ |
| A4 | точечная (поезд) | `return EXIT_READINESS_FAILED` → `pass`: FAILED-вердикт поезда не останавливает зерна (`src/capture/scheduled.py`) | `test_failed_train_verdict_blocks_all_three_grains` | КРАСНЫЙ |
| RT1 | round-trip бандла | факты проверок (`stability`/`propagation`/`thresholds`) уронены из JSON вердикта: `**{c.name: asdict(c) …}` → `**{}` (`src/capture/readiness_bundle.py`) | 5 тестов: round-trip ×2 (параметры), форма JSON, save→load, legacy-чтение | КРАСНЫЙ |
| RT2 | round-trip бандла | `timeliness` уронен (всегда `None`) в `readiness_to_json` | 2 теста: round-trip (timeliness-object), save→load-форма | КРАСНЫЙ |
| RT3 | round-trip бандла | `as_of` подменён `measured_at` в `decision_to_json` | 3 теста: round-trip решения, форма JSON, save→load | КРАСНЫЙ |
| C1 | поезд | второй вызов `check_readiness` (дубль вызова после первого) | `test_train_computes_readiness_exactly_once` | КРАСНЫЙ |
| C2 | поезд | бандл не пишется: `save_bundle(...)` → путь без записи | `test_train_passes_the_bundle_to_every_grain` | КРАСНЫЙ |
| C3 | поезд | `recorded_at` снова один момент: `step_now()` возвращает якорь `now` | 2 теста: момент своей записи ×3 зерён, момент после сабпроцесса отказа | КРАСНЫЙ |

**Итог: 12 зондов — 12 красных, выживших мутаций нет.**

## Что показала симметрия (R8, принцип X)

- Логика «принять бандл вместо проб» существует в **трёх копиях** дважды: вызов `resolve_readiness`
  с флагом в трёх командах (S1) и дописывание `--readiness` в трёх argv-билдерах (S2). Обе
  симметричные мутации, внесённые **одинаково во все три копии сразу**, краснеют во всех трёх
  проверках — гейт существует. Асимметричный вариант (мутация в одну копию) краснел бы по
  построению и гейтом не считается — поэтому зонды ×3 вносились только симметрично.
- FAILED-блокировка — тоже три копии в командах (A3, симметрично ×3) плюс отдельная логика поезда
  (A4, точечно). Зонд задачи «FAILED не блокирует» отнесён в tasks.md к группе `resolve_readiness`,
  но по реализации (T004) блокировка в `resolve_readiness` не поднимается — её выполняют команды;
  поэтому зонд выполнен по фактическому месту логики: команды ×3 + поезд.
- Единственная копия ветвления «бандл/пробы/период-гейт» — `resolve_readiness` (A1, A2): каждая
  асимметричная мутация ловится одним точечным тестом без БД.
- Сериализация бандла (RT1–RT3) краснеет не только round-trip'ом, но и тестами формы/legacy-чтения
  — урон поля не «прячется» ни в бандле, ни в `meta.json` (та же форма, T002).

## Условия воспроизведения

Windows-станция, `.venv\Scripts\pytest.exe`; каждый зонд — точечный набор из перечисленных тестов
(`-q --tb=no`); полный канон набора кода — см. T014 (`-m "not data_depend" -n auto`). Логи
драйвера: `tmp/ab/mutation_driver_report.txt`.
