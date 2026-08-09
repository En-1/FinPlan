"""Интеграционные проверки свежести и as_of на живой BI (фича 003).

Скипаются без `MSSQL_HOST` (tests/conftest.py). Проверяют то, что нельзя проверить на фикстурах:
режим загрузки таблиц, работоспособность отсечки и то, что отсечка снимка обнулила бы блок.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from src.config.settings import (
    load_as_of_thresholds,
    load_mssql_settings,
    load_retry_settings,
)
from src.config.source_registry import REGISTRY, snapshot_tables
from src.db.connection import fetch_all, get_connection
from src.db.freshness import decide_as_of, propagation_check, snapshot


@pytest.fixture(scope="module")
def conn():  # type: ignore[no-untyped-def]
    with get_connection(load_mssql_settings(), load_retry_settings()) as c:
        yield c


def test_snapshot_covers_whole_registry(conn) -> None:  # type: ignore[no-untyped-def]
    freshness = snapshot(conn)
    assert {f.table for f in freshness} == {t.name for t in REGISTRY}
    assert all(f.vintage is None or f.vintage <= f.measured_at for f in freshness)


def test_as_of_is_not_dragged_down_by_dictionaries(conn) -> None:  # type: ignore[no-untyped-def]
    """Справочники отстают на месяцы; as_of обязан определяться фактовыми таблицами (research §1)."""
    freshness = snapshot(conn)
    decision = decide_as_of(freshness, "strict", load_as_of_thresholds())
    assert decision.as_of is not None
    stalest_dimension = min(
        (f.vintage for f in freshness if not f.in_as_of and f.vintage is not None),
        default=None,
    )
    if stalest_dimension is not None:
        assert decision.as_of > stalest_dimension
    assert all(t not in decision.limiting_tables for t in ("Справочники.КлассификаторВидовПланов",))


def test_snapshot_tables_really_are_single_vintage(conn) -> None:  # type: ignore[no-untyped-def]
    """Обоснование запрета отсечки: у снимка одно значение AdmInserted на всю таблицу (research §1)."""
    for table in snapshot_tables():
        row = fetch_all(
            conn,
            f"SELECT COUNT(DISTINCT AdmInserted) AS n FROM bigsoft5_bi_storage.dbo.[{table.name}]",
        )[0]
        assert row.n == 1, f"{table.name}: режим загрузки изменился ({row.n} значений AdmInserted)"


def test_cutting_a_snapshot_would_empty_it(conn) -> None:  # type: ignore[no-untyped-def]
    """Прямое доказательство: `AdmInserted <= as_of` на снимке даёт 0 строк — блок стал бы пустым."""
    freshness = snapshot(conn)
    decision = decide_as_of(freshness, "strict", load_as_of_thresholds())
    assert decision.as_of is not None
    for table in snapshot_tables():
        vintage = next(f.vintage for f in freshness if f.table == table.name)
        if vintage is None or vintage <= decision.as_of:
            continue
        row = fetch_all(
            conn,
            f"SELECT COUNT(*) AS n FROM bigsoft5_bi_storage.dbo.[{table.name}] "
            "WHERE AdmInserted <= ?",
            (decision.as_of,),
        )[0]
        assert row.n == 0, (
            f"{table.name}: ожидалось, что отсечка по as_of обнулит снимок — иначе обоснование "
            "запрета отсечки требует пересмотра"
        )


def test_propagation_check_runs_for_every_pair(conn) -> None:  # type: ignore[no-untyped-def]
    freshness = snapshot(conn)
    decision = decide_as_of(freshness, "strict", load_as_of_thresholds())
    results = propagation_check(conn, decision.as_of)
    assert len(results) == 5
    assert all(r.status in ("ok", "lag", "no_data") for r in results)
    # Заявки в BI доезжают надёжно — это наблюдалось во всех замерах; если сломается, узнаем здесь.
    zayavka = next(r for r in results if r.document == "Документы.Заявка")
    assert zayavka.documents_checked > 0


def test_recheck_tolerates_ordinary_arrivals(conn) -> None:  # type: ignore[no-untyped-def]
    """Догрузки в инкрементальные таблицы не роняют прогон: отсечка их уже отфильтровала (правило 11)."""
    from src.db.freshness import recheck

    start = snapshot(conn)
    shifted = tuple(
        f if not f.is_rollbackable or not f.in_as_of or f.vintage is None
        else type(f)(
            table=f.table, kind=f.kind, vintage=f.vintage - timedelta(minutes=5),
            measured_at=f.measured_at, blocks=f.blocks, in_as_of=f.in_as_of,
            load_mode=f.load_mode, note=f.note,
            last_touch=None if f.last_touch is None else f.last_touch - timedelta(minutes=5),
        )
        for f in start
    )
    # «Старт» с более ранними метками = имитация того, что за время прогона строки добавились.
    recheck(conn, shifted)
