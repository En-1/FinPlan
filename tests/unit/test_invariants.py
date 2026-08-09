"""Инварианты баланса — блокирующие проверки и построчная диагностика (FR-023, FR-024, FR-024a,
FR-037, SC-008, SC-014).

Здесь проверяется **логика сравнения** на подставленных числах. То, что инвариант падает на реальных
мутациях продуктивной формулы (перевёрнутый знак `ВидДвижения`, выброшенный вычет «собрано», сдвинутый
`as_of`), проверяется на живой БД в `tests/integration/test_invariant_mutations.py`: без БД такую
проверку не подделать — именно её отсутствие и позволило прежней редакции остаться тавтологичной.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.models.errors import InvariantError
from src.reconcile.invariants import (
    BalanceTerms,
    PublishedTerms,
    assert_block_identity,
    assert_published_identity,
    check_identity,
    row_diagnostics,
)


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


def test_invariant_is_defined_only_for_reference_sources() -> None:
    """Найдено на code-review: при диагностических источниках падение говорило бы о выборе источника.

    Независимые члены реализованы для снимка `.Итоги` + регистра размещений. При `moves` /
    `itogi_plus_delta` / размещении из документов продуктивный путь считает другое население (нетто по
    движениям 483 225 против 233 425), и «блокирующая проверка» врала бы о причине. Поэтому область
    определения объявлена явно, а вызывающий обязан сказать вслух, что проверка не выполнялась.
    """
    from src.reconcile.balance_terms import invariant_is_defined

    assert invariant_is_defined(placement_from_docs=False, request_source="itogi")
    assert not invariant_is_defined(placement_from_docs=True, request_source="itogi")
    assert not invariant_is_defined(placement_from_docs=False, request_source="moves")
    assert not invariant_is_defined(placement_from_docs=False, request_source="itogi_plus_delta")


def test_published_identity_holds_when_numbers_reproduce() -> None:
    """FR-037.2: опубликованные числа блока обязаны воспроизводиться независимым пересчётом."""
    produced = {
        "Остатки": PublishedTerms("Остатки", Decimal(112_538), rows=41_002),
        "ОстаткиНепр": PublishedTerms("ОстаткиНепр", Decimal(3_971), rows=2_327),
    }
    independent = (
        PublishedTerms("Остатки", Decimal(112_538), rows=41_002),
        PublishedTerms("ОстаткиНепр", Decimal(3_971), rows=2_327),
    )
    assert_published_identity(produced, independent)  # не поднимает


def test_published_identity_catches_row_count_drift_at_equal_sums() -> None:
    """Найдено гейтом formula-verifier: `Поле1 > 0` → `>= 0` меняет состав строк, не меняя сумм.

    Проверка только по суммам такую ошибку пропускала — на экран уходили десятки тысяч нулевых строк.
    """
    produced = {
        "Остатки": PublishedTerms("Остатки", Decimal(112_538), rows=41_002 + 31_935),
        "ОстаткиНепр": PublishedTerms("ОстаткиНепр", Decimal(3_971), rows=2_327),
    }
    independent = (
        PublishedTerms("Остатки", Decimal(112_538), rows=41_002),
        PublishedTerms("ОстаткиНепр", Decimal(3_971), rows=2_327),
    )
    with pytest.raises(InvariantError, match="строк"):
        assert_published_identity(produced, independent)


def test_published_identity_fails_when_produced_diverges() -> None:
    """Расхождение на публикуемом населении блокирует: пользователь читает именно эти числа."""
    produced = {
        "Остатки": PublishedTerms("Остатки", Decimal(113_810)),
        "ОстаткиНепр": PublishedTerms("ОстаткиНепр", Decimal(3_993)),
    }
    independent = (
        PublishedTerms("Остатки", Decimal(112_538)),
        PublishedTerms("ОстаткиНепр", Decimal(3_971)),
    )
    with pytest.raises(InvariantError, match="не воспроизводятся независимым пересчётом") as exc:
        assert_published_identity(produced, independent)
    assert "Остатки" in str(exc.value) and "ОстаткиНепр" in str(exc.value)


def test_published_identity_catches_a_vanished_source_kind() -> None:
    """Если вид строк исчез из публикации, «нечего сравнивать» не должно читаться как «сошлось»."""
    with pytest.raises(InvariantError):
        assert_published_identity(
            {"Остатки": PublishedTerms("Остатки", Decimal(112_538))},
            (
                PublishedTerms("Остатки", Decimal(112_538)),
                PublishedTerms("ОстаткиНепр", Decimal(3_971)),
            ),
        )


def test_published_violation_is_blocking_scope() -> None:
    from src.models.freshness import InvariantViolation

    v = InvariantViolation("published", "B6", Decimal(1), Decimal(0))
    assert v.is_blocking, "публикуемое население блокирует наравне с базой блока"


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
