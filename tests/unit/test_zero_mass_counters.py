"""Счётчики тихой замены NULL-масса → 0 (А2, окно 133, реестры B6/П21 и B9a/П10).

Замена НЕ убрана (значение мер окно не меняет; замер 116: 0 таких строк на моменте) — она получила
счётчик `zero_mass_rows` по прецеденту 121-А3: подстановка нуля наблюдаема, а не «отсутствует в
данных». B6 кладёт счётчик в лог блока, B9a — в перепись блоков (`BlockCensus`) и лог.

`fetch_all` мокается в МОДУЛЕ-ВЛАДЕЛЬЦЕ каждого вызова; у пути B9a есть guard-владелец
(`fact_plan` — `assert_fdp_unique_per_plan` идёт ДО запроса, окно 131/В1) — мок обязан покрыть
и его, иначе тест ходил бы в БД (паттерн `tests/unit/test_b9b_granularity.py::_patch_fetch`).
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from src.extract.sources import balances_src, fact_plan, plan_balances_src
from src.extract.sources.balances_src import fetch_balances
from src.extract.sources.plan_balances_src import fetch_plan_balances
from src.models.run_metadata import PeriodParams

AS_OF = datetime(2026, 9, 4, 9, 1, 43)
PERIOD = PeriodParams(
    date0=date(2026, 1, 1), date1=date(2026, 6, 1), date2=date(2026, 9, 1),
    date3=date(2026, 12, 31), today=date(2026, 9, 4),
    shipping_end1=date(2026, 6, 1), shipping_end2=date(2026, 12, 31),
)


def _src_row(qty_mass: Decimal | None) -> SimpleNamespace:
    """Строка источника с общей для B6/B9a формой (лишние поля молча игнорируются, недостающие —
    именно те, что читает конструктор `TabRow`)."""
    return SimpleNamespace(
        source="Остатки", qty_pcs=Decimal(1), qty_mass=qty_mass, contract_type_ref=None,
        analytic_group_ref=None, nomenclature_ref=b"\x01", period=None, request_ref=None,
        plan_ref=None, auto_placement=None, auto_reservation=None, cw_ref=None,
        warehouse_sender_ref=None, actuality_date=None,
    )


def test_b6_zero_mass_counter_grows_on_null_mass(monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    """B6/П21: строка с NULL `qty_mass` получает в TabRow массу 0 (замена прежняя — значение мер
    не меняется), но счётчик `zero_mass_rows` в логе блока растёт ровно на число таких строк.
    Негатив: возврат к молчаливой замене (счётчик не печатается) красит тест.
    """
    monkeypatch.setattr(
        balances_src,
        "fetch_all",
        lambda _conn, _sql, _params=None: [
            _src_row(Decimal("2.5")),  # обычная строка — в счётчик не входит
            _src_row(None),            # NULL-масса → тихий ноль, поднятая в счётчик
            _src_row(None),
        ],
    )

    with caplog.at_level(logging.INFO, logger="finplan"):
        rows = fetch_balances(object(), PERIOD, AS_OF)

    assert [str(r.qty) for r in rows] == ["2.5", "0", "0"], "замена NULL→0 не менялась"
    assert "zero_mass_rows=2" in caplog.text, "тихая замена NULL-массы снова не наблюдаема"


def test_b9a_zero_mass_counter_lands_in_the_census(monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    """B9a/П10: счётчик NULL-масс ложится в перепись блоков (`BlockCensus.zero_mass_rows`) и в лог;
    B9b без NULL-строк — 0 (счётчик различает блоки, а не константа). Значение мер не меняется:
    строка с NULL получает массу 0 как и до окна 133.
    """

    def fake_fetch_all(_conn: Any, sql: str, _params: Any = None) -> list[SimpleNamespace]:
        # B9b узнаётся по CTE `WITH opn AS` (паттерн соседних тестов переписи): B9b пуст, B9a —
        # одна строка с массой и одна с NULL.
        return [] if "WITH opn AS" in sql else [_src_row(Decimal("3.0")), _src_row(None)]

    monkeypatch.setattr(plan_balances_src, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(fact_plan, "fetch_all", lambda _conn, _sql, _params=None: [])  # guard: дублей нет

    with caplog.at_level(logging.INFO, logger="finplan"):
        result = fetch_plan_balances(object(), PERIOD, AS_OF)

    census = {c.block: c.zero_mass_rows for c in result.census}
    assert census == {"B9a": 1, "B9b": 0}, "счётчик NULL-масс не дошёл до переписи блоков"
    assert [str(r.qty) for r in result.rows] == ["3.0", "0"], "замена NULL→0 не менялась"
    assert "zero_mass_rows: B9a=1, B9b=0" in caplog.text
