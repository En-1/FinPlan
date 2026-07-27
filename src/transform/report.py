"""Итоговая таблица отчёта по запуску (ВыборкаЭталон.sel, раздел 6 / итоговый ВЫБРАТЬ).

Фильтр `Биром = 1`; резолв ссылок в наименования (АналитическаяГруппа, ВидПлана, КонтрагентСклад);
сортировка Канал → АналитическаяГруппа → Источник → Период. Колонки — `contracts/report-output.md`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from src.transform.aggregate import AggRow
from src.transform.context import TransformContext

logger = logging.getLogger("finplan")

# Колонки итогового отчёта (порядок раздела 6, без 'Монт' — версия без УЕ).
COLUMNS = [
    "Канал", "АналитическаяГруппа", "Источник", "КоличествоШт", "МассаКоличество",
    "Ручник", "Резерв", "ВидДоговораД", "Период", "ВидПлана", "Биром",
    "Заявка", "План", "КонтрагентСклад",
]


@dataclass(frozen=True)
class ReportRow:
    channel: str
    analytic_group: str
    source: str
    qty_pcs: Decimal
    qty_mass: Decimal
    ruchnik: int
    reserve: Decimal
    vid_dogovor_d: str
    period: date | None
    vid_plana: str
    birom: int
    request_ref: bytes | None
    plan_ref: bytes | None
    request_name: str
    plan_name: str
    contractor_warehouse: str

    def as_row(self) -> list[object]:
        return [
            self.channel, self.analytic_group, self.source, self.qty_pcs, self.qty_mass,
            self.ruchnik, self.reserve, self.vid_dogovor_d, self.period, self.vid_plana,
            self.birom, self.request_name, self.plan_name, self.contractor_warehouse,
        ]


def _name(mapping: dict[bytes, str], ref: bytes | None) -> str:
    if ref is None:
        return ""
    return mapping.get(bytes(ref), "")


def build_report(agg: list[AggRow], ctx: TransformContext) -> list[ReportRow]:
    """Строки, подлежащие запуску (Биром=1), с резолвом наименований и сортировкой."""
    rows = [
        ReportRow(
            channel=a.channel,
            analytic_group=_name(ctx.analytic_group_names, a.analytic_group_ref),
            source=a.source,
            qty_pcs=a.qty_pcs,
            qty_mass=a.qty,
            ruchnik=a.ruchnik,
            reserve=a.reserve,
            vid_dogovor_d=a.vid_dogovor_d,
            period=a.period,
            vid_plana=_name(ctx.plan_vidplana_names, a.plan_ref),
            birom=a.birom,
            request_ref=a.request_ref,
            plan_ref=a.plan_ref,
            request_name=_name(ctx.request_names, a.request_ref),
            plan_name=_name(ctx.plan_names, a.plan_ref),
            contractor_warehouse=_name(ctx.cw_names, a.cw_field3_ref),
        )
        for a in agg
        if a.birom == 1
    ]
    rows.sort(key=lambda r: (r.channel, r.analytic_group, r.source, r.period or date.min))
    logger.info("Итоговый отчёт (Биром=1): строк=%d", len(rows))
    return rows
