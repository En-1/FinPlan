"""Проводка `--readiness` (бандл готовности поезда) в три команды захвата — М2, фича 009.

Команды `capture`/`capture-balances`/`capture-sales` требуют живой BI, поэтому проводка флага
проверяется по исходнику (паттерн `test_publish_wiring.py`), а ветвление «бандл или пробы» —
`resolve_readiness` — напрямую: это ЕДИНСТВЕННАЯ копия логики (research.md R8), и её можно
проверять без БД.

Симметрия ×3 (принцип X): логика «принять бандл вместо проб» физически стоит в трёх командах, и
мутация «флаг не передан» (передать `None` вместо `readiness_path`) обязана краснеть в ТРЁХ
проверках — поэтому тесты параметризованы по командам, а не скопированы.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import date, datetime

import pytest

from src.capture import service
from src.capture.model import CheckResult, ReadinessVerdict
from src.capture.readiness_bundle import save_bundle
from src.config.settings import AsOfThresholds, CaptureProbeSettings
from src.models.errors import StaleDataError
from tests.unit.test_readiness_bundle import _decision, _verdict

#: Пути от корня репозитория, а не от текущего каталога: иначе тест зелёный только при
#: запуске pytest из корня (найдено на code-review).
_REPO = pathlib.Path(__file__).resolve().parents[2]

#: (команда в cli.py, имя CLI-команды для --help, ожидаемый period_end у resolve_readiness)
COMMANDS = (
    ("capture_cmd", "capture", "period.date3"),
    ("capture_balances_cmd", "capture-balances", "None"),
    ("capture_sales_cmd", "capture-sales", "None"),
)

AS_OF = datetime(2026, 12, 10, 6, 0, 14)


def _command_source(name: str) -> ast.FunctionDef:
    tree = ast.parse(_REPO.joinpath("src", "cli.py").read_text(encoding="utf-8"))
    return next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == name
    )


def _resolve_readiness_call(func: ast.FunctionDef) -> ast.Call:
    """Единственный вызов `resolve_readiness` в теле команды — предмет проводки."""
    calls = [
        node for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name) and node.func.id == "resolve_readiness"
    ]
    assert len(calls) == 1, f"{func.name}: вызовов resolve_readiness {len(calls)}, ожидается 1"
    return calls[0]


def _probes_must_not_run(*args, **kwargs):
    raise AssertionError("зерно с бандлом обязано НЕ выполнять собственные пробы/скан (М2)")


# ── симметричная проводка ×3 ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("function_name", "cli_name", "expected_period"), COMMANDS)
def test_command_wires_the_bundle_flag_into_resolve_readiness(
    function_name: str, cli_name: str, expected_period: str
) -> None:
    """Мутация «флаг не передан» (`None` вместо `readiness_path`) краснеет во ВСЕХ ТРЁХ командах."""
    call = _resolve_readiness_call(_command_source(function_name))
    assert len(call.args) == 4, "бандл передан не позиционно — проводка флага изменилась"
    bundle_arg = call.args[3]
    assert isinstance(bundle_arg, ast.Name) and bundle_arg.id == "readiness_path", (
        f"{function_name}: в resolve_readiness передан не флаг --readiness, а "
        f"{ast.unparse(bundle_arg)}"
    )
    keywords = {k.arg: ast.unparse(k.value) for k in call.keywords}
    assert keywords.get("period_end") == expected_period, (
        f"{function_name}: period_end = {keywords.get('period_end')!r}, ожидается {expected_period!r}"
    )


@pytest.mark.parametrize(("function_name", "cli_name", "expected_period"), COMMANDS)
def test_command_offers_the_readiness_option_with_the_no_recheck_warning(
    function_name: str, cli_name: str, expected_period: str
) -> None:
    """Опция видна в `--help` всех трёх команд и предупреждает: свежесть НЕ перепроверяется.

    Устаревший бандл = осознанный повтор старого среза (контракт cli-readiness-bundle.md):
    подсказка обязана это сказать, иначе «без перепроверки» читается как «почти свежий прогон».
    """
    from click.testing import CliRunner

    from src.cli import cli

    help_text = CliRunner().invoke(cli, [cli_name, "--help"]).output
    normalized = " ".join(help_text.split())  # клик переносит строки — свернуть пробелы
    assert "--readiness" in normalized, f"{cli_name}: опции --readiness нет в помощи команды"
    assert "пробы/скан свежести НЕ выполняются" in normalized, (
        f"{cli_name}: подсказка --readiness потеряла предупреждение о неперепроверке свежести"
    )


@pytest.mark.parametrize(("function_name", "cli_name", "expected_period"), COMMANDS)
def test_command_still_rejects_a_failed_verdict_after_resolve_readiness(
    function_name: str, cli_name: str, expected_period: str
) -> None:
    """FAILED из бандла попадает в ПРЕЖНИЙ отказ команды (CaptureRejected, код 17) — мутация
    «снять блокировку в одной команде» краснеет своей проверкой; сниму её во всех трёх — все три."""
    source = _REPO.joinpath("src", "cli.py").read_text(encoding="utf-8")
    body = source[source.index(f"def {function_name}") :]
    resolved_at = body.index("resolve_readiness(")
    rejected_at = body.index("raise CaptureRejected(readiness)")
    assert resolved_at < rejected_at, (
        f"{function_name}: отказ готовности стоит до получения вердикта (или снят)"
    )


# ── resolve_readiness напрямую: одна копия ветвления «бандл или пробы» ────────────────────────────


def test_bundle_replaces_the_probes_and_pins_the_slice(monkeypatch, tmp_path) -> None:
    """Бандл → пробы/скан НЕ зовутся; вердикт, решение и свежесть — из бандла (решение владельца
    8.12 20:45: зерно 2/3 не перепроверяет свежесть после общего вердикта поезда)."""
    bundle = save_bundle(tmp_path / "b.json", _verdict(), _decision(AS_OF))
    monkeypatch.setattr(service, "check_readiness", _probes_must_not_run)

    verdict, decision, freshness = service.resolve_readiness(
        object(), CaptureProbeSettings(), AsOfThresholds(), str(bundle)
    )
    assert decision.as_of == AS_OF, "as_of обязан прийти из бандла, а не пересчитываться"
    assert freshness == decision.freshness, (
        "свежесть восстанавливается как decision.freshness — тот же кортеж, что вернул бы check_readiness"
    )
    assert verdict == _verdict()


def test_without_a_bundle_the_command_keeps_its_own_probes(monkeypatch) -> None:
    """Без флага — поведение прежнее: собственный `check_readiness` с тем же `period_end`."""
    calls: dict[str, object] = {}

    def fake_check(conn, probes, thresholds, period_end=None):
        calls["period_end"] = period_end
        return "verd", "dec", "fresh"

    monkeypatch.setattr(service, "check_readiness", fake_check)
    result = service.resolve_readiness(
        object(), CaptureProbeSettings(), AsOfThresholds(), None, period_end=date(2026, 12, 10)
    )
    assert result == ("verd", "dec", "fresh")
    assert calls["period_end"] == date(2026, 12, 10)


def test_bundle_older_than_the_requested_period_is_stale(monkeypatch, tmp_path) -> None:
    """FR-019 для бандла: чужой `as_of` старее `--date3` — отказ давности (код 12), не вслепую."""
    bundle = save_bundle(tmp_path / "b.json", _verdict(), _decision(AS_OF))
    monkeypatch.setattr(service, "check_readiness", _probes_must_not_run)
    with pytest.raises(StaleDataError, match="FR-019"):
        service.resolve_readiness(
            object(), CaptureProbeSettings(), AsOfThresholds(), str(bundle),
            period_end=date(2026, 12, 11),
        )


def test_failed_bundle_verdict_passes_through_to_the_command_gate(monkeypatch, tmp_path) -> None:
    """FAILED НЕ поднимается в `resolve_readiness` — блокировка остаётся в команде (как сегодня);
    вердикт доезжает БЕЗ перекраски в «passed» (мутация «FAILED не блокирует»/«перекрасить»)."""
    failed = ReadinessVerdict(
        stability=CheckResult("stability", "failed", "стабильность не достигнута"),
        propagation=CheckResult("propagation", "passed", "все таблицы доехали"),
        thresholds=CheckResult("thresholds", "passed", "as_of в пределах порогов"),
        decided_at=AS_OF,
    )
    bundle = save_bundle(tmp_path / "b.json", failed, _decision(AS_OF))
    monkeypatch.setattr(service, "check_readiness", _probes_must_not_run)

    verdict, decision_from_bundle, _freshness = service.resolve_readiness(
        object(), CaptureProbeSettings(), AsOfThresholds(), str(bundle)
    )
    assert verdict.overall == "failed"
    assert [c.name for c in verdict.failures] == ["stability"]

    from src.capture.service import CaptureRejected

    assert CaptureRejected(verdict).exit_code == 17, "код отказа готовности изменился (должен быть 17)"


def test_broken_bundle_is_a_loud_error_not_a_silent_fallback(monkeypatch, tmp_path) -> None:
    """FR-007: битый бандл — явный отказ; тихий уход на собственные пробы создал бы ДРУГОЙ срез."""
    from src.capture.readiness_bundle import ReadinessBundleError

    monkeypatch.setattr(service, "check_readiness", _probes_must_not_run)
    with pytest.raises(ReadinessBundleError):
        service.resolve_readiness(
            object(), CaptureProbeSettings(), AsOfThresholds(), str(tmp_path / "no-such-file.json")
        )
