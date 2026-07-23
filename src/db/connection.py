"""Подключение к bigsoft5_bi_storage (MSSQL) с retry при временной недоступности источника.

FR-011a / research.md §3: до N попыток с экспоненциальным бэкоффом перед тем, как прогон завершается
ошибкой целиком. Частичный результат никогда не возвращается вызывающему коду — либо соединение
установлено, либо исключение поднимается после исчерпания попыток (см. tenacity `reraise=True`).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pyodbc
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from src.config.settings import MssqlConnectionSettings, RetrySettings

logger = logging.getLogger("finplan")


def _build_connection_string(settings: MssqlConnectionSettings) -> str:
    return (
        f"DRIVER={{{settings.odbc_driver}}};"
        f"SERVER={settings.host};"
        f"DATABASE={settings.database};"
        f"UID={settings.user};"
        f"PWD={settings.password};"
        # Внутренний сервер mcp-БД использует сертификат без публичного CA — доверяем ему явно
        # (обнаружено на живой проверке T042; тот же сервер, что и в .mcp.json для mssql MCP).
        "Encrypt=yes;TrustServerCertificate=yes;"
    )


def connect_with_retry(
    settings: MssqlConnectionSettings, retry_settings: RetrySettings
) -> pyodbc.Connection:
    """Открыть соединение с retry. Поднимает исключение после исчерпания попыток (без partial result)."""

    @retry(
        stop=stop_after_attempt(retry_settings.attempts),
        wait=wait_exponential(multiplier=retry_settings.backoff_seconds, min=1, max=60),
        retry=retry_if_exception_type(pyodbc.Error),
        reraise=True,
    )
    def _connect() -> pyodbc.Connection:
        logger.info("Подключение к %s/%s...", settings.host, settings.database)
        return pyodbc.connect(_build_connection_string(settings), timeout=30)

    try:
        return _connect()
    except pyodbc.Error:
        logger.error(
            "Источник недоступен после %d попыток — прогон завершается ошибкой без частичного результата",
            retry_settings.attempts,
        )
        raise


@contextmanager
def get_connection(
    settings: MssqlConnectionSettings, retry_settings: RetrySettings
) -> Iterator[pyodbc.Connection]:
    conn = connect_with_retry(settings, retry_settings)
    try:
        yield conn
    finally:
        conn.close()


def fetch_all(conn: pyodbc.Connection, query: str, params: tuple[Any, ...] = ()) -> list[pyodbc.Row]:
    """Выполнить один SELECT и вернуть все строки (read-only, FR-011)."""
    cursor = conn.cursor()
    try:
        cursor.execute(query, params)
        rows: list[pyodbc.Row] = cursor.fetchall()
        return rows
    finally:
        cursor.close()
