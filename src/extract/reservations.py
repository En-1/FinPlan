"""Резервирование товаров со склада — spec.md US2 (Документы.РезервированиеТоваровСоСклада)."""

from __future__ import annotations

import logging
from datetime import datetime
from dataclasses import dataclass

import pyodbc

from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause
from src.models.request import RequestLine

logger = logging.getLogger("finplan")

RESERVATIONS_QUERY = """
SELECT DISTINCT
    rt.Заявка       AS request_ref,
    rt.Номенклатура  AS nomenclature_ref
FROM bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада.Товары] AS rt
JOIN bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада] AS r ON r.Ссылка = rt.Ссылка
WHERE r.Проведен = 0x01{cut}
"""


@dataclass(frozen=True)
class ReservationKey:
    request_ref: bytes
    nomenclature_ref: bytes


def extract_reservation_keys(
    conn: pyodbc.Connection, as_of: datetime | None = None
) -> set[tuple[bytes, bytes]]:
    rows = fetch_all(conn, RESERVATIONS_QUERY.format(cut=as_of_clause(as_of, "rt", "r")))
    return {(row.request_ref, row.nomenclature_ref) for row in rows}


def apply_reservations(
    requests: list[RequestLine], reservation_keys: set[tuple[bytes, bytes]]
) -> list[RequestLine]:
    """Проставить has_reservation=True — резервирование не теряется при джойнах со справочниками."""
    result: list[RequestLine] = []
    for req in requests:
        has_reservation = (req.request_ref, req.nomenclature_ref) in reservation_keys
        if has_reservation == req.has_reservation:
            result.append(req)
            continue
        result.append(
            RequestLine(
                request_ref=req.request_ref,
                request_date=req.request_date,
                status=req.status,
                nomenclature_ref=req.nomenclature_ref,
                qty_pcs=req.qty_pcs,
                qty=req.qty,
                has_correction=req.has_correction,
                has_reservation=has_reservation,
                contractor_warehouse=req.contractor_warehouse,
            )
        )
    return result
