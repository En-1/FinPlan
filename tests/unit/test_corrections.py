"""Unit-тест применения корректировок заявок (tasks.md T023).

Проверяет: несколько последовательных корректировок в источнике уже агрегированы SQL-запросом
(SUM+GROUP BY) в одну актуальную сумму — apply_corrections лишь заменяет qty/qty_pcs заявки на этот
агрегат, не складывая с исходной строкой (spec.md Edge Case: «актуальное состояние, не промежуточные»).
"""

from __future__ import annotations

from datetime import date

from src.extract.corrections import CorrectionTotal, apply_corrections
from src.models.contractor_warehouse import ContractorWarehouse
from src.models.request import RequestLine

CW = ContractorWarehouse(kind="warehouse", raw_guid=b"\x00" * 16, warehouse_ref=b"\x01" * 16)


def _request(request_ref: bytes, nomenclature_ref: bytes, qty: float) -> RequestLine:
    return RequestLine(
        request_ref=request_ref,
        request_date=date(2026, 7, 1),
        status="approved",
        nomenclature_ref=nomenclature_ref,
        qty_pcs=qty,
        qty=qty,
        has_correction=False,
        has_reservation=False,
        contractor_warehouse=CW,
    )


def test_correction_replaces_quantity_not_adds() -> None:
    req = _request(b"\x10" * 16, b"\x20" * 16, qty=5.0)
    correction = CorrectionTotal(
        request_ref=b"\x10" * 16, nomenclature_ref=b"\x20" * 16, qty_pcs=3.0, qty=3.0
    )

    result = apply_corrections([req], [correction])

    assert len(result) == 1
    assert result[0].qty == 3.0  # заменено корректировкой, а не 5.0 + 3.0
    assert result[0].has_correction is True


def test_request_without_correction_is_unchanged() -> None:
    req = _request(b"\x10" * 16, b"\x20" * 16, qty=5.0)

    result = apply_corrections([req], corrections=[])

    assert result == [req]
    assert result[0].has_correction is False
