"""Резервирование товаров со склада — spec.md US2 (Документы.РезервированиеТоваровСоСклада).

`rt.AdmDeleted IS NULL` (окно 102): BI-реплика хранит мягко удалённые строки табличной части, и без
фильтра `has_reservation` ставился по ключам, у которых нет ни одной ЖИВОЙ строки. Замер 2026-09-05:
из 5 723 588 ключей `(Заявка, Номенклатура)` по проведённым документам 1 153 (0,020 %) существуют
ТОЛЬКО мягко удалёнными. Пример ключа — заявка `0xB8B93CECEF5D465311EEAED433DD3915`, номенклатура
`0x95C000093D11BB5A11DD1CEA4B72B720`: 5 строк табличной части, живых 0.

**У шапки `r` колонки `AdmDeleted` НЕТ** (замер `INFORMATION_SCHEMA.COLUMNS`, перепроверен окном 102),
поэтому фильтр к ней не добавляется: рекомендация «добавь фильтр на шапку» невыполнима — на Ш10 она
выдавалась дважды. Единственность шапки здесь утверждать не требуется: соединение идёт по `Ссылка`,
а результат сворачивается `SELECT DISTINCT` до пары ключей.
"""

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
WHERE r.Проведен = 0x01 AND rt.AdmDeleted IS NULL{cut}
"""


@dataclass(frozen=True)
class ReservationKey:
    request_ref: bytes
    nomenclature_ref: bytes


def build_reservations_sql(as_of: datetime | None) -> str:
    """Собрать текст запроса резервирования под отсечку.

    Вынесено окном 102 по той же причине, что и `build_b9b_sql`: текст обязан быть доступен тесту
    отдельно от исполнения запроса. Иначе фильтр `rt.AdmDeleted IS NULL` проверялся бы только
    прогоном к живой БД, то есть в наборе кода — не проверялся бы вовсе, а именно его пропуск и был
    дефектом (`tests/unit/test_admdeleted_gate.py`).
    """
    return RESERVATIONS_QUERY.format(cut=as_of_clause(as_of, "rt", "r"))


def extract_reservation_keys(
    conn: pyodbc.Connection, as_of: datetime | None = None
) -> set[tuple[bytes, bytes]]:
    rows = fetch_all(conn, build_reservations_sql(as_of))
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
