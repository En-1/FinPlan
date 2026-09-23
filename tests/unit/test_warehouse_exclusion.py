"""Фильтр склада-отправителя «емонт»/«секц» — окно 110, Э1-Б. T011 (tasks.md), FR-002.1.

Регистрозависимо буквально (PowerQuery: `Text.Contains(..., "емонт")` без `Comparer.OrdinalIgnoreCase`,
default M — ordinal case-sensitive; уточнено на `/speckit-verify`, 2026-09-24). Подстроки в исходном
запросе — строчными, поэтому «Ремонт»/«ремонт» совпадают (строчное «емонт» после любой первой буквы),
а «Секция» с заглавной «С» — НЕТ (совпадает только строчное «секция»).
"""

from __future__ import annotations

import pytest

from src.transform.operator_sheets import is_warehouse_excluded


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Склад переделки размеров (Ремонт)", True),   # "Ремонт" -> строчное "емонт" совпадает
        ("ремонт", True),                                # целиком строчное — тоже совпадает
        ("секция 3", True),                              # целиком строчное "секц" совпадает
        ("Секция 3", False),                             # заглавная «С» — "секц" (строчное) НЕ найдено
        ("СЕКЦИЯ ГЛАВНАЯ", False),                       # заглавные — "секц" НЕ найдено
        ("РЕМОНТ", False),                               # заглавные — "емонт" (строчное) НЕ найдено
        (None, False),             # edge case spec.md: неразрешённый склад — не исключается
        ("Розница", False),
        ("Склад упаковки", False),
        ("", False),
    ],
)
def test_is_warehouse_excluded(name: str | None, expected: bool) -> None:
    assert is_warehouse_excluded(name) is expected
