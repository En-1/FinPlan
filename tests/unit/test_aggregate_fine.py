"""`AggRow.qty_fine` — окно 110, Э1-Б. T010 (tasks.md): инвариант `qty_fine <= qty`.

Синтетический `TabRow` с завышенной пробой (`Содержание = 150`, вне физически возможного диапазона)
обязан уйти в fallback (T004/T005/T006), а не превысить `qty`.
"""

from __future__ import annotations

from decimal import Decimal

from src.extract.nomenclature import NomenclatureAttrs, NomenclatureFineness
from src.models.tab_row import TabRow
from src.transform.aggregate import aggregate
from src.transform.context import TransformContext

CW = b"\x11" * 16
REQ = b"\x01" * 16
GROUP_GOLD = b"\xaa" * 16
GROUP_SILVER = b"\xbb" * 16
NOM = b"\xcc" * 16


def _ctx(**over) -> TransformContext:
    base = dict(
        ks_attr={}, channel_flags={}, shish={}, nom_attrs={}, warehouse_names={},
        analytic_group_names={GROUP_GOLD: "Цепи", GROUP_SILVER: "Серебро цепи"},
        nom_fineness={},
    )
    base.update(over)
    return TransformContext(**base)


def _row(**over) -> TabRow:
    base = dict(
        source="ФактПлан", qty_pcs=Decimal(5), qty=Decimal(10), reserve=None, contract_type_ref=None,
        analytic_group_ref=GROUP_GOLD, nomenclature_ref=NOM, period=None, request_ref=REQ,
        plan_ref=None, warehouse_sender_ref=None, auto_placement=None, auto_reservation=None,
        cw_channel_ref=CW, cw_field3_ref=CW, actuality_date=None,
    )
    base.update(over)
    return TabRow(**base)


def test_overstated_soderzhanie_falls_back_and_respects_invariant() -> None:
    """Содержание=150 (мусорная запись классификатора, research.md R2) — fallback, не превышение qty."""
    ctx = _ctx(nom_fineness={NOM: NomenclatureFineness(nomenclature_ref=NOM, soderzhanie=Decimal("150"))})
    agg = aggregate([_row(qty=Decimal(10))], ctx)
    assert len(agg) == 1
    assert agg[0].qty_fine <= agg[0].qty
    assert agg[0].qty_fine == Decimal(10) * Decimal("0.585")  # fallback золота (группа "Цепи")


def test_measured_soderzhanie_used_directly() -> None:
    ctx = _ctx(nom_fineness={NOM: NomenclatureFineness(nomenclature_ref=NOM, soderzhanie=Decimal("58.5"))})
    agg = aggregate([_row(qty=Decimal(10))], ctx)
    assert agg[0].qty_fine == Decimal(10) * Decimal("0.585")


def test_silver_group_uses_silver_fallback() -> None:
    ctx = _ctx()  # без пробы — fallback
    agg = aggregate([_row(analytic_group_ref=GROUP_SILVER, qty=Decimal(10))], ctx)
    assert agg[0].qty_fine == Decimal(10) * Decimal("0.925")


def test_qty_fine_summed_like_qty_across_merged_rows() -> None:
    ctx = _ctx()
    rows = [_row(qty=Decimal(10)), _row(qty=Decimal(6))]  # тот же ключ → сливаются
    agg = aggregate(rows, ctx)
    assert len(agg) == 1
    assert agg[0].qty == Decimal(16)
    assert agg[0].qty_fine == Decimal(16) * Decimal("0.585")


def test_no_nomenclature_ref_still_falls_back_without_crash() -> None:
    ctx = _ctx()
    agg = aggregate([_row(nomenclature_ref=None, qty=Decimal(10))], ctx)
    assert agg[0].qty_fine <= agg[0].qty


def test_broken_group_takes_fallback_from_main_metal_silver() -> None:
    """А1 (окно 131): битая группа — доля fallback из `ОсновнойМеталл`, не из имени группы.

    До окна такая строка получала золотой 0,585 при серебряном `ОсновнойМеталл` — главный случай
    замера 116 п.4 (121 строка, занижение ~37 % чистоты на строке).
    """
    silver_attrs = NomenclatureAttrs(
        nomenclature_ref=NOM, analytic_group_ref=None, type_ref=None, average_weight=None,
        not_produced=None, mastered=None, in_refinement=None, main_supplier_ref=None,
        rarus_group_name=None, main_metal_ref=b"\x07" * 16,  # любой ≠ METAL_GOLD — серебряный карман
    )
    ctx = _ctx(nom_attrs={NOM: silver_attrs})
    agg = aggregate([_row(analytic_group_ref=None, qty=Decimal(10))], ctx)
    assert agg[0].qty_fine == Decimal(10) * Decimal("0.925")


def test_broken_group_null_main_metal_keeps_gold_fallback() -> None:
    """NULL `ОсновнойМеталл` — золотой fallback: поведение до окна сохранено (заморозка 131)."""
    null_attrs = NomenclatureAttrs(
        nomenclature_ref=NOM, analytic_group_ref=None, type_ref=None, average_weight=None,
        not_produced=None, mastered=None, in_refinement=None, main_supplier_ref=None,
        rarus_group_name=None, main_metal_ref=None,
    )
    ctx = _ctx(nom_attrs={NOM: null_attrs})
    agg = aggregate([_row(analytic_group_ref=None, qty=Decimal(10))], ctx)
    assert agg[0].qty_fine == Decimal(10) * Decimal("0.585")
