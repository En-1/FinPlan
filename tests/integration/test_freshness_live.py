"""Интеграционные проверки свежести и as_of на живой BI (фича 003).

Скипаются без `MSSQL_HOST` (tests/conftest.py). Проверяют то, что нельзя проверить на фикстурах:
режим загрузки таблиц, работоспособность отсечки и то, что отсечка снимка обнулила бы блок.
"""

from __future__ import annotations

from datetime import timedelta

from src.config.settings import (
    load_as_of_thresholds,
)
from src.config.source_registry import REGISTRY, snapshot_tables
from src.db.connection import fetch_all
from src.db.freshness import decide_as_of, propagation_check, snapshot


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
    # REQ-1 (окно 106): окно «уже обязаны были доехать» не вырождается в пустоту на живых данных —
    # проверено вручную 2026-09-08 (счётчики в окне исчислялись сотнями тысяч строк по каждой из
    # четырёх таблиц документов); здесь закреплено как регулярный замер, а не разовый.
    empty = [r for r in results if r.documents_checked == 0]
    assert not empty, (
        "пустое окно пробы (REQ-1 требует, чтобы это было видно, а не молчаливым нулём доехавших): "
        f"{[(r.document, r.register) for r in empty]}"
    )


def test_the_probe_window_is_not_just_a_property_of_sort_order(conn) -> None:  # type: ignore[no-untyped-def]
    """A/B на одних данных (окно 106, `REQ-2`): старое (без `due_by`) и новое окно берут РАЗНЫЕ документы.

    До окна 106 доля доехавших зависела только от того, какая политика `as_of` выбрана: `latest` брала
    документы, вставленные секунды назад (свойство сортировки выборки — `docs/backlog.md`, находка
    окна 105), `strict` — то же самое случайно оказывалось старше суток. Здесь оба окна снимаются на
    ОДНОЙ живой базе, в один момент, поэтому разница объясняется исключительно границей `due_by`, а не
    состоянием загрузки или выбором политики.
    """
    from src.db import freshness as freshness_module

    reference = freshness_module.server_now(conn)
    old_due_by = reference  # эквивалент прежнего поведения: нижней границы не было вовсе (limit=0)
    new_due_by = freshness_module.propagation_due_by(reference)
    pair = freshness_module.PROPAGATION_PAIRS[0]

    old_docs = freshness_module._fresh_posted_documents(
        conn, pair.document, None, old_due_by, pair.sample_size
    )
    new_docs = freshness_module._fresh_posted_documents(
        conn, pair.document, None, new_due_by, pair.sample_size
    )
    assert len(old_docs) == pair.sample_size, "таблица документов пуста или мала — окно нечем сравнивать"
    assert len(new_docs) == pair.sample_size, (
        "новое окно пусто на живых данных — REQ-1 требует, чтобы это было ВИДНО, а не пропало молча"
    )
    old_newest = max(ins for _, ins in old_docs)
    new_newest = max(ins for _, ins in new_docs)
    assert new_newest <= new_due_by, "новое окно обязано лежать внутри границы due_by по построению"
    assert old_newest > new_due_by, (
        "старое окно обязано доставать хотя бы один документ МОЛОЖЕ границы due_by — иначе выборки "
        "совпали бы, и A/B ничего не показывает (документов между due_by и сейчас не нашлось — "
        "живые данные сегодня слишком редкие для этого зонда)"
    )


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
