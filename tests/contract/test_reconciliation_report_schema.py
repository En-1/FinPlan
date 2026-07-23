"""Contract-тест: ReconciliationReport соответствует contracts/reconciliation-report.md (tasks.md T030)."""

from __future__ import annotations

from datetime import date

import pytest

from src.models.reconciliation_report import ReconciliationReport, ReconciliationSection
from src.models.run_metadata import PeriodParams, RunMetadata

RUN_METADATA = RunMetadata(
    period_params=PeriodParams(
        date0=date(2024, 1, 1),
        date1=date(2026, 5, 1),
        date2=date(2026, 6, 1),
        date3=date(2026, 7, 1),
        today=date(2026, 7, 21),
        shipping_end1=date(2026, 4, 20),
        shipping_end2=date(2026, 9, 1),
    )
)


def _section(status: str, comment: str = "нужен, т.к. status != matched") -> ReconciliationSection:
    return ReconciliationSection(
        section="plans",
        filter_description="test",
        row_count_extracted=1,
        row_count_source=1,
        qty_pcs_extracted=1.0,
        qty_pcs_source=1.0,
        qty_extracted=1.0,
        qty_source=1.0,
        tolerance=0.001,
        status=status,  # type: ignore[arg-type]
        comment=comment if status != "matched" else "",
    )


def test_comment_required_when_not_matched() -> None:
    with pytest.raises(ValueError, match="comment обязателен"):
        ReconciliationSection(
            section="plans",
            filter_description="test",
            row_count_extracted=1,
            row_count_source=2,
            qty_pcs_extracted=1.0,
            qty_pcs_source=2.0,
            qty_extracted=1.0,
            qty_source=2.0,
            tolerance=0.001,
            status="diff_documented",
            comment="",
        )


def test_overall_status_passed_when_all_matched() -> None:
    report = ReconciliationReport(run_metadata=RUN_METADATA, sections=[_section("matched")])
    assert report.overall_status == "passed"


def test_overall_status_partial_coverage_when_any_not_covered() -> None:
    report = ReconciliationReport(
        run_metadata=RUN_METADATA, sections=[_section("matched"), _section("not_covered")]
    )
    assert report.overall_status == "partial_coverage"


def test_overall_status_passed_with_documented_diffs() -> None:
    report = ReconciliationReport(
        run_metadata=RUN_METADATA, sections=[_section("matched"), _section("diff_documented")]
    )
    assert report.overall_status == "passed_with_documented_diffs"
