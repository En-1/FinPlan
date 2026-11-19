"""`CaptureRow.mass_fine_g` — окно 110, Э1-Б. T021 (tasks.md), FR-011.

Свёртка захвата (`grains.py`) СВОЯ (другой ключ группировки, см. докстринг модуля) — сумма считается
независимо от `aggregate()`, но по ТОЙ ЖЕ формуле (`src.transform.fineness.resolve_row_fine_result`,
research.md R8/R9). Здесь проверяется именно эта, capture-сторона.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.capture.analytic_groups import AnalyticGroup
from src.capture.grains import fold
from src.extract.nomenclature import NomenclatureAttrs, NomenclatureFineness
from src.models.tab_row import TabRow
from src.transform.context import TransformContext

GROUP_REF = b"\x11" * 16
NOM_REF = b"\x22" * 16
GROUPS = {GROUP_REF: AnalyticGroup(code="00002", name="Массовка")}


def _ctx(**over) -> TransformContext:
    base = dict(
        ks_attr={}, channel_flags={}, shish={}, nom_attrs={}, warehouse_names={},
        analytic_group_names={GROUP_REF: "Массовка"}, nom_fineness={},
    )
    base.update(over)
    return TransformContext(**base)


def _row(**over) -> TabRow:
    base = dict(
        source="ФактПлан", qty_pcs=Decimal(10), qty=Decimal("20.5"), reserve=None,
        contract_type_ref=None, analytic_group_ref=GROUP_REF, nomenclature_ref=NOM_REF,
        period=date(2026, 8, 1), request_ref=None, plan_ref=None, warehouse_sender_ref=None,
        auto_placement=None, auto_reservation=None, cw_channel_ref=None, cw_field3_ref=None,
        actuality_date=None,
    )
    base.update(over)
    return TabRow(**base)


def test_mass_fine_g_computed_from_measured_soderzhanie() -> None:
    ctx = _ctx(nom_fineness={NOM_REF: NomenclatureFineness(NOM_REF, Decimal("58.5"))})
    result = fold([_row(qty=Decimal("20.500"))], ctx, GROUPS, "summary")
    assert len(result.rows) == 1
    assert result.rows[0].mass_fine_g == Decimal("11.993")  # 20.500 * 0.585, округлено к 3 знакам


def test_mass_fine_g_falls_back_without_soderzhanie() -> None:
    ctx = _ctx()  # без пробы — fallback золота (группа "Массовка" не содержит "Серебро")
    result = fold([_row(qty=Decimal("10.000"))], ctx, GROUPS, "summary")
    assert result.rows[0].mass_fine_g == Decimal("5.850")


def test_mass_fine_g_summed_across_merged_rows() -> None:
    ctx = _ctx(nom_fineness={NOM_REF: NomenclatureFineness(NOM_REF, Decimal("58.5"))})
    rows = [_row(qty=Decimal("10.000")), _row(qty=Decimal("6.000"))]  # тот же ключ — сливаются
    result = fold(rows, ctx, GROUPS, "summary")
    assert len(result.rows) == 1
    assert result.rows[0].mass_g == Decimal("16.000")
    assert result.rows[0].mass_fine_g == Decimal("9.360")  # 16.000 * 0.585


def test_invariant_zero_le_mass_fine_g_le_mass_g_for_positive_qty() -> None:
    """Для положительной qty (все 8 источников капчура — CAPTURE_SOURCES) fallback тоже в [0,1]."""
    ctx = _ctx()
    for source in ("ФактПлан", "ФактБрак", "ЗаяУтв", "ЗаяФакт", "ЗаяНеСогл", "Остатки", "ОстаткиНепр", "ОстатокПланов"):
        result = fold([_row(source=source, qty=Decimal("7.250"))], ctx, GROUPS, "detail")
        row = result.rows[0]
        assert Decimal(0) <= row.mass_fine_g <= row.mass_g, f"{source}: {row.mass_fine_g} vs {row.mass_g}"


def _attrs(main_metal: bytes | None) -> NomenclatureAttrs:
    """`#Ном` с заданным `ОсновнойМеталл` — путь данных А1 (окно 131)."""
    return NomenclatureAttrs(
        nomenclature_ref=NOM_REF, analytic_group_ref=None, type_ref=None, average_weight=None,
        not_produced=None, mastered=None, in_refinement=None, main_supplier_ref=None,
        rarus_group_name=None, main_metal_ref=main_metal,
    )


def test_mass_fine_g_broken_group_uses_main_metal_silver_fallback() -> None:
    """А1 (окно 131), capture-сторона: битая группа + серебряный `ОсновнойМеталл` → 0,925.

    Та же формула, что у `aggregate()` (research.md R8/R9), но свёртка СВОЯ — поэтому и проверка
    отдельная: до окна обе стороны занижали чистоту таких строк золотым fallback.
    """
    ctx = _ctx(nom_attrs={NOM_REF: _attrs(b"\x07" * 16)})  # ≠ METAL_GOLD — серебряный карман
    result = fold([_row(analytic_group_ref=None, qty=Decimal("10.000"))], ctx, GROUPS, "summary")
    assert result.rows[0].mass_fine_g == Decimal("9.250")


def test_mass_fine_g_broken_group_null_metal_keeps_gold_fallback() -> None:
    """NULL `ОсновнойМеталл`/номенклатура вне `#Ном` — золотой fallback, как до окна (заморозка 131)."""
    ctx = _ctx(nom_attrs={NOM_REF: _attrs(None)})
    result = fold([_row(analytic_group_ref=None, qty=Decimal("10.000"))], ctx, GROUPS, "summary")
    assert result.rows[0].mass_fine_g == Decimal("5.850")
