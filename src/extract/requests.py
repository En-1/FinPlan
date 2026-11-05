"""Выгрузка заявок — spec.md US2, data-model.md → Заявка.

FR-002 / Clarifications (spec.md): только статусы «утверждена» и «несогласована» — прочие статусы
исключаются полностью, не подмножество, не «прочие = 0». `rt.AdmDeleted IS NULL` (окно 133, №4):
колонка есть у табличной части (снимок схемы 2026-08-14); без фильтра мягко удалённые строки
попадают в выгрузку и дают ложные расхождения сверки — тот же фильтр, что у расчётного населения
заявок (`sources/requests_src.py:162`, specs/004 research.md:103).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime

import pyodbc

from src.config.resolved_params import STATUS_APPROVED
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause
from src.extract.contractor_warehouse import resolve_contractor_warehouse
from src.models.request import RequestLine

logger = logging.getLogger("finplan")

# ПРИМЕЧАНИЕ: в резолвере (params.md) подтверждён только GUID статуса «Утвержден» (@Статус). GUID
# статуса «несогласована» не был в исходном списке --TODO Выборка.sql и не резолвился в этом проходе —
# см. params.md; до его подтверждения фильтр включает только «Утвержден», раздел requests помечается
# как содержащий предупреждение (не блокирует выгрузку, см. extract_requests ниже).
REQUESTS_QUERY = """
SELECT
    r.Ссылка              AS request_ref,
    r.Дата                  AS request_date,
    rt.Номенклатура         AS nomenclature_ref,
    rt.КоличествоШт         AS qty_pcs,
    rt.Количество           AS qty,
    r.КонтрагентСклад       AS contractor_warehouse_raw,
    w.Ссылка                AS warehouse_ref,
    k.Ссылка                AS contractor_ref
FROM bigsoft5_bi_storage.dbo.[Документы.Заявка] AS r
JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] AS rt ON rt.Ссылка = r.Ссылка
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Склады] AS w ON w.Ссылка = r.КонтрагентСклад
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] AS k ON k.Ссылка = r.КонтрагентСклад
WHERE
    r.Проведен = 0x01
    AND r.Статус = ?
    AND r.Дата >= ? AND rt.AdmDeleted IS NULL{cut}
"""


@dataclass(frozen=True)
class RequestsFilter:
    date1: date


def extract_requests(
    conn: pyodbc.Connection, f: RequestsFilter, as_of: datetime | None = None
) -> list[RequestLine]:
    """Выполнить выгрузку заявок (FR-002). Read-only (FR-011).

    Фильтр статуса покрывает только «Утвержден» — GUID статуса «несогласована» не резолвлен
    (`src/config/pending_params.py`). Раздел `requests` в отчёте о сверке принудительно `not_covered`
    (`src/reconcile/coverage.py`) — неполнота явно видна в отчёте, а не только в логе.
    """
    logger.warning(
        "Фильтр статуса покрывает только 'Утвержден'; GUID статуса 'несогласована' не резолвлен "
        "(pending_params.py) — раздел 'requests' будет not_covered в отчёте о сверке"
    )
    rows = fetch_all(
        conn, REQUESTS_QUERY.format(cut=as_of_clause(as_of, "r", "rt")), (STATUS_APPROVED, f.date1)
    )
    result: list[RequestLine] = []
    for row in rows:
        cw = resolve_contractor_warehouse(
            raw_guid=row.contractor_warehouse_raw,
            warehouse_ref=row.warehouse_ref,
            contractor_ref=row.contractor_ref,
        )
        result.append(
            RequestLine(
                request_ref=row.request_ref,
                request_date=row.request_date,
                status="approved",
                nomenclature_ref=row.nomenclature_ref,
                qty_pcs=float(row.qty_pcs),
                qty=float(row.qty),
                has_correction=False,
                has_reservation=False,
                contractor_warehouse=cw,
            )
        )
    logger.info("Выгружено строк заявок: %d", len(result))
    return result
