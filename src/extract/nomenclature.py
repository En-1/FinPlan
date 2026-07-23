"""Номенклатура — spec.md FR-003, data-model.md → Номенклатура.

Найдено на `/speckit-verify` (2026-07-23): атрибуты номенклатуры использовались только внутри
JOIN-фильтров (`extract/plans.py`, `extract/corrections.py`), но сама номенклатура не выгружалась как
самостоятельный справочник, хотя FR-003/data-model.md явно требуют её как выгружаемую сущность.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pyodbc

from src.db.connection import fetch_all

logger = logging.getLogger("finplan")

# SQL Server ограничивает запрос ~2100 параметрами — при десятках тысяч различных GUID номенклатуры
# (типично для месячного периода) IN (?,?,...) на весь набор сразу превысил бы лимит и падал с
# нечитаемой ошибкой "COUNT field incorrect" (найдено при живом прогоне). Бьём на батчи.
_BATCH_SIZE = 1000

NOMENCLATURE_QUERY = """
SELECT
    Ссылка              AS nomenclature_ref,
    ТипНоменклатуры       AS nomenclature_type_ref,
    НоменклатурнаяГруппа  AS nomenclature_group_ref,
    ОсновнойПоставщик     AS main_supplier_ref,
    ОсновнойМеталл        AS main_metal_ref,
    СредняяМасса          AS average_weight
FROM bigsoft5_bi_storage.dbo.[Справочники.Номенклатура]
WHERE Ссылка IN ({placeholders})
"""


@dataclass(frozen=True)
class NomenclatureRow:
    nomenclature_ref: bytes
    nomenclature_type_ref: bytes | None
    nomenclature_group_ref: bytes | None
    main_supplier_ref: bytes | None
    main_metal_ref: bytes | None
    average_weight: float | None


def _fetch_batch(conn: pyodbc.Connection, refs: list[bytes]) -> list[NomenclatureRow]:
    placeholders = ", ".join("?" for _ in refs)
    query = NOMENCLATURE_QUERY.format(placeholders=placeholders)
    rows = fetch_all(conn, query, tuple(refs))
    return [
        NomenclatureRow(
            nomenclature_ref=row.nomenclature_ref,
            nomenclature_type_ref=row.nomenclature_type_ref,
            nomenclature_group_ref=row.nomenclature_group_ref,
            main_supplier_ref=row.main_supplier_ref,
            main_metal_ref=row.main_metal_ref,
            average_weight=float(row.average_weight) if row.average_weight is not None else None,
        )
        for row in rows
    ]


def extract_nomenclature(conn: pyodbc.Connection, nomenclature_refs: set[bytes]) -> list[NomenclatureRow]:
    """Выгрузить атрибуты номенклатуры (FR-003) для набора GUID, встретившихся в планах/заявках.

    Батчируется по `_BATCH_SIZE`, т.к. набор различных GUID за плановый период может достигать
    десятков тысяч — существенно больше лимита параметров SQL Server на один запрос.
    """
    if not nomenclature_refs:
        return []

    refs = list(nomenclature_refs)
    result: list[NomenclatureRow] = []
    for start in range(0, len(refs), _BATCH_SIZE):
        result.extend(_fetch_batch(conn, refs[start : start + _BATCH_SIZE]))

    logger.info("Выгружено строк номенклатуры (справочник): %d", len(result))
    return result
