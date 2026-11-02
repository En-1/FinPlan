# Заморозка окна `121` (E) — наблюдаемость чистоты

Мандат: [task-spec-fineness-observability.md](../task-spec-fineness-observability.md). Гейты: **verify + review**.

```text
БАЗА: 882bec5d8e454aa63c76e09b494dae4f7f9e26c7 (ожидаемый предок 4a5a42c — подтверждён историей)
ФАЗА: реализация, завершена
SHA: 2536db6f7cc9bb37f2a356102e736b4579419887 (диапазон инкремента 882bec5..2536db6)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto -> 906 passed / 0 failed / 1 skipped, 49 deselected (20:28)
  SKIP: тот же единственный, что на входе окна: tests/unit/test_ci_config.py::
  test_run_batch_script_fails_before_the_run_on_empty_credentials — WSL-лаунчер без дистрибутива
  на Windows-станции (разобран окном 120, на Linux CI зелёный); новых скипов нет. Первый рабочий
  прогон дал 1 failed (OSError Bad file descriptor на src/transform/channel.py под xdist) —
  инфраструктурная флуктуация вне diff: тест изолированно зелёный, повтор канонической командой
  на финальном коде зелёный; оба числа из одной команды выше.
СОСТАВ ЧИСЛА: было 894 + 12 новых = 906 — tests/unit/test_mass_fine_observability.py (новый):
  4 INV-5 (честная сумма / подмена → отказ / объявлен-ноль при факте → отказ / legacy-пропуск),
  2 store (раунд-трип восстанавливает; legacy-meta.json без ключей читается без отказа),
  4 db_reader (диагностика с mass_fine_g / legacy-диагностика / итоговая колонка + NULL /
  zero_mass_rows), 2 паспорт (несёт чистоту и счётчик / legacy → null). ruff check src tests —
  чисто; mypy --strict src — 82 файла без ошибок.
СОСТАВ КОММИТА: src/capture/model.py · src/capture/validate.py · src/capture/store.py ·
  src/capture/db_reader.py · src/capture/service.py · tests/unit/test_capture_read_path.py
  (FakeRow + зонд SELECT) · tests/unit/test_mass_fine_observability.py (новый) ·
  docs/calc-assumptions.md · docs/contracts/capture-register-v1.md · .specify/task-spec.active
  (маркер guard-src)
СДЕЛАНО: №2 «sum_mass_fine_g сквозная»: INV-5 проверяет чистоту симметрично строкам/шт/массе
  (маркер mass_fine_declared=False — версии до окна, проверка чистоты пропускается, legacy
  читается без отказа; объявленный ноль проверяется как значение); store пишет sum_mass_fine_g
  в meta.json (у версий до окна ключа нет — повторная запись ретенцией не превращает «не
  объявлена» в «ноль»); db_reader читает capture_batch.checksum_mass_fine_g (колонка в SELECT,
  схема подтверждена describe_table: pos 14, nullable, F8.4 соседа) и mass_fine_g из
  checksums_by_source (publisher кладёт с окна 110); паспорт несёт mass_fine_g по каждому
  источнику (null — legacy) · А3: счётчик zero_mass_rows в CaptureMeta/meta.json/db_reader/
  паспорте, считается по тому же списку massless, что и warning (payload строк не меняется —
  наблюдаемость) · calc-assumptions: п. 2 шапки СНЯТО окном 121; П4/П5/П8 → подтверждено
  (счётчик шапки 186/151 → 189/148); П10 дополнена счётчиком, статус «допущение» сохранён —
  поведение и числа не менялись · контракт capture-register-v1.md §5: только additive — строка
  zero_mass_rows в таблице метаданных + абзац о трёх мерах контрольных сумм и правиле чтения
  legacy-версий.
НЕ СДЕЛАНО: ничего из мандата. Д3 — вне окна (ждёт явного решения владельца); правки расчёта
  чистоты — окно G; publisher.py не тронут (граница мандата): zero_mass_rows в
  source_diagnostics не кладётся — db_reader читает его по .get-конвенции (пока 0), начнёт
  восстанавливаться, когда publisher начнёт слать; fingerprint.py не тронут.
ОТЛОЖЕНО: пусто.
ОТКРЫТО: до гейтов — нет.
ДАЛЬШЕ: гейты 121-verify + 121-review на инкременте 882bec5..2536db6 по стандартному циклу
  (FAIL → одна волна правок → один перезапуск, предел — два прогона); вердикты —
  docs/gates/121-verify.md, docs/gates/121-review.md. После PASS — приёмка владельцем;
  включение расписаний — действие владельца после приёмки этого окна. База для дифа гейтов —
  882bec5..2536db6 (предмет) + коммит этой заморозки.
ГРАБЛИ: (1) Первый вариант «Decimal | None» в Checksum ломал mypy --strict на publisher.py:197
  (sum по Optional) — publisher вне границы мандата; итог: сумма всегда Decimal + отдельный
  маркер mass_fine_declared. (2) Инструмент edit нестабилен на многострочных кириллических
  якорях (смесь CRLF/LF после вставок) — точечные правки src делались одноразовыми python-патчами
  с assert-проверкой единственности вхождения. (3) Колонка checksum_mass_fine_g nullable:
  NULL — «мера не объявлена», НЕ ноль; это различие — предмет трёх тестов файла.
```
