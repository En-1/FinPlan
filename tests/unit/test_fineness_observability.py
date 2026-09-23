"""`FinenessObservability` — окно 110, Э1-Б. T019 (tasks.md), FR-010, US2.

Найдено на `/speckit-verify` (2026-09-24): `compute_fineness_observability()` не был покрыт ни одним
тестом — единственный код без проверки во всей фиче. US2 — самостоятельная история со своим
Independent Test («видимый разбитый счётчик»); эта задача его и закрывает.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.extract.nomenclature import NomenclatureFineness
from src.models.tab_row import TabRow
from src.transform.context import TransformContext
from src.transform.fineness import compute_fineness_observability

REQ = b"\x01" * 16
GROUP_GOLD = b"\xaa" * 16
GROUP_SILVER = b"\xbb" * 16
NOM_MEASURED = b"\xcc" * 16
NOM_FALLBACK = b"\xdd" * 16
NOM_NO_PROBA = b"\xee" * 16


def _ctx() -> TransformContext:
    return TransformContext(
        ks_attr={}, channel_flags={}, shish={}, nom_attrs={}, warehouse_names={},
        analytic_group_names={GROUP_GOLD: "Цепи", GROUP_SILVER: "Серебро цепи"},
        nom_fineness={
            NOM_MEASURED: NomenclatureFineness(NOM_MEASURED, Decimal("58.5")),
            NOM_FALLBACK: NomenclatureFineness(NOM_FALLBACK, Decimal("150")),  # мусор — fallback
        },
    )


def _row(**over) -> TabRow:
    base = dict(
        source="ФактПлан", qty_pcs=Decimal(5), qty=Decimal(10), reserve=None, contract_type_ref=None,
        analytic_group_ref=GROUP_GOLD, nomenclature_ref=NOM_MEASURED, period=date(2026, 9, 1),
        request_ref=REQ, plan_ref=None, warehouse_sender_ref=None, auto_placement=None,
        auto_reservation=None, cw_channel_ref=None, cw_field3_ref=None, actuality_date=None,
    )
    base.update(over)
    return TabRow(**base)


def test_mixed_population_splits_measured_from_fallback() -> None:
    """Смешанное население: измеренная проба, fallback по верхней границе, fallback без пробы вовсе."""
    rows = [
        _row(qty=Decimal(10), nomenclature_ref=NOM_MEASURED),           # измерено
        _row(qty=Decimal(6), nomenclature_ref=NOM_FALLBACK),            # fallback (проба > 100)
        _row(qty=Decimal(4), nomenclature_ref=NOM_NO_PROBA,             # fallback (пробы нет вовсе)
             analytic_group_ref=GROUP_SILVER),
    ]
    obs = compute_fineness_observability(rows, _ctx())

    # Независимый пересчёт теста — не тот же код, что считает (не тавтология):
    assert obs.measured_rows == 1
    assert obs.measured_mass_g == Decimal(10)
    assert obs.fallback_rows == 2
    assert obs.fallback_mass_g == Decimal(6) + Decimal(4)


def test_zero_or_negative_qty_pcs_excluded_like_aggregate() -> None:
    """Та же выборка, что видит aggregate() (`.sel`: таб2.КоличествоШт > 0) — иначе счётчик разойдётся."""
    rows = [_row(qty_pcs=Decimal(0), qty=Decimal(999)), _row(qty_pcs=Decimal(-1), qty=Decimal(999))]
    obs = compute_fineness_observability(rows, _ctx())
    assert obs.measured_rows == 0
    assert obs.fallback_rows == 0
    assert obs.measured_mass_g == Decimal(0)
    assert obs.fallback_mass_g == Decimal(0)


def test_all_measured_gives_zero_fallback() -> None:
    rows = [_row(qty=Decimal(10)), _row(qty=Decimal(5))]
    obs = compute_fineness_observability(rows, _ctx())
    assert obs.fallback_rows == 0
    assert obs.fallback_mass_g == Decimal(0)
    assert obs.measured_rows == 2
    assert obs.measured_mass_g == Decimal(15)


def test_all_fallback_gives_zero_measured() -> None:
    rows = [_row(qty=Decimal(3), nomenclature_ref=None)]
    obs = compute_fineness_observability(rows, _ctx())
    assert obs.measured_rows == 0
    assert obs.measured_mass_g == Decimal(0)
    assert obs.fallback_rows == 1
    assert obs.fallback_mass_g == Decimal(3)


def test_empty_population_gives_zero_everything() -> None:
    obs = compute_fineness_observability([], _ctx())
    assert obs.measured_rows == obs.fallback_rows == 0
    assert obs.measured_mass_g == obs.fallback_mass_g == Decimal(0)
