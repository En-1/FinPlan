"""Мутационное зондирование бизнес-правил сборки листа — окно 110, Э1-Б. T013 (tasks.md).

Копия — ОДНА для каждого правила (перенос буквально из PowerQuery, source-of-truth — сам файл
оператора; независимого пересчёта нет). Мутации применяются подменой ФУНКЦИИ в модуле
`src.transform.operator_sheets` (`monkeypatch.setattr`), не текста SQL — правила здесь суть Python-
код, а не запрос; тот же принцип S1/S2 «мутация обязана примениться, иначе прогон ничего не доказывает»
подтверждается сравнением идентичности функции ДО/ПОСЛЕ (FR-017).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.transform import operator_sheets as ops
from src.transform.aggregate import AggRow
from src.transform.channel import CH_OSP, CH_RETAIL
from src.transform.context import TransformContext

GROUP_REF = b"\xaa" * 16
WAREHOUSE_BAD = b"\x22" * 16
PERIOD = date(2026, 9, 1)


def _ctx() -> TransformContext:
    return TransformContext(
        ks_attr={}, channel_flags={}, shish={}, nom_attrs={},
        warehouse_names={WAREHOUSE_BAD: "Склад (Ремонт)"},
        analytic_group_names={GROUP_REF: "Цепи"},
    )


def _agg(**over) -> AggRow:
    base = dict(
        channel=CH_RETAIL, analytic_group_ref=GROUP_REF, source="ЗаяУтв",
        qty_pcs=Decimal(5), qty=Decimal(10), qty_fine=Decimal("5.85"),
        birom=1, reserve=Decimal(0), vid_dogovor_d="0", pole3=None, actuality_month=None,
        ruchnik=0, period=PERIOD, plan_ref=None, cw_field3_ref=None, request_ref=None,
        auto_placement=None, auto_reservation=None, warehouse_sender_ref=WAREHOUSE_BAD,
    )
    base.update(over)
    return AggRow(**base)


def test_class1_warehouse_filter_removed_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-002.1: снятие фильтра склада обязано вернуть исключённую строку в выход."""
    baseline = ops.build_operator_sheet_rows([_agg()], _ctx(), reporting_month=PERIOD)
    assert baseline == [], "контроль: строка на складе «Ремонт» обязана быть исключена ДО мутации"

    original = ops.is_warehouse_excluded
    monkeypatch.setattr(ops, "is_warehouse_excluded", lambda _name: False)
    assert ops.is_warehouse_excluded is not original, "мутация не применилась (FR-017)"

    mutated = ops.build_operator_sheet_rows([_agg()], _ctx(), reporting_month=PERIOD)
    assert len(mutated) == 1, "FAIL ожидался: без фильтра склад «Ремонт» больше не исключается"


def test_class2_vid_dogovor_d_filter_removed_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-002.2: снятие фильтра `ВидДоговораД='Д'` обязано «размножить» ЗаяУтвД на все ЗаяУтв."""
    rows = [_agg(vid_dogovor_d="0", warehouse_sender_ref=None)]
    baseline = ops.build_operator_sheet_rows(rows, _ctx(), reporting_month=PERIOD)
    assert {r.block for r in baseline} == {"ЗаяУтв"}, "контроль: без 'Д' ЗаяУтвД не появляется"

    def mutated_subset(agg_rows, ctx):  # type: ignore[no-untyped-def]
        acc: dict = {}
        for r in agg_rows:
            if r.source != "ЗаяУтв":  # фильтр по vid_dogovor_d СНЯТ
                continue
            key = (r.channel, ops._group_name(r, ctx), r.period)
            qty, qty_fine = acc.get(key, (Decimal(0), Decimal(0)))
            acc[key] = (qty + r.qty, qty_fine + r.qty_fine)
        return {(c, g, "ЗаяУтвД", p): v for (c, g, p), v in acc.items()}

    original = ops._subset_zayautvd
    monkeypatch.setattr(ops, "_subset_zayautvd", mutated_subset)
    assert ops._subset_zayautvd is not original, "мутация не применилась (FR-017)"

    mutated = ops.build_operator_sheet_rows(rows, _ctx(), reporting_month=PERIOD)
    assert {r.block for r in mutated} == {"ЗаяУтв", "ЗаяУтвД"}, (
        "FAIL ожидался: без фильтра по виду договора ЗаяУтвД появляется у всех строк ЗаяУтв"
    )


def test_class3_sign_flipped_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-002.3: `ФактПлан − ФактБрак` перевёрнут на `ФактПлан + ФактБрак`."""
    rows = [
        _agg(channel=CH_OSP, source="ФактПлан", qty=Decimal(20), warehouse_sender_ref=None),
        _agg(channel=CH_OSP, source="ФактБрак", qty=Decimal(5), warehouse_sender_ref=None),
    ]
    baseline = ops.build_operator_sheet_rows(rows, _ctx(), reporting_month=PERIOD)
    baseline_zayautv = next(r for r in baseline if r.block == "ЗаяУтв")
    assert baseline_zayautv.mass_g == Decimal(15), "контроль: 20 - 5 = 15"

    def mutated_synth(agg_rows, ctx):  # type: ignore[no-untyped-def]
        acc: dict = {}
        for r in agg_rows:
            if r.source not in ops._PLAIN_ALL_CHANNELS_BLOCKS or r.channel not in ops._EXHIBITION_CHANNELS:
                continue
            sign = Decimal(1)  # СЛОЖЕНИЕ вместо вычитания — мутация
            key = (r.channel, ops._group_name(r, ctx), r.period)
            qty, qty_fine = acc.get(key, (Decimal(0), Decimal(0)))
            acc[key] = (qty + sign * r.qty, qty_fine + sign * r.qty_fine)
        return {(c, g, "ЗаяУтв", p): v for (c, g, p), v in acc.items()}

    original = ops._synthetic_zayautv_exhibition
    monkeypatch.setattr(ops, "_synthetic_zayautv_exhibition", mutated_synth)
    assert ops._synthetic_zayautv_exhibition is not original, "мутация не применилась (FR-017)"

    mutated = ops.build_operator_sheet_rows(rows, _ctx(), reporting_month=PERIOD)
    mutated_zayautv = next(r for r in mutated if r.block == "ЗаяУтв")
    assert mutated_zayautv.mass_g != Decimal(15), (
        "FAIL ожидался: 20 + 5 = 25 обязано разойтись с корректным 20 - 5 = 15"
    )
    assert mutated_zayautv.mass_g == Decimal(25)


def test_class4_metal_rule_not_total_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-006.1: правило металла перестаёт быть тотальным (`else "Золото"` → `else None`)."""
    rows = [_agg(warehouse_sender_ref=None)]
    baseline = ops.build_operator_sheet_rows(rows, _ctx(), reporting_month=PERIOD)
    assert baseline[0].metal == "Золото", "контроль: группа 'Цепи' → Золото"

    def mutated_metal(group_name: str):  # type: ignore[no-untyped-def]
        return "Серебро" if "серебро" in group_name.lower() else None

    original = ops.metal_from_group_name
    monkeypatch.setattr(ops, "metal_from_group_name", mutated_metal)
    assert ops.metal_from_group_name is not original, "мутация не применилась (FR-017)"

    mutated = ops.build_operator_sheet_rows(rows, _ctx(), reporting_month=PERIOD)
    assert mutated[0].metal is None, (
        "FAIL ожидался: нетотальное правило обязано дать None вместо корректного 'Золото'"
    )
