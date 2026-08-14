"""Выбор версии захвата и объявление фактического `as_of` — FR-022, FR-028, SC-003.

Две операции выбора версии («последняя» и «последняя заданной гранулярности») обязательны по контракту
§8, и обе проверяются здесь: в недельный день потребитель, которому нужна лёгкая `summary`, не должен
получать `detail` на сотни тысяч строк.

Второй сюжет — деградация: если сегодняшний захват не состоялся, отчёт строится на вчерашнем и обязан
объявить **вчерашний** момент. Иначе читатель примет вчерашние остатки за сегодняшние — а это ровно то
искажение, ради устранения которого вводился `as_of`.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from click.testing import CliRunner

from src.capture.model import (
    CaptureMeta,
    CaptureRow,
    CheckResult,
    Checksum,
    Grain,
    ReadinessVerdict,
)
from src.capture.store import LocalCaptureStore
from src.cli import cli

GOLDEN = "specs/002-otchet-po-zapusku/golden-master/golden_baseline.json"


def _rows() -> list[CaptureRow]:
    return [
        CaptureRow(
            period=date(2026, 8, 1),
            channel="Остатки ОСП",
            analytic_group_code="00002",
            analytic_group_name="Массовка",
            source_code="ФактПлан",
            contract_type_d=False,
            use_flag=True,
            qty_pcs=Decimal("10.000"),
            mass_g=Decimal("20.500"),
        )
    ]


def _meta(as_of: datetime, grain: Grain, fingerprint: str) -> CaptureMeta:
    ok = CheckResult(name="stability", status="passed", detail="ок")
    return CaptureMeta(
        as_of=as_of,
        grain=grain,
        as_of_source="max_non_rollbackable",
        status="accepted",
        row_count=1,
        fingerprint=fingerprint,
        sources=(),
        checksums={
            "ФактПлан": Checksum(
                row_count=1, sum_qty_pcs=Decimal("10.000"), sum_mass_g=Decimal("20.500")
            )
        },
        readiness=ReadinessVerdict(
            stability=ok,
            propagation=CheckResult(name="propagation", status="passed", detail="20/20"),
            thresholds=CheckResult(name="thresholds", status="passed", detail="ок"),
            decided_at=as_of,
        ),
        created_at=as_of,
        created_by="tester",
        tool_version="2.5.0",
    )


@pytest.fixture
def store_with_both_grains(tmp_path: Path) -> LocalCaptureStore:
    """Недельный день: есть и суточная, и недельная версии — причём `detail` записана позже."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(datetime(2026, 8, 14, 9, 0), "summary", "a" * 64), _rows())
    store.save(_meta(datetime(2026, 8, 14, 9, 5), "detail", "b" * 64), _rows())
    return store


def test_latest_without_grain_returns_the_newest(store_with_both_grains: LocalCaptureStore) -> None:
    latest = store_with_both_grains.latest()
    assert latest is not None and latest.grain == "detail"


def test_latest_summary_does_not_return_detail(store_with_both_grains: LocalCaptureStore) -> None:
    """Ключевая проверка контракта §8: запрос лёгкой гранулярности не отдаёт тяжёлую."""
    latest = store_with_both_grains.latest("summary")
    assert latest is not None and latest.grain == "summary"


def test_latest_detail_is_selectable(store_with_both_grains: LocalCaptureStore) -> None:
    latest = store_with_both_grains.latest("detail")
    assert latest is not None and latest.grain == "detail"


def test_versions_are_ordered_newest_first(store_with_both_grains: LocalCaptureStore) -> None:
    versions = store_with_both_grains.versions()
    assert [v.grain for v in versions] == ["detail", "summary"]


def test_empty_store_has_no_latest(tmp_path: Path) -> None:
    assert LocalCaptureStore(tmp_path).latest() is None


# --- Объявление фактического момента (FR-022) ------------------------------------------------------

def _run_report(capture_dir: Path, selector: str = "latest") -> dict[str, object]:
    result = CliRunner().invoke(
        cli,
        [
            "report-from-capture",
            "--from-capture", selector,
            "--capture-dir", str(capture_dir),
            "--golden", GOLDEN,
        ],
    )
    assert result.exit_code == 0, result.output
    # Логи прогона идут в тот же поток, что и результат; JSON начинается с первой открывающей скобки.
    payload = result.output[result.output.index("{") :]
    return dict(json.loads(payload))


def test_report_declares_the_capture_as_of_not_today(tmp_path: Path) -> None:
    """Вчерашний захват → отчёт объявляет ВЧЕРАШНИЙ момент и говорит, на сколько он стар."""
    yesterday = datetime.now() - timedelta(days=1)
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(yesterday, "summary", "c" * 64), _rows())

    payload = _run_report(tmp_path)
    assert payload["declared_as_of"].startswith(yesterday.date().isoformat())  # type: ignore[union-attr]
    assert payload["as_of_age_days"] == 1


def test_report_states_the_missing_sheet_limitation(tmp_path: Path) -> None:
    """Ограничение по листу «Запуск» называется в выводе, а не обнаруживается на приёмке."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(datetime.now(), "summary", "d" * 64), _rows())
    payload = _run_report(tmp_path)
    assert "Резерв" in str(payload["limitation"])


def test_report_uses_the_requested_grain(tmp_path: Path) -> None:
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(datetime.now(), "summary", "e" * 64), _rows())
    store.save(_meta(datetime.now(), "detail", "f" * 64), _rows())
    assert _run_report(tmp_path, "latest:summary")["grain"] == "summary"
    assert _run_report(tmp_path, "latest:detail")["grain"] == "detail"


def test_report_fails_clearly_when_no_capture_exists(tmp_path: Path) -> None:
    """«Версий нет» обязано быть отказом, а не пустым отчётом: пустой отчёт выглядит как валидный."""
    result = CliRunner().invoke(
        cli,
        ["report-from-capture", "--capture-dir", str(tmp_path), "--golden", GOLDEN],
    )
    assert result.exit_code != 0
