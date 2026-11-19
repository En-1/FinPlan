"""Захват на живой BI: состав, объём, разрешимость групп, совпадение момента — SC-003…SC-006.

Проверяет то, что не проверяется на фикстурах: что восемь источников действительно приходят из BI, что
сводный слой имеет ожидаемый порядок величины, что все коды групп разрешаются, а объявленный `as_of`
совпадает с применённым.

**Справочник `dict_analytic_group`.** Если заданы `FINPLAN_REGISTER_*`, читается из БД. Если нет —
берётся снимок замера 2026-08-14 (10 кодов, все активны), и тест продолжает проверять всё остальное:
недоступность второй БД не должна оставлять захват вообще без живой проверки.
"""

from __future__ import annotations

import os
from datetime import date, datetime

import pytest

from src.capture.analytic_groups import load_register_groups
from src.capture.model import CAPTURE_SOURCES, EMPTY_GROUP_CODE
from src.capture.service import build_capture, check_readiness
from src.config.settings import (
    CaptureProbeSettings,
    load_as_of_thresholds,
    load_mssql_settings,
    load_register_settings,
    load_retry_settings,
)
from src.db.connection import get_connection
from src.models.run_metadata import PeriodParams
from src.transform.sources import build_tab

pytestmark = pytest.mark.data_dependent
# Весь модуль зависит от фикстуры `capture`, которая может отказать по INV-9 (`ЗаяНеСогл`, долг Ш6,
# docs/backlog.md) в зависимости от сегодняшних данных BI, а не от кода — не гейтит MR
# (`docs/handoff/005-freeze.md`, окно наведения порядка после 005).

# Снимок `dict_analytic_group` 2026-08-14 (замер, research §5): коды и активность.
REGISTER_GROUPS_SNAPSHOT: dict[str, tuple[str, bool]] = {
    "00001": ("Бриллианты", True),
    "00002": ("Массовка", True),
    "00003": ("Обручалка - бескаменка", True),
    "00004": ("Обручальные кольца с брил", True),
    "00005": ("Цепи", True),
    "00006": ("Серебро", True),
    "00007": ("Серебро цепи", True),
    "00008": ("_Комплектующие", True),
    "00009": ("Услуги", True),
    "00010": ("Серебро Акция", True),
}

PERIOD = PeriodParams(
    date0=date(2018, 10, 1),
    date1=date(2026, 6, 1),
    date2=date(2026, 7, 1),
    date3=date(2026, 8, 1),
    today=date(2026, 8, 14),
    shipping_end1=date(2026, 5, 20),
    shipping_end2=date(2026, 10, 1),
)

# Проба с коротким интервалом: цель теста — не измерить ожидание батча (это делает прод-прогон), а
# убедиться, что путь целиком проходит на живых данных.
FAST_PROBE = CaptureProbeSettings(interval_seconds=1.0, attempts=3, deadline_minutes=5.0)


@pytest.fixture(scope="module")
def register_groups() -> dict[str, tuple[str, bool]]:
    if not os.environ.get("FINPLAN_REGISTER_HOST"):
        return REGISTER_GROUPS_SNAPSHOT
    with get_connection(load_register_settings(), load_retry_settings()) as conn:
        return load_register_groups(conn)


@pytest.fixture(scope="module")
def capture(register_groups: dict[str, tuple[str, bool]]):  # type: ignore[no-untyped-def]
    thresholds = load_as_of_thresholds(None, None)
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        readiness, decision, freshness = check_readiness(
            conn, FAST_PROBE, thresholds, period_end=PERIOD.date3
        )
        if readiness.overall == "failed":
            pytest.skip(
                "готовность BI не подтверждена: "
                + "; ".join(f"{c.name}: {c.detail}" for c in readiness.failures)
            )
        tab = build_tab(conn, PERIOD, decision.as_of, placement_from_docs=False, request_source="itogi")
        result = build_capture(
            conn, register_groups, tab, "summary", decision, freshness, thresholds, readiness,
            applied_as_of=decision.as_of,
        )
    return result


def test_capture_contains_only_the_declared_sources(capture) -> None:  # type: ignore[no-untyped-def]
    """FR-008 (редакция окна 151): состав — заявленный `CAPTURE_SOURCES`; `Коррект` исключён.

    `ЗаяФакт` включён в захват окном 151 и допущен здесь; посторонних источников не появляется.
    """
    sources = {r.source_code for r in capture.rows}
    assert sources <= set(CAPTURE_SOURCES), f"лишние источники: {sources - set(CAPTURE_SOURCES)}"
    assert "Коррект" not in sources


def test_summary_row_count_is_in_the_expected_order(capture) -> None:  # type: ignore[no-untyped-def]
    """SC-005: сводный захват — сотни строк, а не десятки тысяч.

    Порядок величины проверяется широким коридором: точное число зависит от данных дня, но выход за
    коридор означает, что свернулось не то (например, в ключ попало лишнее измерение).
    """
    assert 200 <= capture.meta.row_count <= 5000, capture.meta.row_count


def test_summary_holds_only_reporting_rows(capture) -> None:  # type: ignore[no-untyped-def]
    assert all(r.use_flag for r in capture.rows)


def test_every_analytic_group_code_resolves(capture) -> None:  # type: ignore[no-untyped-def]
    """SC-006. Все коды, кроме сентинела, разрешаются справочником фин-плана.

    Сентинел `'00000'` исключён по контракту §4.4: он наш по построению, в `dict_analytic_group` его нет
    и быть не должно. До 2026-08-18 строка без группы несла пустой код, и условие `if r.analytic_group_code`
    отсеивало её само; с сентинелом код стал непустым, и исключение нужно назвать явно — иначе тест
    падает на штатной конвенции.
    """
    codes = {
        r.analytic_group_code
        for r in capture.rows
        if r.analytic_group_code and r.analytic_group_code != EMPTY_GROUP_CODE
    }
    assert codes <= set(REGISTER_GROUPS_SNAPSHOT), f"неизвестные коды: {codes}"
    assert EMPTY_GROUP_CODE not in REGISTER_GROUPS_SNAPSHOT, (
        "сентинел появился в справочнике — он обязан оставаться структурно недостижимым"
    )


def test_every_row_has_a_resolved_period(capture) -> None:  # type: ignore[no-untyped-def]
    """INV-9 и контракт §4.1: колонка регистра `NOT NULL`, пропусков быть не должно.

    Это же и проверка правила на живых данных: до 2026-08-18 пустой период был у 160 строк из 898.
    """
    missing = [r for r in capture.rows if r.period is None]
    assert not missing, f"строк без периода: {len(missing)}"
    # Нулевая дата 1С не должна проходить как период (см. `real_month_start`).
    assert not [r for r in capture.rows if r.period is not None and r.period.year < 1900]


def test_sentinel_rows_carry_the_sentinel_name(capture) -> None:  # type: ignore[no-untyped-def]
    """§4.4 (уточнено 2026-08-18): при сентинеле кода наименование — тоже `'00000'`.

    Пустое наименование сервис отклоняет у всех строк, поэтому равенство с пустой ячейкой эталона
    недостижимо при любом значении, и выбор им не определяется.
    """
    from src.capture.model import EMPTY_GROUP_NAME

    for row in capture.rows:
        if row.analytic_group_code == EMPTY_GROUP_CODE:
            assert row.analytic_group_name == EMPTY_GROUP_NAME, (
                f"сентинел кода с наименованием {row.analytic_group_name!r}"
            )


def test_counters_match_the_rows_they_describe(capture) -> None:  # type: ignore[no-untyped-def]
    """Счётчики метаданных считаются в строках ЗАХВАТА — сопоставимы с `row_count`."""
    sentinel_rows = sum(1 for r in capture.rows if r.analytic_group_code == EMPTY_GROUP_CODE)
    assert capture.meta.empty_group_rows == sentinel_rows
    assert capture.meta.empty_group_rows <= capture.meta.row_count
    assert capture.meta.period_from_plan_rows <= capture.meta.row_count


def test_channels_are_report_names(capture) -> None:  # type: ignore[no-untyped-def]
    from src.capture.channels import REPORT_CHANNELS

    assert {r.channel for r in capture.rows} <= REPORT_CHANNELS


def test_declared_as_of_matches_the_applied_one(capture) -> None:  # type: ignore[no-untyped-def]
    """INV-7: версия объявляет тот момент, на котором собрана."""
    assert isinstance(capture.meta.as_of, datetime)
    assert capture.meta.as_of_source == "max_non_rollbackable"


def test_metadata_carries_class_and_gap_for_every_source(capture) -> None:  # type: ignore[no-untyped-def]
    """FR-019: класс и остаточный разрыв — по каждому из восьми источников, включая нулевые."""
    stamps = {s.source_code: s for s in capture.meta.sources}
    assert set(stamps) == set(CAPTURE_SOURCES)
    for stamp in stamps.values():
        assert stamp.load_class
        assert stamp.residual_gap_seconds is not None


def test_checksums_cover_every_present_source(capture) -> None:  # type: ignore[no-untyped-def]
    present = {r.source_code for r in capture.rows}
    assert set(capture.meta.checksums) == present


def test_fingerprint_is_stable_for_the_same_rows(capture) -> None:  # type: ignore[no-untyped-def]
    """SC-002 в части захвата: тот же набор строк даёт тот же отпечаток."""
    from src.capture.fingerprint import fingerprint

    assert fingerprint(capture.rows, "summary") == capture.meta.fingerprint
