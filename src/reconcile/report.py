"""Сборка итогового отчёта о сверке — US3, FR-007, contracts/reconciliation-report.md."""

from __future__ import annotations

import logging

from src.models.reconciliation_report import ReconciliationReport, ReconciliationSection
from src.models.run_metadata import RunMetadata
from src.reconcile.coverage import apply_coverage

logger = logging.getLogger("finplan")


def build_report(
    run_metadata: RunMetadata, sections: list[ReconciliationSection]
) -> ReconciliationReport:
    covered_sections = [apply_coverage(s) for s in sections]
    report = ReconciliationReport(run_metadata=run_metadata, sections=covered_sections)

    logger.info(
        "Отчёт о сверке: overall_status=%s, разделов=%d (not_covered=%d, diff_documented=%d, matched=%d)",
        report.overall_status,
        len(covered_sections),
        sum(1 for s in covered_sections if s.status == "not_covered"),
        sum(1 for s in covered_sections if s.status == "diff_documented"),
        sum(1 for s in covered_sections if s.status == "matched"),
    )
    return report
