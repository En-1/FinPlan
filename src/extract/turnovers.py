"""Обороты размещений в планы — spec.md FR-003 (`РегистрыНакопления.РазмещениеВПланы.Обороты`).

BI-хранилище не имеет виртуальных `.Обороты` 1С — это уже готовый регистр оборотов (не `.Итоги`),
агрегируется по периоду напрямую (см. Выборка.sql, шапка: «используем .Обороты — движений в BI нет,
в запросе только агрегаты»).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime

import pyodbc

from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause

logger = logging.getLogger("finplan")

PLAN_TURNOVERS_QUERY = """
SELECT
    План           AS plan_ref,
    Номенклатура    AS nomenclature_ref,
    SUM(КоличествоШт)         AS qty_pcs,
    SUM(КоличествоШтСобрано)  AS qty_pcs_assembled
FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
WHERE Период >= ? AND Период < ?{cut}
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
    rows = fetch_all(
        conn, PLAN_TURNOVERS_QUERY.format(cut=as_of_clause(as_of, "")), (period_start, period_end)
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
