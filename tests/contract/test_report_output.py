"""Контракт-тест итоговой таблицы отчёта (tasks T035/T036, contracts/report-output.md)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.transform.aggregate import AggRow
from src.transform.context import TransformContext
from src.transform.report import COLUMNS, build_report

AG = b"\xaa" * 16
CW = b"\x11" * 16


def _ctx() -> TransformContext:
    return TransformContext(
        ks_attr={}, channel_flags={}, shish={}, nom_attrs={}, warehouse_names={},
        analytic_group_names={AG: "Цепи"}, plan_vidplana_names={}, cw_names={CW: "ООО Ромашка"},
    )


def _agg(channel: str, source: str, birom: int, period: date) -> AggRow:
    return AggRow(
        channel=channel, analytic_group_ref=AG, source=source, qty_pcs=Decimal(3), qty=Decimal("2.490"),
        qty_fine=Decimal(0), birom=birom, reserve=Decimal(0), vid_dogovor_d="0", pole3=None, actuality_month=None, ruchnik=0,
        period=period, plan_ref=None, cw_field3_ref=CW, request_ref=None,
        auto_placement=None, auto_reservation=None, warehouse_sender_ref=None,
    )


def test_columns_order_matches_contract() -> None:
    assert COLUMNS == [
        "Канал", "АналитическаяГруппа", "Источник", "КоличествоШт", "МассаКоличество",
        "Ручник", "Резерв", "ВидДоговораД", "Период", "ВидПлана", "Биром",
        "Заявка", "План", "КонтрагентСклад",
    ]


def test_only_birom_1_included_and_sorted() -> None:
    rows = build_report(
        [
            _agg("Розн", "ФактПлан", 1, date(2026, 6, 1)),
            _agg("ВЭД", "ЗаяУтв", 0, date(2026, 5, 1)),   # Биром=0 → исключается
            _agg("ВЭД", "ЗаяУтв", 1, date(2026, 5, 1)),
        ],
        _ctx(),
    )
    assert len(rows) == 2  # только Биром=1
    assert [r.channel for r in rows] == ["ВЭД", "Розн"]  # сортировка по Каналу
    assert rows[0].analytic_group == "Цепи"  # резолв имени
    assert rows[0].contractor_warehouse == "ООО Ромашка"
    assert rows[0].as_row()[0] == "ВЭД" and len(rows[0].as_row()) == len(COLUMNS)


def test_empty_report_is_valid() -> None:
    assert build_report([], _ctx()) == []
