"""Integration-тест: выгрузка заявок содержит только статус «Утвержден» (tasks.md T022).

Требует реальной БД — см. tests/conftest.py.
"""

from __future__ import annotations

from datetime import date

from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import get_connection
from src.extract.requests import RequestsFilter, extract_requests


def test_all_extracted_requests_have_approved_status() -> None:
    mssql_settings = load_mssql_settings()
    retry_settings = load_retry_settings()
    requests_filter = RequestsFilter(date1=date(2026, 5, 1))

    with get_connection(mssql_settings, retry_settings) as conn:
        extracted = extract_requests(conn, requests_filter)

    assert all(r.status == "approved" for r in extracted)
    assert len(extracted) > 0, "тестовый период должен содержать хотя бы одну заявку"
