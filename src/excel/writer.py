"""Вывод итоговой таблицы отчёта по запуску в .xlsx (openpyxl) — US4, contracts/report-output.md.

Один лист, первая строка — заголовки, далее по строке на позицию запуска (Биром=1). Пустой набор →
валидный файл с одними заголовками (не ошибка). Числа: КоличествоШт целое, масса/резерв 3 знака.
"""

from __future__ import annotations

import logging
import os
from datetime import date
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook  # type: ignore[import-untyped]
from openpyxl.styles import Font  # type: ignore[import-untyped]

from src.models.run_metadata import RunMetadata
from src.reconcile.freshness_report import humanize_lag
from src.transform.report import COLUMNS, ReportRow

logger = logging.getLogger("finplan")


_LATEST_MARK = (
    "НЕСОГЛАСОВАННЫЙ СРЕЗ — только для диагностики, не использовать для планирования"
)


def _write_metadata_sheet(wb: Workbook, run_metadata: RunMetadata) -> None:
    """Лист «Метаданные»: as_of, политика, ограничивающие таблицы, свежесть источников (FR-017)."""
    d = run_metadata.as_of_decision
    ws = wb.create_sheet("Метаданные")
    if d is not None and d.policy == "latest":
        ws.append([_LATEST_MARK])
        ws["A1"].font = Font(bold=True, color="FFC00000")
    ws.append(["run_id", run_metadata.run_id])
    ws.append(["Результат валиден", "да" if run_metadata.result_valid else "НЕТ (свежесть изменилась)"])
    # Строка обязательна и когда проверка выполнена, и когда нет: иначе читатель .xlsx не может
    # отличить «тождество сошлось» от «тождество не считалось» (найдено на гейте verifier).
    ws.append([
        "Тождество баланса",
        "проверено (база блока + публикуемое население)"
        if run_metadata.invariant_checked
        else "НЕ ПРОВЕРЯЛОСЬ: " + (run_metadata.invariant_skip_reason or "причина не указана"),
    ])
    if not run_metadata.invariant_checked:
        ws[f"A{ws.max_row}"].font = Font(bold=True, color="FFC00000")
    if d is None:
        ws.append(["as_of", "не вычислялся"])
        return
    ws.append(["as_of", d.as_of.strftime("%Y-%m-%d %H:%M:%S") if d.as_of else "не применён (latest)"])
    ws.append(["Политика as_of", d.policy])
    ws.append(["Источник as_of", d.source])
    ws.append(["Замер выполнен", d.measured_at.strftime("%Y-%m-%d %H:%M:%S")])
    ws.append(["Отставание as_of", humanize_lag(d.lag_seconds)])
    ws.append(["as_of задали", ", ".join(d.limiting_tables) or "—"])
    ws.append([
        "Остаточный разрыв",
        f"{len(d.residual_gaps)} источник(ов), максимум {humanize_lag(d.max_gap_seconds)}"
        if d.residual_gaps
        else "нет — все источники не старше as_of",
    ])
    for w in d.warnings:
        ws.append(["Предупреждение", w])
    ws.append([])
    ws.append([
        "Свежесть источников", "вид", "класс загрузки", "свежесть", "изменена",
        "отставание", "разрыв к as_of", "в as_of",
    ])
    for f in d.freshness:
        gap = f.gap_seconds(d.as_of)
        ws.append([
            f.table, f.kind, f.load_mode,
            f.vintage.strftime("%Y-%m-%d %H:%M:%S") if f.vintage else "нет данных",
            f.last_touch.strftime("%Y-%m-%d %H:%M:%S") if f.last_touch else "—",
            humanize_lag(f.lag_seconds), f"+{humanize_lag(gap)}" if gap else "—",
            "да" if f.in_as_of else "нет",
        ])


def write_report_xlsx(
    rows: list[ReportRow],
    output_dir: str,
    run_id: str,
    period: date,
    run_metadata: RunMetadata | None = None,
) -> str:
    """Записать отчёт в `<output_dir>/otchet_zapusk_<period>_<run_id>.xlsx`. Вернуть путь к файлу."""
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    filename = f"otchet_zapusk_{period.isoformat()}_{run_id[:8]}.xlsx"
    path = os.path.join(output_dir, filename)

    wb = Workbook()
    ws = wb.active
    ws.title = "Запуск"
    ws.append(COLUMNS)
    for r in rows:
        values = r.as_row()
        # Decimal → float для числовых ячеек Excel; даты — как есть.
        ws.append([float(v) if isinstance(v, Decimal) else v for v in values])

    # числовые форматы (КоличествоШт целое; масса[5]/резерв[7] — 3 знака) — колонки 1-индексно
    for row_cells in ws.iter_rows(min_row=2, min_col=4, max_col=4):
        row_cells[0].number_format = "0"
    for col in (5, 7):
        for row_cells in ws.iter_rows(min_row=2, min_col=col, max_col=col):
            row_cells[0].number_format = "0.000"

    if run_metadata is not None:
        _write_metadata_sheet(wb, run_metadata)

    wb.save(path)
    logger.info("Excel-отчёт сохранён: %s (строк=%d)", path, len(rows))
    return path
