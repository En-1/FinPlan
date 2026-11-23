"""Атрибуты составного `КонтрагентСклад` — `#КСAttr` (Выборка.sql, раздел 1).

Одна строка на каждый возможный GUID (Склад ИЛИ Контрагент). Для склада — Наименование,
НаправлениеБизнеса (имя по binary-GUID ссылки через Справочники.НаправленияБизнеса, окно 153),
Подразделение (+ имя/родитель). Для
контрагента — Наименование и цепочка ГоловнойКонтрагент→Родитель (Р1..Р3, + имя Р2 для фильтра
«%Казах%»). Пересечений GUID между Складами и Контрагентами нет (Выборка.sql).

Выгружается по набору нужных GUID (`КСКанал`/`КонтрагентСклад1` из собранных источников), батчами —
не весь справочник (десятки тысяч строк), только встретившиеся ссылки.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pyodbc

from src.db.connection import fetch_all

logger = logging.getLogger("finplan")

_BATCH_SIZE = 1000

# Часть «Склад»: атрибуты склада + подразделение (Наименование/Родитель).
_WAREHOUSE_QUERY = """
SELECT
    skl.Ссылка              AS cw_ref,
    skl.Наименование         AS name,
    nbb.Наименование         AS business_direction,
    skl.Подразделение         AS subdivision_ref,
    подр.Наименование         AS subdivision_name,
    подр.Родитель             AS subdivision_parent_ref
FROM bigsoft5_bi_storage.dbo.[Справочники.Склады] AS skl
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Подразделения] AS подр ON подр.Ссылка = skl.Подразделение
-- Окно 153: Склады.НаправлениеБизнеса стал binary-GUID — имя резолвится справочником,
-- иначе сравнения channel.py с BUSINESS_* всегда ложны (каналы тихо падают в ОСП).
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НаправленияБизнеса] AS nbb ON nbb.Ссылка = skl.НаправлениеБизнеса
WHERE skl.Ссылка IN ({placeholders})
"""

# Часть «Контрагент»: цепочка ГоловнойКонтрагент→Родитель→Родитель→Родитель (ГК, Р1, Р2, Р3) + имя Р2.
_CONTRACTOR_QUERY = """
SELECT
    k.Ссылка          AS cw_ref,
    k.Наименование     AS name,
    k.ГоловнойКонтрагент AS head_ref,
    gk.Родитель        AS head_p1_ref,
    r1.Родитель        AS head_p2_ref,
    r2.Наименование     AS head_p2_name,
    r2.Родитель        AS head_p3_ref
FROM bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] AS k
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] AS gk ON gk.Ссылка = k.ГоловнойКонтрагент
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] AS r1 ON r1.Ссылка = gk.Родитель
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] AS r2 ON r2.Ссылка = r1.Родитель
WHERE k.Ссылка IN ({placeholders})
"""


@dataclass(frozen=True)
class KsAttr:
    """Атрибуты одного `КонтрагентСклад` (#КСAttr). kind — к какой таблице резолвится GUID."""

    cw_ref: bytes
    kind: str  # 'Склад' | 'Контрагент'
    name: str | None = None
    business_direction: str | None = None      # НБ (только склад)
    subdivision_ref: bytes | None = None        # Подр
    subdivision_name: str | None = None         # ПодрНаим
    subdivision_parent_ref: bytes | None = None  # ПодрРодитель
    head_ref: bytes | None = None               # ГК
    head_p1_ref: bytes | None = None            # ГК_Р1
    head_p2_ref: bytes | None = None            # ГК_Р2
    head_p2_name: str | None = None             # ГК_Р2Наим
    head_p3_ref: bytes | None = None            # ГК_Р3


def _chunks(refs: list[bytes]) -> list[list[bytes]]:
    return [refs[i : i + _BATCH_SIZE] for i in range(0, len(refs), _BATCH_SIZE)]


def extract_contractor_warehouse_attrs(
    conn: pyodbc.Connection, cw_refs: set[bytes]
) -> dict[bytes, KsAttr]:
    """`#КСAttr` для набора GUID КонтрагентСклад. Ключ результата — GUID (bytes).

    GUID может резолвиться и как склад, и как контрагент только при нарушении инварианта «пересечений
    нет» — в этом случае берём склад (как COALESCE в Выборка.sql), контрагентская запись не перетирает.
    """
    refs = [r for r in cw_refs if r is not None]
    if not refs:
        return {}

    result: dict[bytes, KsAttr] = {}
    for chunk in _chunks(refs):
        placeholders = ", ".join("?" for _ in chunk)
        for row in fetch_all(conn, _CONTRACTOR_QUERY.format(placeholders=placeholders), tuple(chunk)):
            result[bytes(row.cw_ref)] = KsAttr(
                cw_ref=bytes(row.cw_ref),
                kind="Контрагент",
                name=row.name,
                head_ref=row.head_ref,
                head_p1_ref=row.head_p1_ref,
                head_p2_ref=row.head_p2_ref,
                head_p2_name=row.head_p2_name,
                head_p3_ref=row.head_p3_ref,
            )
        # Склад имеет приоритет (перекрывает контрагентскую запись при коллизии GUID).
        for row in fetch_all(conn, _WAREHOUSE_QUERY.format(placeholders=placeholders), tuple(chunk)):
            result[bytes(row.cw_ref)] = KsAttr(
                cw_ref=bytes(row.cw_ref),
                kind="Склад",
                name=row.name,
                business_direction=row.business_direction,
                subdivision_ref=row.subdivision_ref,
                subdivision_name=row.subdivision_name,
                subdivision_parent_ref=row.subdivision_parent_ref,
            )

    logger.info("Выгружено атрибутов КонтрагентСклад (#КСAttr): %d", len(result))
    return result
