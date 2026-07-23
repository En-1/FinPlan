"""Integration-тест: иерархии контрагентов/подразделений и обороты размещений (C1/C2 из /speckit-analyze).

Требует реальной БД — см. tests/conftest.py.
"""

from __future__ import annotations

from datetime import date

from src.config.resolved_params import WHOLESALE_ROOT
from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import get_connection
from src.extract.hierarchies import (
    extract_contractor_channel_membership,
    extract_retail_departments,
    extract_shish_warehouses,
)
from src.extract.turnovers import extract_plan_turnovers


def test_contractor_channel_membership_includes_root_itself() -> None:
    mssql_settings = load_mssql_settings()
    retry_settings = load_retry_settings()

    with get_connection(mssql_settings, retry_settings) as conn:
        members = extract_contractor_channel_membership(conn)

    assert len(members) > 0
    # Корень «оптовая торговля» сам входит в свой канал (seed-строка рекурсивного CTE).
    assert any(m.contractor_ref == WHOLESALE_ROOT and m.root_label == "опт" for m in members)


def test_retail_departments_and_shish_warehouses_resolve() -> None:
    mssql_settings = load_mssql_settings()
    retry_settings = load_retry_settings()

    with get_connection(mssql_settings, retry_settings) as conn:
        departments = extract_retail_departments(conn)
        warehouses = extract_shish_warehouses(conn)

    assert len(departments) > 0
    assert len(warehouses) > 0


def test_plan_turnovers_extraction() -> None:
    mssql_settings = load_mssql_settings()
    retry_settings = load_retry_settings()

    with get_connection(mssql_settings, retry_settings) as conn:
        turnovers = extract_plan_turnovers(conn, date(2026, 5, 1), date(2026, 8, 1))

    assert isinstance(turnovers, list)
