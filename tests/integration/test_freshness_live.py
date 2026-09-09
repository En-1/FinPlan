"""Интеграционные проверки свежести и as_of на живой BI (фича 003).

Скипаются без `MSSQL_HOST` (tests/conftest.py). Проверяют то, что нельзя проверить на фикстурах:
режим загрузки таблиц, работоспособность отсечки и то, что отсечка снимка обнулила бы блок.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from src.config.settings import (
    load_as_of_thresholds,
)
from src.config.source_registry import REGISTRY, snapshot_tables
from src.db.connection import fetch_all
from src.db.freshness import (
    decide_as_of,
    propagation_check,
    propagation_due_by,
    propagation_timeliness,
    snapshot,
)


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


@pytest.mark.data_dependent
def test_the_blocking_probe_does_not_fire_on_healthy_data(conn) -> None:  # type: ignore[no-untyped-def]
    """`must_fix` 1 круга 1: блокирующая проба НЕ обязана краснеть на здоровых данных.

    Замер круга 1 (оба гейта независимо): на населении «старше периода батча» с предикатом
    «жива сейчас» пара резерва давала **0/20** и роняла захват, хотя данные здоровы — те же двадцать
    документов имели строки в регистре, просто мягко удалённые
    (`docs/gates/106-verify.md`/`106-review.md`, must_fix 1). Проба живости вернулась на передний край
    загрузки, и здесь это закреплено на живых данных: ни одна пара не даёт блокирующего нуля.

    Тест **правомерно краснеет**, если загрузка BI действительно встала — это и есть предмет пробы;
    тогда красное означает состояние источника, а не дефект кода (и об этом же скажет `propagation`
    в вердикте готовности).

    **Разделение (окно 107, решение владельца 2026-09-09):** это утверждение сидело на двух стульях —
    свойство МЕХАНИЗМА (живость не блокирует на здоровых данных) и свойство СЕГОДНЯШНИХ ДАННЫХ (BI
    сейчас здорова). Первое теперь под тестом и без BI —
    `tests/unit/test_propagation_probe_window.py::test_the_blocking_probe_does_not_fire_on_a_healthy_fixture`.
    Здесь остаётся второе, поэтому тест — `data_dependent`: он не гейтит MR и красное в нём означает
    состояние источника, а не код.
    """
    freshness = snapshot(conn)
    decision = decide_as_of(freshness, "strict", load_as_of_thresholds())
    results = propagation_check(conn, decision.as_of)
    blocking = [r for r in results if r.documents_checked > 0 and r.documents_with_movements == 0]
    assert not blocking, (
        "блокирующая проба даёт ноль доехавших: "
        + "; ".join(
            f"{r.document} → {r.register}: {r.documents_with_movements}/{r.documents_checked}"
            for r in blocking
        )
    )


def test_liveness_and_timeliness_measure_different_things(conn) -> None:  # type: ignore[no-untyped-def]
    """A/B на одних данных (окно 106, `REQ-2`): две пробы берут РАЗНЫЕ документы и РАЗНЫЙ предикат.

    Оба прогона идут через **продуктивные** пути (`propagation_check` и `propagation_timeliness`) на
    одной живой базе в один момент, поэтому разница объясняется самими пробами, а не состоянием
    загрузки и не выбором политики (`docs/gates/106-verify.md`, must_fix 3: проверка, не проходящая
    через продуктивный путь, гейтом не является).

    До окна 106 доля доехавших была свойством выбора политики `as_of`: `latest` брала документы,
    вставленные секунды назад (`0/20` — свойство сортировки, `docs/backlog.md`, находка окна 105),
    `strict` — то же самое, случайно оказавшееся старше суток.
    """
    freshness = snapshot(conn)
    decision = decide_as_of(freshness, "strict", load_as_of_thresholds())

    liveness = propagation_check(conn, decision.as_of)
    probe = propagation_timeliness(conn, decision.as_of)

    assert decision.as_of is not None
    assert probe.due_by == propagation_due_by(decision.as_of), "срок посчитан не тем, чем объявлено"
    assert len(probe.results) == len(liveness) == 5

    # Население РАЗНОЕ: у своевременности старейший недоехавший (если есть) обязан лежать не новее
    # срока — это гарантия выборки; у живости такой границы нет вовсе.
    for r in probe.results:
        if r.oldest_missing is not None:
            assert r.oldest_missing <= probe.due_by, (
                f"{r.document} → {r.register}: проба своевременности взяла документ моложе срока — "
                "окно не применено"
            )

    # REQ-1: окно «уже обязаны были доехать» не вырождается в пустоту на живых данных. Замер
    # 2026-09-08: подходящих строк от 140 116 до 2 140 376 по каждой из четырёх таблиц документов.
    empty = [r for r in probe.results if r.documents_checked == 0]
    assert not empty, (
        "пустое окно пробы своевременности (REQ-1 требует, чтобы это было видно, а не молчаливым "
        f"нулём доехавших): {[(r.document, r.register) for r in empty]}"
    )

    # Предикат РАЗНЫЙ, и на живых данных это видно по паре резерва: «существовала когда-либо»
    # обязано быть не хуже, чем «жива сейчас», на ОДНОМ и том же вопросе о доезде.
    arrived_timeliness = {(r.document, r.register): r.documents_with_movements for r in probe.results}
    assert any(v > 0 for v in arrived_timeliness.values()), (
        "ни одна пара своевременности не нашла доехавших движений — предикат «существовала» перестал "
        f"работать: {arrived_timeliness}"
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
