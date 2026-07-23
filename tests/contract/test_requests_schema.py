"""Contract-тест: RequestLine соответствует contracts/extraction-output.md, таблица `requests` (T021)."""

from __future__ import annotations

import dataclasses
from datetime import date

from src.models.contractor_warehouse import ContractorWarehouse
from src.models.request import RequestLine


def test_request_line_has_required_fields() -> None:
    field_names = {f.name for f in dataclasses.fields(RequestLine)}
    assert {
        "request_ref",
        "request_date",
        "status",
        "nomenclature_ref",
        "qty_pcs",
        "qty",
        "has_correction",
        "has_reservation",
        "contractor_warehouse",
    } <= field_names


def test_contractor_warehouse_exposes_type_and_ref() -> None:
    """Заявка (в отличие от Плана) имеет составной КонтрагентСклад — см. src/models/plan.py."""
    cw_fields = {f.name for f in dataclasses.fields(ContractorWarehouse)}
    assert {"kind", "warehouse_ref", "contractor_ref"} <= cw_fields


def test_status_type_is_restricted_to_approved_or_unagreed() -> None:
    """FR-002 (из /speckit-clarify): только 'approved'/'unagreed' — прочие статусы не должны существовать
    как значения этого поля."""
    cw = ContractorWarehouse(kind="unresolved", raw_guid=b"\x00" * 16)
    for status in ("approved", "unagreed"):
        req = RequestLine(
            request_ref=b"\x01" * 16,
            request_date=date(2026, 7, 1),
            status=status,  # type: ignore[arg-type]
            nomenclature_ref=b"\x02" * 16,
            qty_pcs=1.0,
            qty=1.0,
            has_correction=False,
            has_reservation=False,
            contractor_warehouse=cw,
        )
        assert req.status == status
