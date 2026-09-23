"""Вывод листа-источника оператора в `.xlsx` — окно 110, Э1-Б, FR-001, FR-014.

Отдельный писатель от `src/excel/writer.py` (отчёт этапа 2) — тот НЕ трогается (FR-014): лист-источник
встаёт рядом, а не заменяет инструмент сверки «== 1С». Имена колонок — посимвольно как в рабочем файле
оператора (docs/contracts/operator-sheets-v1.md), `Монтировка` всегда пуста (в источниках величины для
неё нет).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from openpyxl import Workbook  # type: ignore[import-untyped]

from src.transform.operator_sheets import OperatorSheetRow

logger = logging.getLogger("finplan")

#: Порядок и имена колонок — контракт docs/contracts/operator-sheets-v1.md, посимвольно как в файле
#: оператора. `Масса в чистоте` — восьмая, в конец (решение владельца 2026-09-23, spec.md FR-001).
COLUMNS = ["Поле2", "Группа", "Поле1", "Период", "Масса", "Монтировка", "Металл", "Масса в чистоте"]


def write_operator_sheet_xlsx(rows: list[OperatorSheetRow], output_dir: str, run_id: str) -> str:
    """Записать лист-источник в `<output_dir>/listy_istochniki_<run_id>.xlsx`. Вернуть путь к файлу."""
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    filename = f"listy_istochniki_{run_id[:8]}.xlsx"
    path = os.path.join(output_dir, filename)

    wb = Workbook()
    ws = wb.active
    ws.title = "Лист1"
    ws.append(COLUMNS)
    for r in rows:
        ws.append([
            r.channel, r.group_name, r.block, r.period,
            float(r.mass_g), None, r.metal, float(r.mass_fine_g),
        ])

    # Масса/масса в чистоте — 3 знака (та же точность, что у существующего отчёта, Assumptions spec.md).
    for col in (5, 8):
        for row_cells in ws.iter_rows(min_row=2, min_col=col, max_col=col):
            row_cells[0].number_format = "0.000"
    for row_cells in ws.iter_rows(min_row=2, min_col=4, max_col=4):
        row_cells[0].number_format = "DD.MM.YYYY"

    wb.save(path)
    logger.info("Лист-источник сохранён: %s (строк=%d)", path, len(rows))
    return path
