# Контракт: отчёт о сверке отчёта по запуску (принцип V, частичный golden-master)

Расширяет отчёт о сверке этапа 1 (`specs/001-*/contracts/reconciliation-report.md`) на срезы этапа 2.
Обязательный артефакт каждого прогона построения отчёта (FR-013, FR-014).

## Заголовок

- `run_id`, `run_timestamp`, `period_params`
- `resolved_guid_params_version` — версия `params.md`
- `overall_status` — `passed` | `passed_with_documented_diffs` | `partial_coverage`
- `known_deltas` — список известных дельт «как реализовано» vs `Выборка.sel` (FR-020; `research.md` §6)

## Строки (по одному срезу)

| Поле | Тип | Описание |
|---|---|---|
| `section` | enum | срез: `src_ФактПлан` \| `src_ФактБрак` \| `src_ЗаяУтв` \| `src_ЗаяФакт` \| `src_ЗаяНеСогл` \| `src_Остатки` \| `src_Коррект` \| `src_ОстатокПланов` \| `report_launch` (итог `Биром=1`) |
| `filter_description` | string | фильтры/период среза (трассируемость «== 1С») |
| `row_count_report` | int | строк в выводе ФинПлана |
| `row_count_source` | int | эталонный агрегат SQL по тем же фильтрам (независимый запрос) |
| `qty_pcs_report` / `qty_pcs_source` | numeric | контрольная сумма `КоличествоШт` |
| `qty_report` / `qty_source` | numeric | контрольная сумма массы |
| `tolerance` | numeric | допуск (`research.md` §3): 0 для штук, 0.001 для массы |
| `status` | enum | `matched` \| `diff_documented` \| `not_covered` |
| `comment` | string | обязателен при `diff_documented`/`not_covered` |

Дополнительно (SC-002): секции по каналу `Поле2` — `qty_pcs_report`/`qty_pcs_source`/`status` на канал
(Розн/Е-ком/Выст/Казахстан/ВЭД/Сетевики+ТМ/Суриков/ОСП). Реализация — `src/reconcile/launch_reconcile.py`
(`sources[]` + `channels[]`).

## Инварианты (FR-013–015, FR-020, SC-002/003/004)

- Сверка охватывает **И `КоличествоШт`, И массу** по источнику (FR-013/FR-014) + распределение по каналу (SC-002).
- `status = matched` только если `ABS(Δшт) <= 0` **И** `ABS(Δмасса) <= 0.001` **и** источник не в списке
  BI-зазоров/`not_covered`. Иначе `diff_documented` с указанием Δ (обычно — дрейф снимка; точное «== 1С»
  проверяется на отсечке снимка и `formula-verifier`).
- `status = not_covered` — для `Перезаказ` (блок `.sel` не перенесён). **Пересмотрено 2026-07-24:**
  `src_ЗаяНеСогл` и `#ФаактДатаПлан` больше НЕ `not_covered` (производятся — Clarifications spec).
- `status = diff_documented` (постоянно) для `Остатки`/`ОстаткиНепр`/`ОстатокПланов` — BI-семантика (research §10).
- `overall_status = partial_coverage`, если есть хотя бы один `not_covered`.
- `overall_status = passed` невозможен при наличии хотя бы одного `not_covered` → `partial_coverage`.
- Эталон (`*_source`) — **1С-golden** (`golden_baseline.json`, снят прогоном `ВыборкаЭталон.sel` в самой
  1С). Это независимый и авторитетный источник (другая СУБД/движок, чем наш Python+T-SQL), поэтому сверка
  не тавтологична. (Уровень-1 «независимый live-SQL по каждому блоку» — опциональное усиление на будущее.)
- Полный golden-master (прогон `ВыборкаЭталон.sel`/`Выборка_эталон_этап2.sql` в SSMS) — операторский шаг
  приёмки, сверяется построчно с итоговой таблицей; расхождение сверх допуска блокирует MR
  (`formula-verifier`, opus). Точное «== 1С» демонстрируется на отсечке снимка (B1 == 806 901).
