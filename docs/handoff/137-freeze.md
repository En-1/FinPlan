# Заморозка окна 137 — FR-032w: ось ожидания батча для UPSERT-агрегатов

По шаблону `templates/handoff-template.md`. Вход гейта **review** (маршрут task-spec, предмет —
код без влияния на числа расчёта). Мандат: `docs/handoff/137-task-spec.md`.

```text
БАЗА: 49b28d288e521d0c86f7241a51dadbba9adff377 (голова main на старте окна; первым коммитом окна
      ушёл мандат ee50d4e — task-spec + маркер маршрута)
ФАЗА: реализация, завершена
SHA: 797a5e0ac080fb7dc6fe58d39bfb4707208c2bb0 (инкремент; диапазон дифа гейта — 49b28d2..797a5e0,
     диф выгружен файлом tmp/137-diff.patch)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto --durations=20 -> 1015 passed / 1 skipped
  SKIP: tests/unit/test_ci_config.py:237 «bash недоступен» — станционный (зависит от машины
        прогона), тот же, что в каноне входа; если skip стало больше — смотреть станцию, не код
СОСТАВ ЧИСЛА: 1012 базы (вход окна) + 3 фикстуры = 1015; deselected 52 (collect-only после правки:
              1016 collected / 1068, было 1013/1065 — рост ровно на 3 фикстуры)
СОСТАВ КОММИТА: src/capture/readiness.py · src/capture/scheduled.py ·
                tests/unit/test_readiness.py · tests/unit/test_scheduled_capture.py
СДЕЛАНО:
  REQ-1 — take_probe (readiness.py): ось пробы выбирает класс источника из реестра —
          upsert_aggregate меряется касанием COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted)
          (единая копия touch_expression из src/db/cutoff.py, принцип X), фильтр окна и MAX —
          одной осью; снимки и инкрементальные — как раньше, по AdmInserted
  REQ-2 — докстринги wait_for_batch_arrival (scheduled.py), Probe и take_probe: почему оси
          различаются (снимок = вставка, upsert-агрегат = касание), симметрия с as_of
          (watermark = last_touch or vintage, src/db/freshness.py)
  REQ-3 — фикстуры: (а) upsert-агрегат vintage=вчера + last_touch=сегодня → «батч пришёл»
          (реальный take_probe внутри wait_for_batch_arrival, probes=2 — снимок вставился между
          пробами, upsert ни разу не был pending); (б) снимок vintage=вчера → ждёт,
          pending = ровно снимки, upsert с живым касанием в pending не попадают;
          (в) прямая проверка осей SQL: upsert-запрос содержит COALESCE-предикат, снимковый —
          AdmInserted >= ?
НЕ СДЕЛАНО: ничего по мандату
ОТЛОЖЕНО: —
ОТКРЫТО: —
ДАЛЬШЕ: гейт review (планировщик) по дифу 49b28d2..797a5e0; при PASS — свёртка строки FR-032w в
         docs/roadmap.md до одной строки со ссылкой на вердикт, снятие маркера
         .specify/task-spec.active, commit+push одной командой; первый поезд 17.11 даёт батч 39+
         и закрывает пост-контроль G
ГРАБЛИ: правка инструментом edit не матчит многострочный before на CRLF-файлах — readiness.py
        правился python-скриптом tmp/137_patch.py (якоря проверяются на ровно одно вхождение);
        полный прогон на станции 33–48 мин (не ~21), таймаут shell 3600 с хватает
```

## Контекст для гейта

- Диагноз и мандат правки: `docs/analysis-fr032-upsert-wait-2026-11.md` (симптом: поезд 10.11 не
  создал батч 39 — `ТоварыНаСкладах2.Итоги` «мертва» только по оси вставки).
- Числа расчёта не меняются: правка допуска (оси ожидания), данные и формулы не тронуты.
- Поведение `stability_probe` для upsert-агрегатов меняется вместе с осью пробы — это осознанное
  следствие той же правки: по вставке проба стабильности не видела переписывание на месте (счётчики
  окна были нулём навсегда), по касанию видят записи загрузчика. Числа расчёта это не затрагивает.
