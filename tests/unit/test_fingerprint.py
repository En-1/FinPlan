"""Отпечаток и контрольные суммы — FR-019, FR-024, SC-008.

Отпечаток обязан зависеть **только от содержимого**: от него зависит идемпотентность публикации.
Поэтому проверяется и то, от чего он НЕ должен зависеть (порядок строк, форма записи `Decimal`), и то,
от чего должен (любое изменение меры или измерения).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from src.capture.fingerprint import checksums, fingerprint, normalize, row_to_line
from src.capture.model import EMPTY_REF, CaptureRow


def _row(
    source: str = "ФактПлан",
    qty: str = "10.000",
    mass: str = "20.500",
    channel: str = "Остатки ОСП",
    code: str = "00002",
) -> CaptureRow:
    return CaptureRow(
        period=date(2026, 8, 1),
        channel=channel,
        analytic_group_code=code,
        analytic_group_name="Массовка",
        source_code=source,
        contract_type_d=False,
        use_flag=True,
        qty_pcs=Decimal(qty),
        mass_g=Decimal(mass),
    )


# --- Канонизация значений --------------------------------------------------------------------------

def test_decimal_form_does_not_change_the_normalized_value() -> None:
    """`Decimal('1.0')` и `Decimal('1.00')` равны по значению, но различны по байтам."""
    assert normalize(Decimal("1.0")) == normalize(Decimal("1.00")) == "1.000"


def test_bool_and_none_are_unambiguous() -> None:
    assert normalize(True) == "1" and normalize(False) == "0"
    assert normalize(None) == ""


def test_empty_reference_normalizes_to_zeros_not_empty() -> None:
    """Пустая ссылка и отсутствие измерения обязаны различаться (иначе `summary` == `detail`)."""
    assert normalize(EMPTY_REF) == "0" * 32
    assert normalize(None) == ""


def test_line_separators_prevent_field_gluing() -> None:
    """Без разделителя `a|b` и `ab|` дали бы одно представление и один отпечаток."""
    line = row_to_line(_row())
    assert "\x1f" in line


# --- Свойства отпечатка ----------------------------------------------------------------------------

def test_fingerprint_is_order_independent() -> None:
    """Порядок строк из БД не гарантирован — отпечаток обязан быть от него независим."""
    rows = [_row(source="ФактПлан"), _row(source="ФактБрак"), _row(source="ЗаяУтв")]
    assert fingerprint(rows, "summary") == fingerprint(list(reversed(rows)), "summary")


def test_fingerprint_is_decimal_form_independent() -> None:
    a = [_row(qty="10", mass="20.5")]
    b = [_row(qty="10.000", mass="20.500")]
    assert fingerprint(a, "summary") == fingerprint(b, "summary")


def test_fingerprint_changes_when_a_measure_changes() -> None:
    base = [_row()]
    assert fingerprint(base, "summary") != fingerprint([_row(qty="11")], "summary")
    assert fingerprint(base, "summary") != fingerprint([_row(mass="20.501")], "summary")


def test_fingerprint_changes_when_a_dimension_changes() -> None:
    base = [_row()]
    assert fingerprint(base, "summary") != fingerprint([_row(channel="Розница")], "summary")
    assert fingerprint(base, "summary") != fingerprint([_row(code="00001")], "summary")


def test_fingerprint_changes_when_a_row_is_added() -> None:
    """Идемпотентность обязана различать «тот же захват» и «захват плюс строка»."""
    one = [_row()]
    two = [_row(), _row(source="ФактБрак")]
    assert fingerprint(one, "summary") != fingerprint(two, "summary")


def test_detail_dimensions_participate_in_the_fingerprint() -> None:
    row = replace(_row(), nomenclature_ref=EMPTY_REF, request_ref=EMPTY_REF, plan_ref=EMPTY_REF)
    other = replace(row, nomenclature_ref=b"\x01" * 16)
    assert fingerprint([row], "detail") != fingerprint([other], "detail")


def test_empty_capture_has_a_stable_fingerprint() -> None:
    """Пустой захват — тоже захват: отпечаток должен считаться, а не падать."""
    assert fingerprint([], "summary") == fingerprint([], "summary")


# --- Контрольные суммы -----------------------------------------------------------------------------

def test_checksums_are_per_source() -> None:
    """Итог скрыл бы компенсирующие расхождения: один источник вырос, другой упал на столько же."""
    rows = [_row(source="ФактПлан", qty="10"), _row(source="ФактБрак", qty="4", mass="1.000")]
    sums = checksums(rows)
    assert set(sums) == {"ФактПлан", "ФактБрак"}
    assert sums["ФактПлан"].sum_qty_pcs == Decimal(10)
    assert sums["ФактБрак"].row_count == 1


def test_checksums_sum_rows_of_the_same_source() -> None:
    rows = [_row(qty="10", channel="Розница"), _row(qty="5", channel="Е-ком")]
    sums = checksums(rows)
    assert sums["ФактПлан"].row_count == 2
    assert sums["ФактПлан"].sum_qty_pcs == Decimal(15)
