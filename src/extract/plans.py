"""Выгрузка производственных планов — spec.md US1, data-model.md → ПроизводственныйПлан.

Источник фильтров — Выборка.sql (блок параметров планов) + params.md (резолвленные GUID). T-SQL ниже
покрывает основной фильтр выгрузки планов (REQ-1), включая `ОсновнойМеталл`/`СостояниеПлана`
(резолвлены на T040, 2026-07-23 — `СостояниеПлана` подтверждён по плану №4286019). Специализированные
блоки Выборка.sql (ФактПлан/ФактБрак/ОстатокПланов) — предмет отдельной доработки при необходимости
детализации, вне минимального REQ-1 контракта (contracts/extraction-output.md → таблица `plans`).

`pt.AdmDeleted IS NULL` (окно 133, №4): у табличной части колонка есть (снимок схемы 2026-08-14),
без фильтра мягко удалённые строки попадают в выгрузку и дают ложные расхождения сверки — тот же
фильтр, что у расчётного пути планов (`sources/fact_plan.py:87`, specs/004 research.md:103).

ВАЖНО: у Документы.План (в отличие от Заявки) НЕТ составного КонтрагентСклад — см. src/models/plan.py.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime

import pyodbc

from src.config.resolved_params import METAL_GOLD, PLAN_STATE_CLOSED, PLAN_TYPE_EXCLUDED_RECUT
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause
from src.models.plan import PlanLine

logger = logging.getLogger("finplan")

PLANS_QUERY = """
SELECT
    p.Ссылка              AS plan_ref,
    p.Номер                AS number,
    p.Дата                  AS plan_date,
    p.Организация           AS organization_ref,
    p.Контрагент             AS contractor_ref,
    p.ВидПлана              AS plan_type_ref,
    pt.Номенклатура         AS nomenclature_ref,
    pt.КоличествоШт         AS qty_pcs,
    pt.Количество           AS qty,
    NULLIF(pt.Склад, 0x00000000000000000000000000000000) AS warehouse_ref
FROM bigsoft5_bi_storage.dbo.[Документы.План] AS p
JOIN bigsoft5_bi_storage.dbo.[Документы.План.Товары] AS pt ON pt.Ссылка = p.Ссылка
JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS ном ON ном.Ссылка = pt.Номенклатура
WHERE
    p.Проведен = 0x01
    AND p.Организация IN (?, ?)
    AND p.ВидПлана <> ?
    AND p.Дата >= ?
    AND p.Номер > 10000
    AND ном.ОсновнойМеталл = ?
    AND p.СостояниеПлана = ? AND pt.AdmDeleted IS NULL{cut}
"""


@dataclass(frozen=True)
class PlansFilter:
    organization_refs: tuple[bytes, bytes]
    date1: date


def build_plans_params(f: PlansFilter) -> tuple[object, ...]:
    return (
        f.organization_refs[0],
        f.organization_refs[1],
        PLAN_TYPE_EXCLUDED_RECUT,
        f.date1,
        METAL_GOLD,
        PLAN_STATE_CLOSED,
    )


def extract_plans(
    conn: pyodbc.Connection, f: PlansFilter, as_of: datetime | None = None
) -> list[PlanLine]:
    """Выполнить выгрузку планов (FR-001). Read-only (FR-011), отсечка по as_of (фича 003)."""
    rows = fetch_all(conn, PLANS_QUERY.format(cut=as_of_clause(as_of, "p", "pt")), build_plans_params(f))
    result = [
        PlanLine(
            plan_ref=row.plan_ref,
            number=str(row.number),
            plan_date=row.plan_date,
            organization_ref=row.organization_ref,
            contractor_ref=row.contractor_ref,
            plan_type_ref=row.plan_type_ref,
            nomenclature_ref=row.nomenclature_ref,
            qty_pcs=float(row.qty_pcs),
            qty=float(row.qty),
            warehouse_ref=row.warehouse_ref,
        )
        for row in rows
    ]
    logger.info("Выгружено строк планов: %d", len(result))
    return result
