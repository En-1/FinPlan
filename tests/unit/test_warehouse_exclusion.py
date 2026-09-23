"""Фильтр склада-отправителя «Ремонт»/«…секц…» — окно 110, Э1-Б. T011 (tasks.md), FR-002.1."""

from __future__ import annotations

import pytest

from src.transform.operator_sheets import is_warehouse_excluded


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Склад переделки размеров (Ремонт)", True),
        ("Секция 3", True),
        ("ремонт", True),          # без учёта регистра
        ("СЕКЦИЯ ГЛАВНАЯ", True),
        (None, False),             # edge case spec.md: неразрешённый склад — не исключается
        ("Розница", False),
        ("Склад упаковки", False),
        ("", False),
    ],
)
def test_is_warehouse_excluded(name: str | None, expected: bool) -> None:
    assert is_warehouse_excluded(name) is expected
