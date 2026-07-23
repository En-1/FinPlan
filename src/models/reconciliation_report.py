"""Отчёт о сверке — contracts/reconciliation-report.md, data-model.md → ОтчётОСверке.

Обязательный, отдельный от код-тестов гейт приёмки (конституция, принцип V).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from src.models.run_metadata import RunMetadata

SectionName = Literal[
    "plans",
    "requests",
    "balances_requests",
    "balances_plans",
    "contractor_warehouse_resolution",
]

SectionStatus = Literal["matched", "diff_documented", "not_covered"]
OverallStatus = Literal["passed", "passed_with_documented_diffs", "partial_coverage"]


@dataclass(frozen=True)
class ReconciliationSection:
    section: SectionName
    filter_description: str
    row_count_extracted: int
    row_count_source: int
    qty_pcs_extracted: float
    qty_pcs_source: float
    qty_extracted: float
    qty_source: float
    tolerance: float
    status: SectionStatus
    comment: str = ""

    def __post_init__(self) -> None:
        if self.status != "matched" and not self.comment:
            raise ValueError(
                f"Раздел {self.section!r}: comment обязателен при status={self.status!r} "
                "(contracts/reconciliation-report.md)"
            )


@dataclass(frozen=True)
class ReconciliationReport:
    run_metadata: RunMetadata
    sections: list[ReconciliationSection] = field(default_factory=list)

    @property
    def overall_status(self) -> OverallStatus:
        if any(s.status == "not_covered" for s in self.sections):
            return "partial_coverage"
        if any(s.status == "diff_documented" for s in self.sections):
            return "passed_with_documented_diffs"
        return "passed"
