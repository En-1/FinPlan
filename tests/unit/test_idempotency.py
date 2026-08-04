"""Идемпотентность по входам: один `as_of` → один и тот же запрос (SC-002, FR-004).

Полная проверка «два прогона дают идентичный результат» выполняется на живой БД (см. запись замера в
`docs/data-freshness.md`, раздел фичи 003). Здесь фиксируется её необходимое условие, которое можно
проверить без БД: построение SQL детерминировано и полностью определяется `as_of` — никакого «сейчас»
внутри запросов нет. Если в отсечку просочится `datetime.now()`, этот тест упадёт.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from src.extract.sources.balances_src import build_balances_sql
from src.extract.sources.plan_balances_src import build_b9a_sql

AS_OF = datetime(2026, 8, 4, 8, 9, 43)
OTHER = datetime(2026, 8, 4, 8, 9, 44)


@pytest.mark.parametrize("request_source", ["itogi", "moves", "itogi_plus_delta"])
def test_b6_sql_is_byte_identical_for_same_as_of(request_source: str) -> None:
    first = build_balances_sql(AS_OF, placement_from_docs=False, request_source=request_source)
    second = build_balances_sql(AS_OF, placement_from_docs=False, request_source=request_source)
    assert first == second


def test_b6_sql_differs_for_different_as_of() -> None:
    """Обратная сторона: as_of реально попадает в запрос, а не игнорируется."""
    assert build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi") != (
        build_balances_sql(OTHER, placement_from_docs=False, request_source="itogi")
    )


@pytest.mark.parametrize("from_docs", [False, True])
def test_b9a_sql_is_byte_identical_for_same_as_of(from_docs: bool) -> None:
    assert build_b9a_sql(AS_OF, from_docs=from_docs) == build_b9a_sql(AS_OF, from_docs=from_docs)


def test_sql_contains_no_wall_clock_functions() -> None:
    """В запросах блоков не должно быть SYSDATETIME/GETDATE — иначе прогон невоспроизводим."""
    for sql in (
        build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi"),
        build_balances_sql(AS_OF, placement_from_docs=True, request_source="itogi_plus_delta"),
        build_b9a_sql(AS_OF, from_docs=False),
        build_b9a_sql(AS_OF, from_docs=True),
    ):
        upper = sql.upper()
        assert "SYSDATETIME" not in upper
        assert "GETDATE" not in upper
        assert "CURRENT_TIMESTAMP" not in upper
