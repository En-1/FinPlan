"""Unit-тесты резолвинга составного КонтрагентСклад (tasks.md T014)."""

from __future__ import annotations

import pytest

from src.extract.contractor_warehouse import count_unresolved, resolve_contractor_warehouse

RAW = b"\x01" * 16
WAREHOUSE_REF = b"\x02" * 16
CONTRACTOR_REF = b"\x03" * 16


def test_resolves_to_warehouse() -> None:
    result = resolve_contractor_warehouse(RAW, warehouse_ref=WAREHOUSE_REF, contractor_ref=None)
    assert result.kind == "warehouse"
    assert result.warehouse_ref == WAREHOUSE_REF
    assert result.contractor_ref is None


def test_resolves_to_contractor() -> None:
    result = resolve_contractor_warehouse(RAW, warehouse_ref=None, contractor_ref=CONTRACTOR_REF)
    assert result.kind == "contractor"
    assert result.contractor_ref == CONTRACTOR_REF
    assert result.warehouse_ref is None


def test_unresolved_when_neither_matches() -> None:
    result = resolve_contractor_warehouse(RAW, warehouse_ref=None, contractor_ref=None)
    assert result.kind == "unresolved"
    assert result.raw_guid == RAW
    assert result.warehouse_ref is None
    assert result.contractor_ref is None


def test_raises_when_both_match() -> None:
    """FR-005: пересечение GUID между Склады/Контрагенты — нарушение инварианта, не тихий выбор одного."""
    with pytest.raises(ValueError, match="одновременно"):
        resolve_contractor_warehouse(RAW, warehouse_ref=WAREHOUSE_REF, contractor_ref=CONTRACTOR_REF)


def test_count_unresolved() -> None:
    items = [
        resolve_contractor_warehouse(RAW, WAREHOUSE_REF, None),
        resolve_contractor_warehouse(RAW, None, None),
        resolve_contractor_warehouse(RAW, None, CONTRACTOR_REF),
        resolve_contractor_warehouse(RAW, None, None),
    ]
    assert count_unresolved(items) == 2
