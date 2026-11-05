"""Обороты размещений в планы — spec.md FR-003 (`РегистрыНакопления.РазмещениеВПланы.Обороты`).

BI-хранилище не имеет виртуальных `.Обороты` 1С — это уже готовый регистр оборотов (не `.Итоги`),
агрегируется по периоду напрямую (см. Выборка.sql, шапка: «используем .Обороты — движений в BI нет,
в запросе только агрегаты»). `AdmDeleted IS NULL` (окно 133, №4): у таблицы регистра колонка есть
(снимок схемы 2026-08-14), без фильтра мягко удалённые строки попадают в выгрузку и дают ложные
расхождения сверки — тот же фильтр, что у расчётных чтений этого регистра
(`sources/balances_src.py:229/:239`, specs/004 research.md:103).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime

import pyodbc

from src.config.source_registry import TABLE_PLACEMENT_TURNOVERS
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause, cutoff_as_of

logger = logging.getLogger("finplan")



PLAN_TURNOVERS_QUERY = """
SELECT
    План           AS plan_ref,
    Номенклатура    AS nomenclature_ref,
    SUM(КоличествоШт)         AS qty_pcs,
    SUM(КоличествоШтСобрано)  AS qty_pcs_assembled
FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
WHERE Период >= ? AND Период < ? AND AdmDeleted IS NULL{cut}
GROUP BY План, Номенклатура
"""


@dataclass(frozen=True)
class PlanTurnoverRow:
    plan_ref: bytes
    nomenclature_ref: bytes
    qty_pcs: float
    qty_pcs_assembled: float


def extract_plan_turnovers(
    conn: pyodbc.Connection, period_start: date, period_end: date, as_of: datetime | None = None
) -> list[PlanTurnoverRow]:
    # Класс таблицы — upsert-агрегат, поэтому отсечка к ней не применяется (решает реестр через
    # `cutoff_as_of`): прошлых значений ресурсов в BI нет, а удаление бакетов текущего батча искажает
    # обороты (правило 12 docs/data-freshness.md).
    rows = fetch_all(
        conn,
        PLAN_TURNOVERS_QUERY.format(cut=as_of_clause(cutoff_as_of(TABLE_PLACEMENT_TURNOVERS, as_of), "")),
        (period_start, period_end),
    )
    result = [
        PlanTurnoverRow(
            plan_ref=row.plan_ref,
            nomenclature_ref=row.nomenclature_ref,
            qty_pcs=float(row.qty_pcs),
            qty_pcs_assembled=float(row.qty_pcs_assembled),
        )
        for row in rows
    ]
    logger.info(
        "Выгружено строк оборотов размещений в планы (%s..%s): %d", period_start, period_end, len(result)
    )
    return result
