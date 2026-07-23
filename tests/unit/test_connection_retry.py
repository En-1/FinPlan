"""Unit-тест retry-политики подключения (FR-011a) — найдено отсутствующим на /speckit-verify.

Мокает `pyodbc.connect`, не трогает реальную БД.
"""

from __future__ import annotations

import pyodbc
import pytest

from src.config.settings import MssqlConnectionSettings, RetrySettings
from src.db.connection import connect_with_retry

SETTINGS = MssqlConnectionSettings(host="h", user="u", password="p", database="d")
# min=1 в wait_exponential — минимум 1с ожидания; backoff_seconds маленький, чтобы тест был быстрым.
FAST_RETRY = RetrySettings(attempts=3, backoff_seconds=0.01)


def test_succeeds_after_transient_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def flaky_connect(*_args: object, **_kwargs: object) -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise pyodbc.Error("08001", "временная недоступность источника")
        return "OK"

    monkeypatch.setattr(pyodbc, "connect", flaky_connect)

    result = connect_with_retry(SETTINGS, FAST_RETRY)

    assert result == "OK"
    assert calls["n"] == 3  # 2 неудачные попытки + 1 успешная, в пределах attempts=3


def test_raises_after_exhausting_attempts_no_partial_result(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def always_fails(*_args: object, **_kwargs: object) -> str:
        calls["n"] += 1
        raise pyodbc.Error("08001", "источник недоступен")

    monkeypatch.setattr(pyodbc, "connect", always_fails)

    with pytest.raises(pyodbc.Error):
        connect_with_retry(SETTINGS, FAST_RETRY)

    assert calls["n"] == FAST_RETRY.attempts  # ровно attempts попыток, не больше и не меньше
