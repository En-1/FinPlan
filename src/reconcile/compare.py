"""Сравнение выгрузки с источником — сверка (US3, FR-006, research.md §4).

Допуск на округление — не смысловое искажение, а точность представления numeric-полей 1С:Рарус BI
(`Количество` numeric(15,3), `КоличествоШт` numeric(15,0) — целое, допуск 0).
"""

from __future__ import annotations

from src.models.reconciliation_report import ReconciliationSection, SectionName, SectionStatus

QTY_PCS_TOLERANCE = 0.0  # КоличествоШт — целое (numeric(15,0))
QTY_TOLERANCE = 0.001  # Количество — numeric(15,3)


def compare_section(
    *,
    section: SectionName,
    filter_description: str,
    row_count_extracted: int,
    row_count_source: int,
    qty_pcs_extracted: float,
    qty_pcs_source: float,
    qty_extracted: float,
    qty_source: float,
    documented_reason: str = "",
) -> ReconciliationSection:
    """Построить строку отчёта о сверке для одного раздела (contracts/reconciliation-report.md).

    `tolerance` в строке — максимум из применённых допусков (qty доминирует, т.к. qty_pcs строже).
    """
    rows_match = row_count_extracted == row_count_source
    qty_pcs_match = abs(qty_pcs_extracted - qty_pcs_source) <= QTY_PCS_TOLERANCE
    qty_match = abs(qty_extracted - qty_source) <= QTY_TOLERANCE

    matched = rows_match and qty_pcs_match and qty_match
    status: SectionStatus = "matched" if matched else "diff_documented"
    comment = documented_reason
    if not matched and not comment:
        comment = (
            f"Расхождение: строки {row_count_extracted} vs {row_count_source}, "
            f"КоличествоШт {qty_pcs_extracted} vs {qty_pcs_source}, "
            f"Количество {qty_extracted} vs {qty_source}"
        )

    return ReconciliationSection(
        section=section,
        filter_description=filter_description,
        row_count_extracted=row_count_extracted,
        row_count_source=row_count_source,
        qty_pcs_extracted=qty_pcs_extracted,
        qty_pcs_source=qty_pcs_source,
        qty_extracted=qty_extracted,
        qty_source=qty_source,
        tolerance=QTY_TOLERANCE,
        status=status,
        comment=comment,
    )
