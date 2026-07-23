"""Общие фикстуры/маркеры для тестов ФинПлан (testing-baseline.md).

Интеграционные тесты (tests/integration/) требуют реальной БД (MSSQL_HOST и т.п. в окружении) —
на CI без доступа к тестовой выборке они скипаются, а не падают, чтобы `pytest` оставался зелёным
локально и на форке без секретов (docs/process/testing-baseline.md).
"""

from __future__ import annotations

import os

import pytest
from dotenv import load_dotenv

load_dotenv()  # .env локально даёт MSSQL_HOST и т.п. до сбора тестов (см. ниже)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get("MSSQL_HOST"):
        return  # окружение с БД настроено — интеграционные тесты выполняются
    skip_integration = pytest.mark.skip(
        reason="MSSQL_HOST не задан — интеграционный тест пропущен (нужна тестовая выборка БД)"
    )
    for item in items:
        if "integration" in str(item.fspath).replace("\\", "/"):
            item.add_marker(skip_integration)
