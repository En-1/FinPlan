"""Unit-тест агрегации `#таб3` — группировка, Резерв, Поле3, ВидДоговораД, фильтр qty>0 (tasks T026)."""

from __future__ import annotations

from decimal import Decimal

from src.config.resolved_params import CONTRACT_TYPE_WITH_TOLLER
from src.extract.contractor_warehouse_attrs import KsAttr
from src.extract.shish import ChannelFlags
from src.models.tab_row import TabRow
from src.transform.aggregate import aggregate
from src.transform.context import TransformContext

CW = b"\x11" * 16
HEAD = b"\x22" * 16
REQ = b"\x01" * 16


def _ctx() -> TransformContext:
    # КС с ВЭД-флагом → канал ВЭД (нужно для Поле3)
    return TransformContext(
        ks_attr={CW: KsAttr(cw_ref=CW, kind="Контрагент", head_ref=HEAD)},
        channel_flags={HEAD: ChannelFlags(ved=True)}, shish={}, nom_attrs={}, warehouse_names={},
    )


def _row(**over) -> TabRow:
    base = dict(
        source="ФактПлан", qty_pcs=Decimal(5), qty=Decimal(10), reserve=None, contract_type_ref=None,
        analytic_group_ref=b"\xaa" * 16, nomenclature_ref=None, period=None, request_ref=REQ,
        plan_ref=None, warehouse_sender_ref=None, auto_placement=None, auto_reservation=None,
        cw_channel_ref=CW, cw_field3_ref=CW, actuality_date=None,
    )
    base.update(over)
    return TabRow(**base)


def test_same_key_rows_merge_and_sum() -> None:
    rows = [_row(qty_pcs=Decimal(5), qty=Decimal(10)), _row(qty_pcs=Decimal(3), qty=Decimal(6))]
    agg = aggregate(rows, _ctx())
    assert len(agg) == 1
    assert agg[0].qty_pcs == Decimal(8)
    assert agg[0].qty == Decimal(16)


def test_zero_qty_filtered_out() -> None:
    agg = aggregate([_row(qty_pcs=Decimal(0)), _row(qty_pcs=Decimal(-1))], _ctx())
    assert agg == []


def test_reserve_summed() -> None:
    rows = [_row(reserve=Decimal("2.5")), _row(reserve=Decimal("1.5"))]
    agg = aggregate(rows, _ctx())
    assert agg[0].reserve == Decimal("4.0")


def test_vid_dogovor_d() -> None:
    agg = aggregate([_row(contract_type_ref=CONTRACT_TYPE_WITH_TOLLER)], _ctx())
    assert agg[0].vid_dogovor_d == "Д"
    agg2 = aggregate([_row(contract_type_ref=b"\x99" * 16)], _ctx())
    assert agg2[0].vid_dogovor_d == "0"


def test_pole3_set_for_matching_source_and_channel() -> None:
    # source=ЗаяУтв + канал ВЭД → Поле3 = КС1
    agg = aggregate([_row(source="ЗаяУтв", cw_field3_ref=CW)], _ctx())
    assert agg[0].pole3 == CW


def test_pole3_none_for_factplan() -> None:
    # source=ФактПлан не входит в множество Поле3 → None
    agg = aggregate([_row(source="ФактПлан")], _ctx())
    assert agg[0].pole3 is None
