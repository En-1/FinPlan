"""Инварианты баланса — блокирующий assert и построчная диагностика (FR-023, FR-024, FR-024a, SC-008)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.models.errors import InvariantError
from src.reconcile.invariants import BalanceTerms, assert_block_identity, check_identity, row_diagnostics


def _terms(
    *,
    ordered: int = 1000,
    corrected: int = 100,
    assembled: int = 200,
    shipped: int = 50,
    reserve: int = 120,
    placement: int = 300,
    netto: int | None = None,
    key: str | None = None,
) -> BalanceTerms:
    """Согласованный набор: netto по определению = Заказ−Корр−Собрано−Отправлено−резерв−размещение."""
    consistent = ordered - corrected - assembled - shipped - reserve - placement
    return BalanceTerms(
        block="B6",
        ordered=Decimal(ordered), corrected=Decimal(corrected),
        assembled=Decimal(assembled), shipped=Decimal(shipped),
        reserve=Decimal(reserve), placement=Decimal(placement),
        netto=Decimal(consistent if netto is None else netto),
        key=key,
    )


def test_identity_holds_on_consistent_slice() -> None:
    terms = _terms()
    assert check_identity(terms) is None
    assert_block_identity([terms])  # не поднимает


def test_identity_fails_on_artificially_mixed_slice() -> None:
    """SC-008/FR-024: если один член снят на другом as_of, тождество ОБЯЗАНО упасть.

    Смешение имитируется так же, как оно возникает в реальности: `netto` посчитан на более свежем
    моменте (успело добавиться размещение), а остальные члены — на объявленном `as_of`.
    """
    mixed = _terms(netto=_terms().netto.__int__() - 37)
    violation = check_identity(mixed)
    assert violation is not None
    assert violation.delta == Decimal(37)
    assert violation.is_blocking

    with pytest.raises(InvariantError, match="разных as_of"):
        assert_block_identity([mixed])


def test_blocking_error_names_the_block_and_delta() -> None:
    with pytest.raises(InvariantError) as exc:
        assert_block_identity([_terms(netto=0)])
    assert "B6" in str(exc.value)
    assert "Δ=" in str(exc.value)


def test_zero_tolerance_in_pieces() -> None:
    """Допуск по штукам — 0: КоличествоШт целочисленный, «почти сходится» здесь не бывает."""
    with pytest.raises(InvariantError):
        assert_block_identity([_terms(netto=_terms().netto.__int__() - 1)])


def test_row_diagnostics_do_not_stop_the_run() -> None:
    rows = [
        _terms(key="req-1/nom-1"),
        _terms(key="req-2/nom-2", netto=_terms().netto.__int__() + 5),
        _terms(key="req-3/nom-3", netto=_terms().netto.__int__() - 5),
    ]
    violations = row_diagnostics(rows)
    assert len(violations) == 2, "согласованная строка в диагностику попадать не должна"
    assert {v.key for v in violations} == {"req-2/nom-2", "req-3/nom-3"}
    assert all(v.scope == "row" for v in violations)


def test_row_level_compensation_is_invisible_on_aggregate() -> None:
    """Обоснование FR-024a: взаимно компенсирующиеся строки агрегат не ловит — их ловит диагностика."""
    plus = _terms(key="a", netto=_terms().netto.__int__() + 5)
    minus = _terms(key="b", netto=_terms().netto.__int__() - 5)
    aggregate = BalanceTerms(
        block="B6",
        ordered=plus.ordered + minus.ordered, corrected=plus.corrected + minus.corrected,
        assembled=plus.assembled + minus.assembled, shipped=plus.shipped + minus.shipped,
        reserve=plus.reserve + minus.reserve, placement=plus.placement + minus.placement,
        netto=plus.netto + minus.netto,
    )
    assert check_identity(aggregate) is None       # на агрегате сходится
    assert len(row_diagnostics([plus, minus])) == 2  # построчно — нет
