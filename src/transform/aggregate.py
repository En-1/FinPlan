"""Агрегация `#таб3` (ВыборкаЭталон.sel, #таб3, стр. 1078-1226).

Для каждой строки `#таб` вычисляет канал (Поле2), Ручник, Биром, ВидДоговораД, Поле3,
СсылкаДатаАктуальности; фильтрует `КоличествоШт > 0`; группирует по ключам раздела 5 и суммирует
КоличествоШт/Количество/Резерв.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from src.config.resolved_params import CONTRACT_TYPE_WITH_TOLLER
from src.models.tab_row import TabRow
from src.transform.channel import (
    CH_NETWORKS,
    CH_SURIKOV,
    CH_VED,
    classify_channel,
    is_ruchnik,
)
from src.transform.context import TransformContext
from src.transform.launch import compute_birom

logger = logging.getLogger("finplan")

# Поле3 (.sel #таб3, стр.1127-1142): Поле1 = 'Остатки' — ТОЧНОЕ равенство, БЕЗ 'ОстаткиНепр'
# (навигация `таб2.Поле1 = "Остатки"`). Иначе Поле3 не выставляется.
_POLE3_SOURCES = {"Остатки", "ЗаяНеСогл", "ЗаяУтв", "ОстатокПланов"}
# Каналы в отчётных именах (FR-013); в скобках — исходные значения `Поле2` из `.sel`.
_POLE3_CHANNELS = {CH_NETWORKS, CH_VED, CH_SURIKOV}  # Сетевики+ТМ, ВЭД, Суриков


@dataclass(frozen=True)
class AggRow:
    """Строка `#таб3` — агрегат, готовый к итоговому отчёту (раздел 6)."""

    channel: str                     # Поле2
    analytic_group_ref: bytes | None
    source: str                      # Поле1 (Источник)
    qty_pcs: Decimal
    qty: Decimal                     # МассаКоличество
    birom: int
    reserve: Decimal                 # Резерв
    vid_dogovor_d: str               # 'Д'|'0'
    pole3: bytes | None
    actuality_month: date | None
    ruchnik: int
    period: date | None
    plan_ref: bytes | None
    cw_field3_ref: bytes | None      # КонтрагентСклад1
    request_ref: bytes | None        # Зая
    auto_placement: bytes | None
    auto_reservation: bytes | None
    warehouse_sender_ref: bytes | None


def month_start(d: date | None) -> date | None:
    """Начало месяца — общая ось бакетирования отчёта и правила `period` захвата (контракт §4.1)."""
    return date(d.year, d.month, 1) if d is not None else None


def as_date(v: date | datetime | None) -> date | None:
    """`datetime` → `date`; `None` остаётся `None`."""
    if isinstance(v, datetime):
        return v.date()
    return v


#: Прежние приватные имена: публичными они стали, когда правило `period` захвата начало переиспользовать
#: ту же ось (контракт §4.1). Псевдонимы сохранены, чтобы не переписывать вызовы внутри модуля.
_month_start = month_start
_as_date = as_date


def aggregate(rows: list[TabRow], ctx: TransformContext) -> list[AggRow]:
    acc: dict[tuple[object, ...], AggRow] = {}
    for r in rows:
        if r.qty_pcs is None or r.qty_pcs <= 0:  # .sel: таб2.КоличествоШт > 0
            continue
        channel = classify_channel(r, ctx)
        ruchnik = is_ruchnik(r, ctx)
        birom = compute_birom(r, channel, ctx)
        vdd = "Д" if (r.contract_type_ref is not None and bytes(r.contract_type_ref) == CONTRACT_TYPE_WITH_TOLLER) else "0"
        pole3 = r.cw_field3_ref if (r.source in _POLE3_SOURCES and channel in _POLE3_CHANNELS) else None
        act_month = _month_start(_as_date(r.actuality_date))
        reserve = r.reserve or Decimal(0)

        key = (
            channel, r.analytic_group_ref, r.source, r.auto_placement, r.auto_reservation,
            r.warehouse_sender_ref, birom, vdd, pole3, act_month, ruchnik, r.period,
            r.plan_ref, r.cw_field3_ref, r.request_ref,
        )
        existing = acc.get(key)
        if existing is None:
            acc[key] = AggRow(
                channel=channel, analytic_group_ref=r.analytic_group_ref, source=r.source,
                qty_pcs=r.qty_pcs, qty=r.qty, birom=birom, reserve=reserve, vid_dogovor_d=vdd,
                pole3=pole3, actuality_month=act_month, ruchnik=ruchnik, period=r.period,
                plan_ref=r.plan_ref, cw_field3_ref=r.cw_field3_ref, request_ref=r.request_ref,
                auto_placement=r.auto_placement, auto_reservation=r.auto_reservation,
                warehouse_sender_ref=r.warehouse_sender_ref,
            )
        else:
            acc[key] = replace(
                existing, qty_pcs=existing.qty_pcs + r.qty_pcs, qty=existing.qty + r.qty,
                reserve=existing.reserve + reserve,
            )

    result = list(acc.values())
    logger.info("Агрегация #таб3: групп=%d (из строк #таб=%d)", len(result), len(rows))
    return result
