"""`to_summary_rows` переносит `mass_fine_g` — окно 110, Э1-Б. Найдено на `/speckit-review` (2026-09-24):

`mass_fine_g` — ОБЩЕЕ поле (десятое, `publisher._SHARED_COLUMN_COUNT`), не detail-only измерение
(`request_*`…`plan_type_name`) — свёртка `detail → summary` обязана его переносить/суммировать, а не
молча оставлять на дефолте `Decimal(0)` (`CaptureRow.mass_fine_g`).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.capture.model import CaptureRow
from src.transform.report_from_capture import to_summary_rows


def _row(mass_fine_g: str, **over) -> CaptureRow:
    base = dict(
        period=date(2026, 8, 1), channel="Остатки ОСП", analytic_group_code="00002",
        analytic_group_name="Массовка", source_code="ФактПлан", contract_type_d=False,
        use_flag=True, qty_pcs=Decimal("5.000"), mass_g=Decimal("7.250"),
        mass_fine_g=Decimal(mass_fine_g),
    )
    base.update(over)
    return CaptureRow(**base)


def test_summary_grain_is_identity_including_mass_fine_g() -> None:
    rows = [_row("4.241")]
    assert to_summary_rows(rows, "summary") == rows


def test_detail_grain_carries_mass_fine_g_for_single_row() -> None:
    rows = [_row("4.241", request_ref=b"\x11" * 16)]
    result = to_summary_rows(rows, "detail")
    assert len(result) == 1
    assert result[0].mass_fine_g == Decimal("4.241")


def test_detail_grain_sums_mass_fine_g_on_merge() -> None:
    """Две detail-строки с одним summary-ключом сливаются — mass_fine_g обязана суммироваться, не
    теряться (было бы Decimal(0) до фикса — тихий дефолт)."""
    rows = [
        _row("4.241", request_ref=b"\x11" * 16),
        _row("2.925", request_ref=b"\x22" * 16, mass_g=Decimal("5.000"), qty_pcs=Decimal("3.000")),
    ]
    result = to_summary_rows(rows, "detail")
    assert len(result) == 1
    assert result[0].mass_fine_g == Decimal("4.241") + Decimal("2.925")
    assert result[0].mass_g == Decimal("7.250") + Decimal("5.000")


def test_detail_grain_drops_rows_not_going_to_report_including_their_mass_fine() -> None:
    rows = [_row("9.999", use_flag=False, request_ref=b"\x33" * 16)]
    assert to_summary_rows(rows, "detail") == []
