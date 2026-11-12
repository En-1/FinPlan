"""Отпечаток и контрольные суммы — FR-019, FR-024, SC-008.

Отпечаток обязан зависеть **только от содержимого**: от него зависит идемпотентность публикации.
Поэтому проверяется и то, от чего он НЕ должен зависеть (порядок строк, форма записи `Decimal`), и то,
от чего должен (любое изменение меры или измерения).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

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


def test_source_scale_zeros_are_normalized_not_refused() -> None:
    """Хвостовые нули шкалы источника — не точность: Вес из СерииНоменклатуры приходит как
    Decimal('2.120000') при значении 2.12 (живой прогон 12.11 падал на этом ложном срабатывании
    защиты; настоящая четвёртая цифра — ниже)."""
    assert normalize(Decimal("2.120000")) == "2.120"


def test_real_fourth_significant_digit_is_still_refused() -> None:
    """Принцип I цел: реальная четвёртая значащая цифра — незадекларированная точность."""
    with pytest.raises(ValueError, match="точнее numeric"):
        normalize(Decimal("2.1234"))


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


# --- Место `None` в каноническом порядке: закреплено, а не «как получилось» ---------------------
#
# Заведено по находке финального `verifier` (мутация W2): позиция `None` в `_comparable` не была
# закреплена ничем. Цена этой свободы выросла после уточнения FR-024: сервер держит уникальность на
# (`as_of`, `grain`) **без** отпечатка, поэтому случайная смена порядка строк меняет отпечаток того же
# захвата, а повторная публикация того же момента получает `409` — и уже НАВСЕГДА, потому что вторая
# версия на этом моменте невозможна в принципе. То есть порядок из детали реализации стал частью
# внешнего контракта.


def test_none_sorts_before_any_value() -> None:
    """`None` — всегда первым. Конкретная позиция не важна сама по себе, важно что она ЗАФИКСИРОВАНА."""
    from src.capture.grains import _comparable

    assert _comparable(None) < _comparable("")
    assert _comparable(None) < _comparable("00001")
    assert _comparable(None) < _comparable(date(2026, 5, 1))
    assert _comparable(None) < _comparable(b"\x00" * 16)
    assert _comparable(None) < _comparable(False)


def test_rows_without_period_come_first_and_stay_there() -> None:
    """Строки остатков (у них нет периода) стоят в начале — и порядок воспроизводим между прогонами."""
    from src.capture.grains import sort_canonically

    with_period = replace(_row(), period=date(2026, 5, 1))
    without_period = replace(_row(), period=None)
    ordered = sort_canonically([with_period, without_period], "summary")
    assert ordered[0].period is None
    assert sort_canonically(list(reversed(ordered)), "summary") == ordered


def test_fingerprint_is_stable_when_rows_without_period_are_reordered() -> None:
    """Тот же захват — тот же отпечаток. Иначе пересборка момента даёт вечный `409` (FR-024)."""
    rows = [
        replace(_row(), period=None),
        replace(_row(), period=date(2026, 5, 1)),
        replace(_row(channel="Розница"), period=None),
    ]
    assert fingerprint(rows, "summary") == fingerprint(list(reversed(rows)), "summary")


def test_types_are_never_compared_directly() -> None:
    """Тотальный порядок обязателен: в ключе соседствуют `date|None`, `bytes|None`, `str`, `bool`.

    Без него сортировка падала бы на первой паре разных типов — то есть захват не собрался бы вовсе.
    """
    from src.capture.grains import _comparable

    values: list[object] = [None, "текст", date(2026, 5, 1), b"\x01" * 16, True, 0]
    keys = sorted(_comparable(v) for v in values)
    assert len(keys) == len(values)
