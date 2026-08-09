"""Контракт метаданных прогона: as_of и свежесть в аудите (FR-015, FR-025, FR-026)."""

from __future__ import annotations

from datetime import date, datetime

from src.models.freshness import AsOfDecision, PropagationResult, SourceFreshness, SourceGap
from src.models.run_metadata import PeriodParams, RunMetadata

NOW = datetime(2026, 8, 4, 12, 6, 46)
AS_OF = datetime(2026, 8, 4, 8, 9, 43)

PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 5, 1), date2=date(2026, 6, 1), date3=date(2026, 7, 1),
    today=date(2026, 7, 24), shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
)

RESERVE_AT = datetime(2026, 8, 4, 8, 2, 43)

DECISION = AsOfDecision(
    policy="strict", as_of=AS_OF, source="max_non_rollbackable", measured_at=NOW,
    freshness=(
        SourceFreshness(
            "РегистрыНакопления.РезервированиеТоваровСоСклада", "fact", RESERVE_AT, NOW, ("B6",),
        ),
        SourceFreshness(
            "РегистрыНакопления.ОстаткиЗаявок.Итоги", "fact", AS_OF, NOW, ("B6",),
            load_mode="snapshot",
        ),
        SourceFreshness(
            "Справочники.Склады", "dimension", datetime(2026, 7, 31, 13), NOW, ("ctx",),
            in_as_of=False,
        ),
    ),
    limiting_tables=("РегистрыНакопления.ОстаткиЗаявок.Итоги",),
    warnings=("as_of = утренний батч",),
    residual_gaps=(
        SourceGap(
            "РегистрыНакопления.РезервированиеТоваровСоСклада", "incremental",
            int((AS_OF - RESERVE_AT).total_seconds()), RESERVE_AT,
        ),
    ),
)


def _metadata() -> RunMetadata:
    return RunMetadata(
        period_params=PERIOD,
        as_of_decision=DECISION,
        propagation=(
            PropagationResult("Документы.Заявка", "РегистрыНакопления.ОстаткиЗаявок", 20, 20),
        ),
        freshness_end=DECISION.freshness,
        result_valid=True,
    )


def test_as_of_is_exposed_as_first_class_field() -> None:
    assert _metadata().as_of == AS_OF


def test_as_of_dict_has_required_contract_keys() -> None:
    d = _metadata().as_of_dict()
    for key in (
        "as_of", "as_of_policy", "as_of_source", "as_of_measured_at", "as_of_lag_seconds",
        "limiting_tables", "as_of_warnings", "source_freshness", "propagation", "result_valid",
        "residual_gaps", "max_residual_gap_seconds",
    ):
        assert key in d, key
    assert d["as_of"] == AS_OF.isoformat()
    assert d["as_of_policy"] == "strict"
    assert d["as_of_source"] == "max_non_rollbackable"


def test_residual_gaps_are_part_of_audit() -> None:
    """FR-036: downstream обязан видеть, какие источники до объявленного момента не доехали."""
    d = _metadata().as_of_dict()
    gaps = d["residual_gaps"]
    assert isinstance(gaps, list) and gaps
    assert gaps[0]["table"] == "РегистрыНакопления.РезервированиеТоваровСоСклада"
    assert gaps[0]["gap_seconds"] == int((AS_OF - RESERVE_AT).total_seconds())
    assert d["max_residual_gap_seconds"] == gaps[0]["gap_seconds"]


def test_source_freshness_carries_class_and_rollbackability() -> None:
    """Класс и откатываемость — часть аудита: от них зависит, отсекался ли источник (FR-033)."""
    rows = _metadata().as_of_dict()["source_freshness"]
    assert isinstance(rows, list)
    by_table = {r["table"]: r for r in rows}
    snapshot = by_table["РегистрыНакопления.ОстаткиЗаявок.Итоги"]
    assert snapshot["load_mode"] == "snapshot"
    assert snapshot["rollbackable"] is False
    assert by_table["РегистрыНакопления.РезервированиеТоваровСоСклада"]["rollbackable"] is True


def test_freshness_of_every_table_including_dimensions_is_audited() -> None:
    """Принцип III «на каких входах»: свежесть справочников тоже часть аудита, хоть и не в MIN."""
    freshness = _metadata().as_of_dict()["source_freshness"]
    assert isinstance(freshness, list)
    tables = {row["table"]: row for row in freshness}
    assert "Справочники.Склады" in tables
    assert tables["Справочники.Склады"]["in_as_of"] is False
    assert tables["РегистрыНакопления.РезервированиеТоваровСоСклада"]["in_as_of"] is True


def test_propagation_is_part_of_metadata() -> None:
    propagation = _metadata().as_of_dict()["propagation"]
    assert isinstance(propagation, list)
    assert propagation[0]["status"] == "ok"


def test_metadata_without_decision_is_explicit() -> None:
    d = RunMetadata(period_params=PERIOD).as_of_dict()
    assert d == {"as_of": None, "as_of_policy": None, "as_of_source": "none"}
