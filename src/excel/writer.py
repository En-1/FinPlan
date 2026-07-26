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

from src.transform.report import COLUMNS, ReportRow

logger = logging.getLogger("finplan")


def write_report_xlsx(rows: list[ReportRow], output_dir: str, run_id: str, period: date) -> str:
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

    wb.save(path)
    logger.info("Excel-отчёт сохранён: %s (строк=%d)", path, len(rows))
    return path
