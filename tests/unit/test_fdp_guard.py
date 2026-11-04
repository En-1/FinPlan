"""Guard уникальности `fdp` — В1 (окно 131, замер 116 п.5): юнит-границы защиты.

`LEFT JOIN fdp` размножает строки блока пропорционально числу строк реквизита «МаркировкаПлан»
у плана: суммы мер растут молча. Вид защиты — инвариант-отказ `FdpAttributeDuplication`
(fail-fast, стиль INV-N), guard выполняется ДО основного запроса каждого блока, использующего
`fdp`. Живая мутация на реальной BI осознанно не заводится: замер 116 п.5 — 0 дублей на 8 544
планах, мутация пуста на сегодняшнем населении; поведение отказа покрыто здесь моками
(`fetch_all` с дублями) и порядком «guard раньше основного запроса».
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from src.extract.sources import fact_plan, plan_balances_src
from src.extract.sources.fact_plan import (
    FDP_DUP_GUARD_SELECT,
    FdpAttributeDuplication,
    _fdp_guard_sql,
    assert_fdp_unique_per_plan,
    fetch_fact_plan,
)
from src.models.run_metadata import PeriodParams

PLAN_A = b"\x11" * 16
PLAN_B = b"\x22" * 16

_PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 5, 1), date2=date(2026, 6, 1), date3=date(2026, 7, 1),
    today=date(2026, 7, 7), shipping_end1=date(2026, 4, 20), shipping_end2=date(2026, 9, 1),
)


# --- сборка guard-SQL из ОБЕИХ копий CTE ----------------------------------------------------------


def test_guard_sql_assembles_from_fact_plan_cte() -> None:
    """Guard блока B1/B2 собирается из `_CTE` факта плана и НЁСЁТ общий хвост единственной копии."""
    sql = _fdp_guard_sql(None)
    assert sql.lstrip().startswith("WITH fdp AS (")
    assert sql.rstrip().endswith(FDP_DUP_GUARD_SELECT.strip()), "хвост guard — общая константа, не своя строка"
    assert "HAVING COUNT(*) > 1" in sql
    assert "{cut_fdp}" not in sql and "{min_real_date}" not in sql, "шаблон обязан быть заполнен"


def test_guard_sql_assembles_from_plan_balances_fdp_copy() -> None:
    """Guard веток B9a собирается из СВОЕЙ копии CTE (`_FDP`) — проверяет ту строку населения,
    к которой присоединяются ветки B9a, а не населения соседнего блока."""
    sql = plan_balances_src._fdp_guard_sql(None)
    assert sql.lstrip().startswith("WITH fdp AS (")
    assert sql.rstrip().endswith(FDP_DUP_GUARD_SELECT.strip())
    assert "HAVING COUNT(*) > 1" in sql


def test_guard_tail_is_a_single_shared_copy() -> None:
    """Хвост guard существует в одном экземпляре: `plan_balances_src` импортирует его из
    `fact_plan`, а не держит свою строку (принцип X — копия одна)."""
    assert plan_balances_src.FDP_DUP_GUARD_SELECT is FDP_DUP_GUARD_SELECT


def test_guard_uses_the_same_cte_constant_as_the_productive_query() -> None:
    """Guard обязан проверить РОВНО ту строку населения, к которой присоединяется блок: собирается
    из того же модульного текста `_CTE`, что и продуктивный запрос, — расхождение исключено по
    построению, а не сверкой строк."""
    from src.config.onec_conventions import min_real_date_sql

    assert fact_plan._CTE.format(
        cut_fdp="", min_real_date=min_real_date_sql()
    ) in _fdp_guard_sql(None)


# --- поведение guard ------------------------------------------------------------------------------


def _dup_rows() -> list[SimpleNamespace]:
    return [
        SimpleNamespace(plan_ref=PLAN_A), SimpleNamespace(plan_ref=PLAN_B),
    ] * 3  # имитация >1 строки fdp у нескольких планов


def test_guard_raises_on_duplicate_attribute_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fact_plan, "fetch_all", lambda *a, **k: _dup_rows())
    with pytest.raises(FdpAttributeDuplication) as exc:
        assert_fdp_unique_per_plan(None, _fdp_guard_sql(None), _PERIOD)  # type: ignore[arg-type]
    assert PLAN_A.hex() in str(exc.value), "отказ обязан называть планы — иначе искать причину вслепую"
    assert "МаркировкаПлан" in str(exc.value)


def test_guard_passes_when_fdp_is_unique(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fact_plan, "fetch_all", lambda *a, **k: [])
    assert_fdp_unique_per_plan(None, _fdp_guard_sql(None), _PERIOD)  # type: ignore[arg-type]


def test_guard_runs_before_the_main_query(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guard ДО запроса: размножение обязано отказать прогон ДО того, как строки уйдут в блок."""
    calls: list[str] = []

    def fake_fetch_all(conn: object, sql: str, params: tuple[object, ...]) -> list[SimpleNamespace]:
        calls.append(sql)
        if "HAVING COUNT(*) > 1" in sql:
            return _dup_rows()  # дубль найден guard-запросом
        raise AssertionError("основной запрос исполнился раньше guard — защита опоздала")

    monkeypatch.setattr(fact_plan, "fetch_all", fake_fetch_all)
    with pytest.raises(FdpAttributeDuplication):
        fetch_fact_plan(None, _PERIOD)  # type: ignore[arg-type]
    assert calls and "HAVING COUNT(*) > 1" in calls[0]
