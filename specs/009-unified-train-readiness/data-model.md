# Data Model: Единый readiness на поезд (М2)

Сущности, изменяемые/вводимые фичей. Существующая модель (`ReadinessVerdict`, `CheckResult`,
`AsOfDecision`, `SourceFreshness`, `SourceGap`, журнал) не меняется — фича вводит её перенос между
процессами и одно новое значение статуса журнала.

## 1. Бандл готовности (новая сущность)

Файл JSON, поезд пишет до старта зерён, зерна читают. Внутренний артефакт прогона (переписывается
каждым поездом), не публикуется, не контракт соседей.

```jsonc
{
  "schema": 1,                      // версия формы; несовпадение = явный отказ чтения
  "readiness": {                    // ФОРМА = блок "readiness" meta.json (та же точка правды)
    "overall": "passed",            // вычислимо из checks, кладётся как в meta.json
    "decided_at": "2026-12-10T07:41:14",
    "stability":     { "name": "stability",     "status": "passed", "detail": "...", "facts": { ... } },
    "propagation":   { "name": "propagation",   "status": "passed", "detail": "...", "facts": { ... } },
    "thresholds":    { "name": "thresholds",    "status": "passed", "detail": "...", "facts": { ... } },
    "timeliness":    { "name": "timeliness",    "status": "passed", "detail": "...", "facts": { ... } } | null
  },
  "decision": {
    "policy": "strict",
    "as_of": "2026-12-10T06:00:14",
    "source": "max_non_rollbackable",
    "measured_at": "2026-12-10T07:40:36",
    "limiting_tables": ["ТоварыНаСкладах2.Итоги"],
    "warnings": ["..."],
    "residual_gaps": [
      { "table": "...", "load_mode": "incremental", "gap_seconds": 319, "watermark": "2026-12-10T06:00:14" | null }
    ],
    "freshness": [                    // снимок 44 таблиц — вход гейта отсечки и паспортов источников
      {
        "table": "Документы.План",
        "kind": "fact",
        "vintage": "2026-12-10T06:00:14" | null,
        "measured_at": "2026-12-10T07:40:36",
        "blocks": ["B1"],
        "in_as_of": true,
        "load_mode": "incremental",
        "note": null,
        "last_touch": null
      }
    ]
  }
}
```

Валидация:
- `schema != 1` → отказ «неизвестная форма бандла» (не тихое чтение);
- отсутствие/лишние ключи проверок → отказ при разборе конкретного поля (конвенция
  `_meta_from_json`: расхождение формы падает в точке разбора);
- `blocks`/`limiting_tables`/`warnings` — списки, при чтении — кортежи;
- `watermark` вычислим (`last_touch or vintage`) — в файл не пишется.

Отношения: `readiness` формы `meta.json` (одна точка правды — `readiness_bundle.readiness_to_json`
переиспользуется стором); `decision.freshness` — та же последовательность записей, что возвращает
`check_readiness`.

## 2. Запись журнала поезда (расширение значениями, схема неизменна)

`schema: 1` остаётся. Новое значение статуса: `readiness_failed` — поезд не дошёл до запуска зерён:
отказ вердикта (overall=failed) или исключение готовности. Поля: `recorded_at` — момент отказа
(экстраполяция серверных часов), `reason` — текст причины (список провалившихся проверок / текст
исключения), `capture_exit_code` — 17 (вердикт) либо код исключения (`FinplanRunError.exit_code`,
прочее — 1), `arrival`/`window` — как у прочих записей; `grain`/`as_of`/`meta`-поля — `None`.

`recorded_at` успешных/неудачных записей зерён: фактический момент завершения шага
(серверные часы, экстраполированные от `arrival.server_time_at_end` монотонной длительностью);
монотонно возрастает по шагам (FR-009).

## 3. CLI-опция (новый параметр команд)

`capture` / `capture-balances` / `capture-sales`: `--readiness <path>` — необязательный путь к бандлу.
Семантика: пробы/скан/propagation НЕ выполняются; `as_of`, вердикт и водяные знаки — из бандла;
FAILED-вердикт → прежний отказ готовности (код 17); у `capture` дополнительно `as_of < --date3` →
прежний отказ давности (код 12). Без опции — поведение прежнее (собственный readiness).

## 4. env

`FINPLAN_READINESS_BUNDLE` — путь бандла для поезда (по умолчанию
`out/readiness-bundle.json`); передаётся сабпроцессам флагом, не наследованием.
