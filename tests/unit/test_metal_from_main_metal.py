"""Битая группа: named bucket металла по `ОсновнойМеталл` и имя-карман — А1+№6 (окно 131).

Решение владельца 01.11: при нерезолвленной группе доля fallback берётся из
`Номенклатура.ОсновнойМеталл` (до окна — тотально золотой fallback 0,585; замер 116 п.4:
121 серебряная строка листа считалась по золоту — занижение ~37 % чистоты на строке), а пустое имя
группы заменяется различимым карманом `UNRESOLVED_GROUP_POCKET`. Металл выбирает ТОЛЬКО долю
fallback: измеренная проба (`Содержание`) приоритетна всегда.
"""

from __future__ import annotations

from decimal import Decimal

from src.config.resolved_params import METAL_GOLD
from src.extract.nomenclature import NomenclatureAttrs, NomenclatureFineness
from src.models.tab_row import TabRow
from src.transform.context import TransformContext
from src.transform.fineness import (
    UNRESOLVED_GROUP_POCKET,
    group_name_of,
    metal_from_group_name,
    metal_from_main_metal,
    resolve_row_fine_result,
    row_uses_main_metal,
)

CW = b"\x11" * 16
GROUP_GOLD = b"\xaa" * 16
NOM = b"\xcc" * 16
NOM_OUTSIDE = b"\xdd" * 16
METAL_SILVER = b"\x07" * 16  # любой ≠ METAL_GOLD


def _nom(main_metal: bytes | None) -> NomenclatureAttrs:
    return NomenclatureAttrs(
        nomenclature_ref=NOM, analytic_group_ref=None, type_ref=None, average_weight=None,
        not_produced=None, mastered=None, in_refinement=None, main_supplier_ref=None,
        rarus_group_name=None, main_metal_ref=main_metal,
    )


def _ctx(**over) -> TransformContext:
    base = dict(
        ks_attr={}, channel_flags={}, shish={}, warehouse_names={},
        analytic_group_names={GROUP_GOLD: "Цепи"},
        nom_attrs={NOM: _nom(METAL_GOLD)}, nom_fineness={},
    )
    base.update(over)
    return TransformContext(**base)


def _row(**over) -> TabRow:
    base = dict(
        source="ФактПлан", qty_pcs=Decimal(5), qty=Decimal(10), reserve=None,
        contract_type_ref=None, analytic_group_ref=None, nomenclature_ref=NOM, period=None,
        request_ref=None, plan_ref=None, warehouse_sender_ref=None, auto_placement=None,
        auto_reservation=None, cw_channel_ref=CW, cw_field3_ref=CW, actuality_date=None,
    )
    base.update(over)
    return TabRow(**base)


# --- №6: имя-карман -------------------------------------------------------------------------------


def test_missing_group_ref_gives_the_pocket_not_empty_string() -> None:
    """До окна битая группа давала `""` — неразличимую пустую ячейку «Группа» на листе."""
    assert group_name_of(None, _ctx()) == UNRESOLVED_GROUP_POCKET
    assert UNRESOLVED_GROUP_POCKET != ""


def test_unresolvable_group_ref_gives_the_pocket() -> None:
    """Ссылка есть, имени в справочнике нет (битая ссылка) — тот же карман, не пустота."""
    assert group_name_of(b"\xee" * 16, _ctx()) == UNRESOLVED_GROUP_POCKET


def test_resolved_group_name_is_untouched() -> None:
    """Резолв исправной группы не меняется — карман только для битых."""
    assert group_name_of(GROUP_GOLD, _ctx()) == "Цепи"


def test_pocket_does_not_read_as_silver() -> None:
    """Вывод металла из ИМЕНИ остаётся тотальным и на кармане даёт «Золото»: карман не содержит
    «Серебро», поэтому доля через имя не превращается в серебряную самопроизвольно (долю при битой
    группе выбирает `metal_from_main_metal`, не имя)."""
    assert "Серебро" not in UNRESOLVED_GROUP_POCKET
    assert metal_from_group_name(UNRESOLVED_GROUP_POCKET) == "Золото"


# --- А1: металл по ОсновнойМеталл -----------------------------------------------------------------


def test_main_metal_gold_gives_gold_fallback() -> None:
    assert metal_from_main_metal(NOM, _ctx()) == "Золото"


def test_main_metal_other_than_gold_gives_silver_fallback() -> None:
    """Серебро и прочие металлы (≠ золото) — карман серебряного fallback шире золотого."""
    ctx = _ctx(nom_attrs={NOM: _nom(METAL_SILVER)})
    assert metal_from_main_metal(NOM, ctx) == "Серебро"


def test_main_metal_null_keeps_gold_behaviour_of_before_the_window() -> None:
    """NULL `ОсновнойМеталл` — золотой fallback: то же поведение, что до окна (зафиксировано
    заморозкой 131), смена дефолта не тихая — она объявлена."""
    ctx = _ctx(nom_attrs={NOM: _nom(None)})
    assert metal_from_main_metal(NOM, ctx) == "Золото"


def test_nomenclature_outside_nom_dict_keeps_gold_behaviour() -> None:
    """Номенклатуры нет в `#Ном` (вне выгрузки) — золотой fallback, не отказ: битая группа не
    имеет права уронить прогон там, где до окна он проходил."""
    assert metal_from_main_metal(NOM_OUTSIDE, _ctx()) == "Золото"
    assert metal_from_main_metal(None, _ctx()) == "Золото"


def test_broken_group_silver_row_takes_silver_fraction() -> None:
    """Главный случай замера 116 п.4: серебряная строка с битой группой — 0,925, не 0,585."""
    ctx = _ctx(nom_attrs={NOM: _nom(METAL_SILVER)})
    result = resolve_row_fine_result(_row(), ctx)
    assert result.is_fallback is True
    assert result.fraction == Decimal("0.925")


def test_broken_group_gold_row_keeps_gold_fraction() -> None:
    ctx = _ctx(nom_attrs={NOM: _nom(METAL_GOLD)})
    result = resolve_row_fine_result(_row(), ctx)
    assert result.fraction == Decimal("0.585")


def test_broken_group_null_metal_row_keeps_gold_fraction() -> None:
    ctx = _ctx(nom_attrs={NOM: _nom(None)})
    assert resolve_row_fine_result(_row(), ctx).fraction == Decimal("0.585")


def test_measured_probe_wins_even_on_broken_group() -> None:
    """Металл выбирает ТОЛЬКО долю fallback: измеренная проба приоритетна всегда (как и до окна) —
    серебряный `ОсновнойМеталл` не перекрывает собственную пробу строки."""
    ctx = _ctx(nom_attrs={NOM: _nom(METAL_SILVER)},
               nom_fineness={NOM: NomenclatureFineness(NOM, Decimal("58.5"))})
    result = resolve_row_fine_result(_row(), ctx)
    assert result.is_fallback is False
    assert result.fraction == Decimal("0.585")


def test_resolved_group_ignores_main_metal() -> None:
    """У исправной группы металл — из имени, `ОсновнойМеталл` не участвует: регресс границы А1."""
    ctx = _ctx(nom_attrs={NOM: _nom(METAL_SILVER)})
    result = resolve_row_fine_result(_row(analytic_group_ref=GROUP_GOLD), ctx)
    assert result.fraction == Decimal("0.585"), "группа «Цепи» → Золото, серебряный металл ни при чём"


# --- наблюдаемость: признак строки ----------------------------------------------------------------


def test_row_uses_main_metal_is_true_only_for_broken_group() -> None:
    ctx = _ctx(nom_attrs={NOM: _nom(METAL_SILVER)})
    assert row_uses_main_metal(_row(), ctx) is True
    assert row_uses_main_metal(_row(analytic_group_ref=GROUP_GOLD), ctx) is False
    assert row_uses_main_metal(_row(analytic_group_ref=b"\xee" * 16), ctx) is True
