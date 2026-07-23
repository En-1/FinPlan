"""Иерархии контрагентов/подразделений — spec.md FR-003/FR-013, data-model.md → сопутствующие справочники.

Переводит рекурсивный CTE `#Иер` из `Выборка.sql` (строки ~111-120): узел входит в канал, если он сам
или любой его предок (по `Родитель`) — один из корней `@ВЭД`/`@Брусов`/`@Суриков`/`@Опт`. Узел может
попасть сразу в несколько каналов (например, если `@Суриков` вложен под `@Опт` — оба подтверждены как
самостоятельные корни в `params.md`, пересечение не считается ошибкой, как и в исходном 1С-запросе).

`М1..М4` (розничные подразделения) и `ШиШ` (склад) — НЕ рекурсивные: прямое совпадение `Родитель`
(см. комментарии `Выборка.sql` DECLARE: «Подразделение.Родитель», «Склады.Родитель = &ШиШ»).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pyodbc

from src.config.resolved_params import (
    CHANNEL_FILIALY_OPT,
    CHANNEL_SETEVIKI,
    CHANNEL_VED,
    RETAIL_DEPT_CLOSED,
    RETAIL_DEPT_CLOSING_LEGAL_CHANGE,
    RETAIL_DEPT_NOT_ORDERING,
    RETAIL_DEPT_WORKING,
    WAREHOUSE_SHOP_IN_SHOP,
    WHOLESALE_ROOT,
)
from src.db.connection import fetch_all

logger = logging.getLogger("finplan")

CHANNEL_ROOT_LABELS: dict[bytes, str] = {
    WHOLESALE_ROOT: "опт",
    CHANNEL_VED: "вэд",
    CHANNEL_SETEVIKI: "сетевики",
    CHANNEL_FILIALY_OPT: "филиалы_опт",
}

RETAIL_DEPT_LABELS: dict[bytes, str] = {
    RETAIL_DEPT_CLOSED: "м1_закрытые",
    RETAIL_DEPT_NOT_ORDERING: "м2_временно_не_заказывать",
    RETAIL_DEPT_CLOSING_LEGAL_CHANGE: "м3_закрывающиеся_смена_юл",
    RETAIL_DEPT_WORKING: "м4_работающие",
}

# Рекурсивный CTE — прямой перевод #Иер из Выборка.sql (строки 111-120).
CONTRACTOR_CHANNEL_QUERY = """
;WITH h AS (
    SELECT k.Ссылка AS Node, k.Ссылка AS Root
    FROM bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] AS k
    WHERE k.Ссылка IN (?, ?, ?, ?)
    UNION ALL
    SELECT k.Ссылка, h.Root
    FROM bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] AS k
    JOIN h ON k.Родитель = h.Node
)
SELECT Node AS contractor_ref, Root AS root_ref FROM h
"""

RETAIL_DEPARTMENTS_QUERY = """
SELECT Ссылка AS department_ref, Родитель AS parent_ref
FROM bigsoft5_bi_storage.dbo.[Справочники.Подразделения]
WHERE Родитель IN (?, ?, ?, ?)
"""

SHISH_WAREHOUSES_QUERY = """
SELECT Ссылка AS warehouse_ref
FROM bigsoft5_bi_storage.dbo.[Справочники.Склады]
WHERE Родитель = ?
"""


@dataclass(frozen=True)
class ContractorChannelMembership:
    contractor_ref: bytes
    root_label: str


@dataclass(frozen=True)
class RetailDepartment:
    department_ref: bytes
    root_label: str


def extract_contractor_channel_membership(conn: pyodbc.Connection) -> list[ContractorChannelMembership]:
    """FR-013: резолв вспомогательной таблицы иерархии контрагентов по корням каналов сбыта."""
    roots = (WHOLESALE_ROOT, CHANNEL_VED, CHANNEL_SETEVIKI, CHANNEL_FILIALY_OPT)
    rows = fetch_all(conn, CONTRACTOR_CHANNEL_QUERY, roots)
    result = [
        ContractorChannelMembership(
            contractor_ref=row.contractor_ref,
            root_label=CHANNEL_ROOT_LABELS[bytes(row.root_ref)],
        )
        for row in rows
    ]
    logger.info("Выгружено строк иерархии контрагентов (каналы сбыта): %d", len(result))
    return result


def extract_retail_departments(conn: pyodbc.Connection) -> list[RetailDepartment]:
    """FR-003: подразделения розницы М1..М4 (прямое совпадение Родитель, без рекурсии)."""
    roots = (
        RETAIL_DEPT_CLOSED,
        RETAIL_DEPT_NOT_ORDERING,
        RETAIL_DEPT_CLOSING_LEGAL_CHANGE,
        RETAIL_DEPT_WORKING,
    )
    rows = fetch_all(conn, RETAIL_DEPARTMENTS_QUERY, roots)
    result = [
        RetailDepartment(
            department_ref=row.department_ref,
            root_label=RETAIL_DEPT_LABELS[bytes(row.parent_ref)],
        )
        for row in rows
    ]
    logger.info("Выгружено строк розничных подразделений (М1..М4): %d", len(result))
    return result


def extract_shish_warehouses(conn: pyodbc.Connection) -> list[bytes]:
    """FR-003: склады группы «ШиШ» (прямое совпадение Родитель)."""
    rows = fetch_all(conn, SHISH_WAREHOUSES_QUERY, (WAREHOUSE_SHOP_IN_SHOP,))
    result = [row.warehouse_ref for row in rows]
    logger.info("Выгружено складов «ШиШ»: %d", len(result))
    return result
