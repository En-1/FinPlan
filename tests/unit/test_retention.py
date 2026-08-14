"""Ретенция версий захвата — FR-029, FR-030, SC-009.

Два свойства, которые ломаются тихо: **раздельный счёт** (иначе суточные версии вытеснят недельную
историю за два месяца) и **пиннинг** (иначе записанный оперативный план теряет доказательство «на
каких входах»).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from src.capture.model import (
    CaptureMeta,
    CheckResult,
    Checksum,
    Grain,
    ReadinessVerdict,
)
from src.capture.retention import DEFAULT_LIMITS, plan_retention

BASE = datetime(2026, 8, 14, 9, 0, 0)


def _meta(day_offset: int, grain: Grain, capture_id: int | None = None) -> CaptureMeta:
    moment = BASE - timedelta(days=day_offset)
    ok = CheckResult(name="stability", status="passed", detail="ок")
    return CaptureMeta(
        as_of=moment,
        grain=grain,
        as_of_source="max_non_rollbackable",
        status="accepted",
        row_count=900,
        # Различие в НАЧАЛЕ отпечатка: пиннинг адресует версию префиксом, и фикстура с общим началом
        # («…0000» / «…0060») делала бы любой префикс совпадающим со всеми версиями сразу.
        fingerprint=f"{day_offset:02d}" + "a" * 62,
        sources=(),
        checksums={"ФактПлан": Checksum(1, Decimal(1), Decimal(1))},
        readiness=ReadinessVerdict(
            stability=ok,
            propagation=CheckResult(name="propagation", status="passed", detail="ок"),
            thresholds=CheckResult(name="thresholds", status="passed", detail="ок"),
            decided_at=moment,
        ),
        created_at=moment,
        created_by="tester",
        tool_version="2.5.0",
        capture_id=capture_id,
    )


def test_within_limits_nothing_expires() -> None:
    versions = [_meta(i, "summary") for i in range(10)]
    assert plan_retention(versions).is_empty


def test_oldest_summary_expires_beyond_the_limit() -> None:
    versions = [_meta(i, "summary") for i in range(DEFAULT_LIMITS["summary"] + 1)]
    plan = plan_retention(versions)
    assert len(plan.expired) == 1
    assert plan.expired[0].as_of == min(v.as_of for v in versions)


def test_counts_are_separate_per_grain() -> None:
    """Главная защита контракта §9: 61 суточная версия не должна затронуть недельные."""
    versions = [_meta(i, "summary") for i in range(DEFAULT_LIMITS["summary"] + 1)]
    versions += [_meta(i * 7, "detail") for i in range(DEFAULT_LIMITS["detail"])]
    plan = plan_retention(versions)
    assert {v.grain for v in plan.expired} == {"summary"}


def test_detail_has_its_own_limit() -> None:
    versions = [_meta(i * 7, "detail") for i in range(DEFAULT_LIMITS["detail"] + 2)]
    plan = plan_retention(versions)
    assert len(plan.expired) == 2
    assert all(v.grain == "detail" for v in plan.expired)


def test_pinned_version_survives_the_limit() -> None:
    """Версия, на которую ссылается записанный план, не удаляется (принцип III)."""
    oldest_day = DEFAULT_LIMITS["summary"]
    versions = [_meta(i, "summary", capture_id=i) for i in range(oldest_day + 1)]
    plan = plan_retention(versions, pinned={str(oldest_day)})
    assert not plan.expired
    assert [v.capture_id for v in plan.kept_pinned] == [oldest_day]


def test_pinning_works_without_capture_id() -> None:
    """Локальной версии `capture_id` не присваивают — закрепление обязано работать по отпечатку.

    **Находка гейта `verifier` (2026-08-14).** Пиннинг только по `capture_id` был инертен на локальном
    хранилище: у таких версий он `None`, поэтому закреплённая версия удалялась бы. Прежние тесты этого
    не ловили, потому что фикстура подставляла синтетический идентификатор.
    """
    oldest_day = DEFAULT_LIMITS["summary"]
    versions = [_meta(i, "summary") for i in range(oldest_day + 1)]
    assert all(v.capture_id is None for v in versions), "предпосылка: локальные версии без capture_id"

    oldest = min(versions, key=lambda v: v.as_of)
    plan = plan_retention(versions, pinned={oldest.fingerprint[:12]})
    assert not plan.expired
    assert plan.kept_pinned[0].fingerprint == oldest.fingerprint


def test_short_pin_key_does_not_match_everything() -> None:
    """Слишком короткий префикс отпечатка обязан игнорироваться, иначе он закрепит все версии."""
    versions = [_meta(i, "summary") for i in range(DEFAULT_LIMITS["summary"] + 1)]
    plan = plan_retention(versions, pinned={"0"})
    assert len(plan.expired) == 1 and not plan.kept_pinned


def test_pinned_version_does_not_consume_the_limit() -> None:
    """Иначе закреплённая версия вытесняла бы свежие — ретенция работала бы против своей цели."""
    versions = [_meta(i, "summary", capture_id=i) for i in range(DEFAULT_LIMITS["summary"] + 1)]
    plan = plan_retention(versions, pinned={"0"})
    assert not plan.expired, "самая свежая закреплена, остальные 60 умещаются в лимит"


def test_limits_are_configurable() -> None:
    versions = [_meta(i, "summary") for i in range(5)]
    plan = plan_retention(versions, limits={"summary": 3})
    assert len(plan.expired) == 2


def test_expired_versions_keep_their_metadata_in_the_store(tmp_path: Path) -> None:
    """FR-030: после усечения на диске остаются метаданные и контрольные суммы, а строк нет.

    **Тест переписан по находке гейта `verifier`.** Прежняя редакция проверяла поля того же объекта,
    который сама же передала в `plan_retention`, — то есть не касалась хранилища вовсе и прошла бы даже
    при `rmtree` всей версии. Ровно тот класс тавтологичных проверок, который в фиче 003 уже ловили.
    """
    from src.capture.store import LocalCaptureStore
    from tests.contract.test_capture_meta import _rows

    store = LocalCaptureStore(tmp_path)
    meta = store.save(_meta(0, "summary"), _rows())
    assert store.rows(meta), "предпосылка: строки записаны"

    assert store.prune_rows(meta) is True

    restored = store.audit_versions()
    assert len(restored) == 1, "версия обязана остаться в аудите"
    assert restored[0].status == "pruned"
    assert restored[0].checksums["ФактПлан"].sum_qty_pcs == meta.checksums["ФактПлан"].sum_qty_pcs
    assert restored[0].readiness.overall == "passed"
    assert not (tmp_path / next(iter(p.name for p in tmp_path.iterdir())) / "rows.csv.gz").exists()


def test_pruned_version_is_not_offered_to_consumers(tmp_path: Path) -> None:
    """Усечённая версия не должна попадать в «последнюю»: её строк больше нет."""
    from src.capture.store import LocalCaptureStore
    from tests.contract.test_capture_meta import _rows

    store = LocalCaptureStore(tmp_path)
    meta = store.save(_meta(0, "summary"), _rows())
    store.prune_rows(meta)

    assert store.versions() == []
    assert store.latest() is None
    assert len(store.audit_versions()) == 1


def test_pruning_twice_is_harmless(tmp_path: Path) -> None:
    """Повтор ретенции не должен падать: строк уже нет, метаданные трогать не за чем."""
    from src.capture.store import LocalCaptureStore
    from tests.contract.test_capture_meta import _rows

    store = LocalCaptureStore(tmp_path)
    meta = store.save(_meta(0, "summary"), _rows())
    assert store.prune_rows(meta) is True
    assert store.prune_rows(meta) is False
