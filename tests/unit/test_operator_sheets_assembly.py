"""Сборка листа-источника (группы А1–А6, PowerQuery) — окно 110, Э1-Б. T012 (tasks.md).

FR-002/FR-002.1–FR-002.4, spec.md «Правило сборки листа».
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.transform.aggregate import AggRow
from src.transform.channel import CH_OSP, CH_RETAIL
from src.transform.context import TransformContext
from src.transform.operator_sheets import build_operator_sheet_rows

GROUP_REF = b"\xaa" * 16
WAREHOUSE_OK = b"\x11" * 16
PERIOD = date(2026, 9, 1)


def _ctx() -> TransformContext:
    return TransformContext(
        ks_attr={}, channel_flags={}, shish={}, nom_attrs={},
        warehouse_names={WAREHOUSE_OK: "Склад упаковки"},
        analytic_group_names={GROUP_REF: "Цепи"},
    )


def _agg(**over) -> AggRow:
    base = dict(
        channel=CH_RETAIL, analytic_group_ref=GROUP_REF, source="ЗаяУтв",
        qty_pcs=Decimal(5), qty=Decimal(10), qty_fine=Decimal("5.85"),
        birom=1, reserve=Decimal(0), vid_dogovor_d="0", pole3=None, actuality_month=None,
        ruchnik=0, period=PERIOD, plan_ref=None, cw_field3_ref=None, request_ref=None,
        auto_placement=None, auto_reservation=None, warehouse_sender_ref=WAREHOUSE_OK,
    )
    base.update(over)
    return AggRow(**base)


def test_a_zayautv_direct_for_non_exhibition_channel() -> None:
    """(а) ЗаяУтв у НЕ-выставочного канала читается напрямую, без синтеза."""
    rows = build_operator_sheet_rows(
        [_agg(channel=CH_RETAIL, source="ЗаяУтв", qty=Decimal(10))], _ctx(), reporting_month=PERIOD
    )
    assert len(rows) == 1
    assert rows[0].block == "ЗаяУтв"
    assert rows[0].mass_g == Decimal(10)


def test_b_zayautv_synthesized_for_exhibition_channel() -> None:
    """(б) Для канала Выст/ОСП ЗаяУтв = ФактПлан − ФактБрак, а не читается напрямую."""
    agg_rows = [
        _agg(channel=CH_OSP, source="ФактПлан", qty=Decimal(20), qty_fine=Decimal("11.7")),
        _agg(channel=CH_OSP, source="ФактБрак", qty=Decimal(5), qty_fine=Decimal("2.925")),
        # Прямое ЗаяУтв на этом канале в источнике ЕСТЬ, но не должно попасть на лист как есть —
        # только синтезированное значение под тем же блоком.
        _agg(channel=CH_OSP, source="ЗаяУтв", qty=Decimal(999)),
    ]
    rows = build_operator_sheet_rows(agg_rows, _ctx(), reporting_month=PERIOD)
    blocks = {r.block for r in rows}
    assert blocks == {"ФактПлан", "ФактБрак", "ЗаяУтв"}
    zayautv = next(r for r in rows if r.block == "ЗаяУтв")
    assert zayautv.mass_g == Decimal(20) - Decimal(5)
    assert zayautv.mass_fine_g == Decimal("11.7") - Decimal("2.925")


def test_c_zayautvd_is_non_additive_subset() -> None:
    """(в) ЗаяУтвД — подмножество ЗаяУтв (vid_dogovor_d='Д'); ЗаяУтв его не теряет (не аддитивно)."""
    agg_rows = [
        _agg(channel=CH_RETAIL, source="ЗаяУтв", vid_dogovor_d="Д", qty=Decimal(10), qty_fine=Decimal("5.85")),
        _agg(channel=CH_RETAIL, source="ЗаяУтв", vid_dogovor_d="0", qty=Decimal(4), qty_fine=Decimal("2.34")),
    ]
    rows = build_operator_sheet_rows(agg_rows, _ctx(), reporting_month=PERIOD)
    by_block = {r.block: r for r in rows}
    assert set(by_block) == {"ЗаяУтв", "ЗаяУтвД"}
    # ЗаяУтв — сумма ОБЕИХ строк (фильтра по виду договора у него нет)
    assert by_block["ЗаяУтв"].mass_g == Decimal(14)
    # ЗаяУтвД — только строка с vid_dogovor_d='Д'
    assert by_block["ЗаяУтвД"].mass_g == Decimal(10)


def test_d_sostsu_never_appears() -> None:
    """(г) Блок СОстСУ (B8) никогда не попадает в выход — источник не извлекается (R7)."""
    rows = build_operator_sheet_rows([_agg(source="СОстСУ", channel=CH_RETAIL)], _ctx(), reporting_month=PERIOD)
    assert rows == []


def test_birom_zero_excluded_from_population() -> None:
    rows = build_operator_sheet_rows([_agg(birom=0)], _ctx(), reporting_month=PERIOD)
    assert rows == []


def test_warehouse_excluded_from_population() -> None:
    ctx = TransformContext(
        ks_attr={}, channel_flags={}, shish={}, nom_attrs={},
        warehouse_names={WAREHOUSE_OK: "Склад (Ремонт)"},
        analytic_group_names={GROUP_REF: "Цепи"},
    )
    rows = build_operator_sheet_rows([_agg()], ctx, reporting_month=PERIOD)
    assert rows == []


def test_key_uniqueness_holds_for_distinct_dimensions() -> None:
    agg_rows = [
        _agg(channel=CH_RETAIL, source="Остатки", qty=Decimal(1)),
        _agg(channel=CH_OSP, source="Остатки", qty=Decimal(2)),  # выставочный канал — та же группа А2
    ]
    rows = build_operator_sheet_rows(agg_rows, _ctx(), reporting_month=PERIOD)
    keys = {(r.channel, r.group_name, r.block, r.period, r.metal) for r in rows}
    assert len(keys) == len(rows)
