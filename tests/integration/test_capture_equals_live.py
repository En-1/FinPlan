"""SC-001: отчёт из захвата == отчёт из живой BI на **том же** `as_of`.

Сравнение идёт на сводной гранулярности — той самой, из которой строятся данные отчёта (контракт §3), —
и **построчно**, а не только по суммам: совпадение сумм при разном числе строк означало бы, что
расхождения компенсировали друг друга (такую дыру `formula-verifier` уже находил в фиче 003: мутация
`Поле1 > 0` → `>= 0` не меняла сумм, но давала втрое больше строк).

## Что этот тест доказывает, а что нет (уточнено гейтом 2026-08-14)

Обе стороны сворачиваются **одной и той же** функцией `fold` из одного и того же `#таб`, поэтому
равенство свёрток здесь тавтологично и само по себе ничего не доказывает. Тест ценен другим:

* **круговым обходом через файл** — левая сторона читается из сохранённого `CSV.gz`, поэтому падает при
  любой потере разрядов, порядка или значений при сериализации, то есть при неработающем регистре;
* **совпадением отпечатка** после чтения — от этого зависит идемпотентность публикации.

**Независимое** доказательство SC-001 даёт гейт `formula-verifier`: он агрегирует `#таб` собственной
реализацией и сверяет с `rows.csv.gz` — 898 строк, полное совпадение состава ключей, суммы четырёх
источников из семи бит-в-бит (`docs/data-freshness.md`, раздел независимой проверки).

## Почему сравнение имеет смысл только в момент сборки

BI переписывает значения фактовых строк **не меняя ни один `Adm*`** (замерено гейтом: за 4 часа в
население `План.Товары` под отсечкой не вставилось ни одной строки, а агрегаты изменились). Поэтому
повторное чтение живой BI на том же `as_of` через несколько часов даст положительную дельту порядка
0,05 % по `ФактБрак` — это свойство источника, а не регресс. Тест собирает захват и живую сторону в
одном прогоне; `capture-verify` предназначен для запуска сразу после захвата по той же причине.
"""

from __future__ import annotations

from datetime import date

import pytest

from src.capture.analytic_groups import load_bi_groups
from src.capture.grains import fold
from src.capture.service import build_capture, check_readiness
from src.capture.store import LocalCaptureStore
from src.config.settings import (
    CaptureProbeSettings,
    load_as_of_thresholds,
    load_mssql_settings,
    load_retry_settings,
)
from src.db.connection import get_connection
from src.models.run_metadata import PeriodParams
from src.transform.context import load_context
from src.transform.report_from_capture import build_pivot, compare_pivots
from src.transform.sources import build_tab
from tests.integration.test_capture_live import REGISTER_GROUPS_SNAPSHOT

pytestmark = pytest.mark.data_dependent
# Та же фикстура `build_capture` (через `saved_capture`), тот же риск INV-9 по данным BI, не по коду —
# не гейтит MR (см. `test_capture_live.py`, docs/backlog.md).

PERIOD = PeriodParams(
    date0=date(2018, 10, 1),
    date1=date(2026, 6, 1),
    date2=date(2026, 7, 1),
    date3=date(2026, 8, 1),
    today=date(2026, 8, 14),
    shipping_end1=date(2026, 5, 20),
    shipping_end2=date(2026, 10, 1),
)
FAST_PROBE = CaptureProbeSettings(interval_seconds=1.0, attempts=3, deadline_minutes=5.0)


@pytest.fixture(scope="module")
def saved_capture(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    """Собрать захват и сохранить его — дальше читаем **из хранилища**, а не из памяти.

    Круговой обход через файл принципиален: он проверяет и сериализацию. Сравнение объектов в памяти
    прошло бы даже при неверной записи `CSV.gz`, то есть при неработающем регистре.
    """
    thresholds = load_as_of_thresholds(None, None)
    store = LocalCaptureStore(tmp_path_factory.mktemp("captures"))
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        readiness, decision, freshness = check_readiness(
            conn, FAST_PROBE, thresholds, period_end=PERIOD.date3
        )
        if readiness.overall == "failed":
            pytest.skip(
                "готовность BI не подтверждена: "
                + "; ".join(f"{c.name}: {c.detail}" for c in readiness.failures)
            )
        tab = build_tab(
            conn, PERIOD, decision.as_of, placement_from_docs=False, request_source="itogi"
        )
        result = build_capture(
            conn, REGISTER_GROUPS_SNAPSHOT, tab, "summary", decision, freshness, thresholds,
            readiness, applied_as_of=decision.as_of,
        )
        meta = store.save(result.meta, result.rows)

        # Живая сторона — тот же `#таб` на том же `as_of`, свёрнутый теми же функциями.
        # Тот же момент, что у захвата: иначе сверка смешивает срезы внутри одного
        # сравнения (принцип IX).
        ctx = load_context(conn, tab, decision.as_of)
        groups = load_bi_groups(conn, {r.analytic_group_ref for r in tab if r.analytic_group_ref})
        live_rows = fold(tab, ctx, groups, "summary").rows

    return store, meta, live_rows


def test_report_from_capture_equals_report_from_live(saved_capture) -> None:  # type: ignore[no-untyped-def]
    store, meta, live_rows = saved_capture
    from_capture = build_pivot(store.rows(meta), meta.grain)
    from_live = build_pivot(live_rows, meta.grain)

    diffs = compare_pivots(from_capture, from_live)
    assert not diffs, "расхождения: " + "; ".join(str(d) for d in diffs[:10])


def test_row_counts_match(saved_capture) -> None:  # type: ignore[no-untyped-def]
    """Число строк сверяется отдельно: суммы могут совпасть при разном составе."""
    store, meta, live_rows = saved_capture
    assert len(build_pivot(store.rows(meta), meta.grain)) == len(build_pivot(live_rows, meta.grain))


def test_measures_survive_serialization_exactly(saved_capture) -> None:  # type: ignore[no-untyped-def]
    """Меры проходят `CSV.gz` без потери разрядов — иначе регистр молча округлял бы массу.

    `mass_fine_g` (окно 110, Э1-Б) добавлена сюда по находке `/speckit-verify` (2026-09-24):
    `store._record_to_row` не читал эту меру обратно, хотя `write_rows_csv_gz` её уже писал — round-trip
    молча терял опубликованное число (маскировалось тем, что этот модуль сегодня скипается по
    свежести `as_of`, поэтому и код-набор, и набор данных оставались зелёными).
    """
    store, meta, live_rows = saved_capture
    restored = store.rows(meta)
    assert sum(r.qty_pcs for r in restored) == sum(r.qty_pcs for r in live_rows)
    assert sum(r.mass_g for r in restored) == sum(r.mass_g for r in live_rows)
    assert sum(r.mass_fine_g for r in restored) == sum(r.mass_fine_g for r in live_rows)


def test_fingerprint_matches_after_round_trip(saved_capture) -> None:  # type: ignore[no-untyped-def]
    """SC-008: отпечаток восстановленных строк тот же — значит повтор публикации будет распознан."""
    from src.capture.fingerprint import fingerprint

    store, meta, _ = saved_capture
    assert fingerprint(store.rows(meta), meta.grain) == meta.fingerprint
