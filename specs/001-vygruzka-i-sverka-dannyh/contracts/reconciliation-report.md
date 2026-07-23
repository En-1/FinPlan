# Контракт: отчёт о сверке (data-quality гейт, принцип V конституции)

Обязательный, воспроизводимый артефакт каждого прогона (FR-007). Формат хранения — деталь реализации;
структура ниже — обязательный минимум.

## Заголовок отчёта

- `run_id`, `run_timestamp`
- `period_params` — использованные даты периода
- `resolved_guid_params_version` — версия `params.md`, применённая в прогоне
- `overall_status` — `passed` (все разделы `matched`) | `passed_with_documented_diffs` |
  `partial_coverage` (есть раздел `not_covered`)

## Строки отчёта (по одной на раздел сверки)

| Поле | Тип | Описание |
|---|---|---|
| `section` | enum | `plans` \| `requests` \| `balances_requests` \| `balances_plans` \| `contractor_warehouse_resolution` |
| `filter_description` | string | Какие фильтры/период применялись (для трассируемости «экран == 1С»). |
| `row_count_extracted` | int | Число строк в выгрузке. |
| `row_count_source` | int | Агрегат из 1С/mcp-БД по тем же фильтрам. |
| `qty_pcs_extracted` / `qty_pcs_source` | numeric | Контрольная сумма `КоличествоШт`. |
| `qty_extracted` / `qty_source` | numeric | Контрольная сумма `Количество`. |
| `tolerance` | numeric | Применённый допуск округления (см. `research.md` §4). |
| `status` | enum | `matched` \| `diff_documented` \| `not_covered` |
| `comment` | string | Обязателен при `diff_documented`/`not_covered` (например: «сверка неполна — GUID `@Свойство` не подтверждён»). |

## Инварианты (FR-008, SC-002, SC-004)

- `status = not_covered` **обязателен** для любого раздела, зависящего от параметра, помеченного ❌ в
  `params.md` (`@Свойство`, `@СвойствоДМ`, `@ВидУстан`, `ОсновнойМеталл`, `СостояниеПлана`) — до их
  подтверждения владельцем.
- `status = matched` допустим только если `ABS(extracted − source) <= tolerance` **и** нет
  непокрытых зависимостей по этому разделу.
- Отчёт не может иметь `overall_status = passed`, если хотя бы одна строка имеет `status = not_covered`
  — в этом случае `overall_status = partial_coverage` (неполнота видна на уровне заголовка, не только
  построчно).
