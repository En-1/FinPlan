"""Unit-тест допуска на округление в сверке (tasks.md T032, research.md §4)."""

from __future__ import annotations

from src.reconcile.compare import compare_section


def test_exact_match_is_matched() -> None:
    section = compare_section(
        section="plans",
        filter_description="test",
        row_count_extracted=10,
        row_count_source=10,
        qty_pcs_extracted=100.0,
        qty_pcs_source=100.0,
        qty_extracted=55.123,
        qty_source=55.123,
    )
    assert section.status == "matched"


def test_within_tolerance_is_matched() -> None:
    section = compare_section(
        section="plans",
        filter_description="test",
        row_count_extracted=10,
        row_count_source=10,
        qty_pcs_extracted=100.0,
        qty_pcs_source=100.0,
        qty_extracted=55.1231,  # расхождение 0.0001 <= допуска 0.001
        qty_source=55.123,
    )
    assert section.status == "matched"


def test_beyond_tolerance_is_diff_documented() -> None:
    section = compare_section(
        section="plans",
        filter_description="test",
        row_count_extracted=10,
        row_count_source=10,
        qty_pcs_extracted=100.0,
        qty_pcs_source=100.0,
        qty_extracted=55.5,  # расхождение 0.377 > допуска 0.001
        qty_source=55.123,
    )
    assert section.status == "diff_documented"
    assert section.comment  # обязателен при diff_documented


def test_row_count_mismatch_is_diff_documented_even_if_qty_matches() -> None:
    section = compare_section(
        section="requests",
        filter_description="test",
        row_count_extracted=9,
        row_count_source=10,
        qty_pcs_extracted=100.0,
        qty_pcs_source=100.0,
        qty_extracted=55.123,
        qty_source=55.123,
    )
    assert section.status == "diff_documented"
