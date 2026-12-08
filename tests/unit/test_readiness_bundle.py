"""Бандл готовности поезда (М2, фича 009): сериализация вердикта и решения, save/load, отказы.

Бандл — транспорт вердикта readiness между процессами прогона: поезд считает готовность ОДИН раз
(сегодня каждое из трёх зерён делает свою — 18:12 суммарно, 38 % полной загрузки поезда), зерно 2/3
не перепроверяет свежесть после общего вердикта (решение владельца 8.12 20:45). Поэтому предмет
теста — ПЕРЕНОС: всё, что поезд решил, обязано доехать до зерна тем же значением, а не «примерно»
(принцип V: факты проверок, `decided_at`, своевременность, разрывы, снимок 44 таблиц).

Форма блока `readiness` — ТА ЖЕ, что в `meta.json` версии: `store._meta_to_json` зовёт
`readiness_to_json`, и симметрия форм — самостоятельное утверждение теста (четвёртой расходящейся
сериализации в проекте уже три, research.md R1).

Чтение различает две строгости `timeliness`: бандл обязан нести ключ (наша форма), `meta.json` до
окна 107 читается толерантно — легаси-конвенция `store`.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime, timedelta

import pytest

from src.capture.model import CheckResult, ReadinessVerdict
from src.capture.readiness_bundle import (
    BUNDLE_SCHEMA,
    DEFAULT_BUNDLE_PATH,
    ReadinessBundleError,
    bundle_period_guard,
    decision_from_json,
    decision_to_json,
    load_bundle,
    readiness_from_json,
    readiness_to_json,
    save_bundle,
)
from src.models.errors import StaleDataError
from src.models.freshness import AsOfDecision, SourceFreshness, SourceGap

DECIDED_AT = datetime(2026, 12, 10, 7, 41, 14)
MEASURED_AT = datetime(2026, 12, 10, 7, 40, 36)
AS_OF = datetime(2026, 12, 10, 6, 0, 14)


def _verdict(*, status: str = "passed", timeliness: CheckResult | None = None) -> ReadinessVerdict:
    return ReadinessVerdict(
        stability=CheckResult(
            "stability", status, "две одинаковые пробы подряд",
            facts={"probes_taken": 2, "first_probe_at": "2026-12-10T07:39:00",
                   "last_probe_at": "2026-12-10T07:41:00"},
        ),
        propagation=CheckResult("propagation", status, "все таблицы доехали"),
        thresholds=CheckResult("thresholds", status, "as_of в пределах порогов"),
        decided_at=DECIDED_AT,
        timeliness=timeliness,
    )


def _freshness(vintage: datetime | None, **extra) -> SourceFreshness:
    return SourceFreshness(
        table=extra.pop("table", "ТоварыНаСкладах2.Итоги"),
        kind=extra.pop("kind", "dimension"),
        vintage=vintage,
        measured_at=MEASURED_AT,
        blocks=extra.pop("blocks", ("B1",)),
        in_as_of=extra.pop("in_as_of", True),
        load_mode=extra.pop("load_mode", "incremental"),
        note=extra.pop("note", None),
        last_touch=extra.pop("last_touch", None),
    )


def _decision(as_of: datetime | None = AS_OF) -> AsOfDecision:
    return AsOfDecision(
        policy="strict",
        as_of=as_of,
        source="max_non_rollbackable",
        measured_at=MEASURED_AT,
        freshness=(
            _freshness(AS_OF, table="Документы.План", kind="fact"),
            # None-vintage: пустая таблица — свежесть неопределима, «не проводилась» ≠ «прошла»
            _freshness(None, table="Документы.План.Товары", kind="fact", in_as_of=False),
            _freshness(AS_OF, table="ТоварыНаСкладах2.Итоги", last_touch=MEASURED_AT - timedelta(minutes=5)),
        ),
        limiting_tables=("ТоварыНаСкладах2.Итоги",),
        warnings=("пустая таблица: Документы.План.Товары",),
        residual_gaps=(
            SourceGap("ТоварыНаСкладах2.Итоги", "incremental", 319, watermark=AS_OF),
            SourceGap("Документы.План.Товары", "incremental", 0, watermark=None),
        ),
    )


# ── round-trip вердикта ──────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "timeliness",
    [
        None,
        CheckResult("timeliness", "passed", "своевременность в норме",
                    facts={"due_by": "2026-12-10T06:00:00", "late": 0}),
    ],
    ids=["timeliness-none", "timeliness-object"],
)
def test_verdict_round_trip_carries_every_fact(timeliness: CheckResult | None) -> None:
    """Факты проверок, `decided_at`, `timeliness` (None и объект) переносятся значением, не «примерно»."""
    verdict = _verdict(timeliness=timeliness)
    restored = readiness_from_json(readiness_to_json(verdict))
    assert restored == verdict


def test_verdict_json_carries_overall_decided_at_and_facts() -> None:
    """Форма: `overall` вычислим из checks, но пишется явно; facts — раскрыты целиком."""
    data = readiness_to_json(_verdict())
    assert data["overall"] == "passed"
    assert data["decided_at"] == DECIDED_AT.isoformat()
    assert data["stability"] == asdict(_verdict().stability)
    assert data["propagation"] == asdict(_verdict().propagation)
    assert data["thresholds"] == asdict(_verdict().thresholds)
    assert data["timeliness"] is None


# ── round-trip решения ────────────────────────────────────────────────────────────────────────────


def test_decision_round_trip_carries_gaps_warnings_and_freshness() -> None:
    """Разрывы (включая watermark=None), предупреждения, снимок свежести — значением."""
    decision = _decision()
    restored = decision_from_json(decision_to_json(decision))
    assert restored == decision


def test_decision_json_is_the_documented_shape() -> None:
    """Форма — как в data-model.md: 44-записная свежесть сериализуется списком, кортежи → списки."""
    data = decision_to_json(_decision())
    assert data["policy"] == "strict"
    assert data["as_of"] == AS_OF.isoformat()
    assert data["source"] == "max_non_rollbackable"
    assert data["measured_at"] == MEASURED_AT.isoformat()
    assert data["limiting_tables"] == ["ТоварыНаСкладах2.Итоги"]
    assert data["warnings"] == ["пустая таблица: Документы.План.Товары"]
    assert data["residual_gaps"][0]["watermark"] == AS_OF.isoformat()
    assert data["residual_gaps"][1]["watermark"] is None
    assert len(data["freshness"]) == 3
    none_vintage = [f for f in data["freshness"] if f["table"] == "Документы.План.Товары"][0]
    assert none_vintage["vintage"] is None and none_vintage["in_as_of"] is False


# ── save → load по файлу ──────────────────────────────────────────────────────────────────────────


def test_save_then_load_is_identity_and_file_is_the_documented_bundle(tmp_path) -> None:
    """`save_bundle`→`load_bundle`: пара (вердикт, решение) доезжает без изменений; schema=1."""
    verdict, decision = _verdict(
        timeliness=CheckResult("timeliness", "passed", "в норме")
    ), _decision()
    path = save_bundle(tmp_path / "nested" / "readiness-bundle.json", verdict, decision)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema"] == BUNDLE_SCHEMA == 1
    assert set(payload) == {"schema", "readiness", "decision"}

    loaded_verdict, loaded_decision = load_bundle(path)
    assert loaded_verdict == verdict
    assert loaded_decision == decision


def test_default_bundle_path_lives_next_to_the_journal() -> None:
    """Дефолт пути бандла — рядом с журналом поезда (`out/`), не в рабочем каталоге зерна."""
    assert DEFAULT_BUNDLE_PATH == "out/readiness-bundle.json"


# ── симметрия формы с meta.json ───────────────────────────────────────────────────────────────────


def test_store_meta_json_writes_the_same_readiness_dictionary() -> None:
    """Одна точка правды: `store._meta_to_json` и бандл пишут вердикт ОДИНАКОВЫМ словарём.

    Мутация «развести формы» (уронить `facts`/`timeliness` в одной из них) краснеет здесь.
    """
    from src.capture.store import _meta_to_json
    from src.capture.model import CaptureMeta

    verdict = _verdict(timeliness=CheckResult("timeliness", "passed", "в норме"))
    meta = CaptureMeta(
        as_of=AS_OF, grain="summary", as_of_source="max_non_rollbackable",
        status="accepted", row_count=1, fingerprint="a" * 64,
        sources=(), checksums={}, readiness=verdict,
        created_at=MEASURED_AT, created_by="finplan", tool_version="test",
    )
    assert _meta_to_json(meta)["readiness"] == readiness_to_json(verdict)


def test_bundle_readiness_block_is_strict_about_timeliness_key() -> None:
    """Бандл — НАША форма: ключа `timeliness` быть обязано (пусть и `null`); легаси — только meta.json.

    Проверка на моде `legacy_timeliness=False` (умолчание бандла): отсутствующий ключ — отказ,
    а не тихое «проба не выполнялась».
    """
    data = readiness_to_json(_verdict())
    del data["timeliness"]
    with pytest.raises(KeyError):
        readiness_from_json(data)


def test_legacy_meta_json_without_timeliness_reads_as_none() -> None:
    """`meta.json` до окна 107 без `timeliness` — «проба не выполнялась», не ошибка (конвенция store)."""
    data = readiness_to_json(_verdict(timeliness=CheckResult("timeliness", "passed", "в норме")))
    del data["timeliness"]
    verdict = readiness_from_json(data, legacy_timeliness=True)
    assert verdict.timeliness is None


# ── отказы чтения: нет файла, битый JSON, чужая schema ────────────────────────────────────────────


def test_missing_bundle_is_an_explicit_error_not_a_silent_fallback(tmp_path) -> None:
    """FR-007: потеря вердикта поезда — внятный отказ, не тихий уход на собственные пробы."""
    with pytest.raises(ReadinessBundleError, match="не читается"):
        load_bundle(tmp_path / "no-such-bundle.json")


def test_broken_json_is_an_explicit_error(tmp_path) -> None:
    path = tmp_path / "bundle.json"
    path.write_text("{не json", encoding="utf-8")
    with pytest.raises(ReadinessBundleError, match="не JSON"):
        load_bundle(path)


def test_foreign_schema_is_an_explicit_error(tmp_path) -> None:
    """Несовпадение `schema` — отказ «неизвестная форма», не «прочитала как смогла» (data-model §1)."""
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps({"schema": 2, "readiness": {}, "decision": {}}), encoding="utf-8")
    with pytest.raises(ReadinessBundleError, match="schema=2"):
        load_bundle(path)


def test_missing_fields_inside_the_bundle_are_an_explicit_error(tmp_path) -> None:
    """Битая форма ВНУТРИ блока (нет `decision.freshness`) — отказ при разборе поля, не пустой кортеж."""
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps({"schema": 1, "readiness": {}, "decision": {}}), encoding="utf-8")
    with pytest.raises(ReadinessBundleError, match="не совпадают с формой"):
        load_bundle(path)


# ── период-гейт FR-019 (единая живая копия) ───────────────────────────────────────────────────────


def test_period_guard_rejects_bundle_older_than_requested_period() -> None:
    """`as_of` бандла старее правой границы периода — тот же отказ давности, что у собственного замера."""
    with pytest.raises(StaleDataError, match="FR-019"):
        bundle_period_guard(_decision(AS_OF), period_end=date(2026, 12, 11))


def test_period_guard_passes_equal_and_fresh_as_of() -> None:
    """Граница включительна (`as_of` = date3 — тот же день) и свежий бандл проходит."""
    bundle_period_guard(_decision(AS_OF), period_end=AS_OF.date())
    bundle_period_guard(_decision(AS_OF), period_end=date(2026, 12, 9))


def test_period_guard_is_disabled_without_period() -> None:
    """Зёрна без периода (`balances`/`sales`) гейт не применяют — как сегодня."""
    bundle_period_guard(_decision(AS_OF), period_end=None)
