"""Unit-тест признака запуска `Биром` — все 7 ветвей, порядок (tasks T025)."""

from __future__ import annotations

from decimal import Decimal

from src.extract.contractor_warehouse_attrs import KsAttr
from src.models.tab_row import TabRow
from src.transform.context import TransformContext
from src.transform.launch import compute_birom

CW = b"\x11" * 16
SENDER = b"\x44" * 16
TRUE = b"\x01"
FALSE = b"\x00"


def _row(**over) -> TabRow:
    base = dict(
        source="ЗаяУтв", qty_pcs=Decimal(1), qty=Decimal(1), reserve=None, contract_type_ref=None,
        analytic_group_ref=None, nomenclature_ref=None, period=None, request_ref=b"\x01" * 16,
        plan_ref=None, warehouse_sender_ref=SENDER, auto_placement=FALSE, auto_reservation=FALSE,
        cw_channel_ref=CW, cw_field3_ref=CW, actuality_date=None,
    )
    base.update(over)
    return TabRow(**base)


def _ctx(sender_name: str | None = None, ks_name: str | None = None) -> TransformContext:
    return TransformContext(
        ks_attr={CW: KsAttr(cw_ref=CW, kind="Контрагент", name=ks_name)} if ks_name else {},
        channel_flags={}, shish={}, nom_attrs={},
        warehouse_names={SENDER: sender_name} if sender_name else {},
    )


def test_branch1_non_ostatki_non_zaya_is_one() -> None:
    for src in ("ФактПлан", "ФактБрак", "Коррект", "ОстатокПланов", "ОстаткиНепр"):
        assert compute_birom(_row(source=src), "Остатки ОСП", _ctx()) == 1


def test_branch2_auto_placement_zero() -> None:
    assert compute_birom(_row(source="Остатки", auto_placement=TRUE), "Розница", _ctx()) == 0


def test_rozn_autorez_podsort_is_zero() -> None:
    r = _row(source="ЗаяУтв", auto_reservation=TRUE)
    assert compute_birom(r, "Розница", _ctx(sender_name="Склад подсортировки")) == 0


def test_rozn_otherwise_one() -> None:
    r = _row(source="ЗаяУтв", auto_reservation=TRUE)
    assert compute_birom(r, "Розница", _ctx(sender_name="Обычный склад")) == 1


def test_ecom_internet_is_zero() -> None:
    r = _row(source="ЗаяФакт", auto_reservation=TRUE)
    assert compute_birom(r, "Е-ком", _ctx(sender_name="интернет-магазин")) == 0


def test_ecom_otherwise_one() -> None:
    r = _row(source="ЗаяФакт", auto_reservation=FALSE)
    assert compute_birom(r, "Е-ком", _ctx(sender_name="склад")) == 1


def test_aleksandrov_autorez_is_zero() -> None:
    r = _row(source="Остатки", auto_reservation=TRUE)
    assert compute_birom(r, "Клиенты ВЭД", _ctx(ks_name="Александров Г.В.")) == 0


def test_upak_is_one() -> None:
    r = _row(source="Остатки", auto_reservation=FALSE)
    assert compute_birom(r, "Клиенты ВЭД", _ctx(sender_name="Склад упаковки")) == 1


def test_default_zero() -> None:
    r = _row(source="Остатки", auto_reservation=FALSE)
    assert compute_birom(r, "Клиенты ВЭД", _ctx(sender_name="прочий")) == 0
