"""Проводка пробы своевременности в продуктивный путь — окно 107, `REQ-2`.

## Что было и чего не было

`check_readiness` (`src/capture/service.py`) считает обе пробы доезда и передаёт своевременность в
`verdict(..., timeliness=timeliness)`. Ни один тест не вызывал `check_readiness` напрямую: единственные
интеграционные потребители (`test_capture_live.py`, `test_capture_equals_live.py`) готовности лага не
утверждают вовсе (грепом подтверждено гейтом `verify` окна 106, круг 2). Следствие — измеренное, не
предположенное:

* мутант «снять `timeliness=timeliness` из `verdict(...)`» (`src/capture/service.py:176`) давал
  **45 passed** на юнит-базе предмета (`docs/gates/106-verify.md`, deferred 1) — удаление второй пробы
  из продуктивного пути проходило молча;
* мутант «передать `None` вместо `decision.as_of` в `propagation_timeliness`» (`src/capture/service.py:173`)
  давал **650 passed** (`docs/gates/106-review.md`, deferred 4) — при политике `strict` срок своевременности
  считался бы от серверного «сейчас», а не от `as_of`, и население пробы плыло бы по времени суток
  прогона (принцип IX).

Здесь `check_readiness` вызывается напрямую, без БД: все внешние зависимости (`stability_probe`,
`snapshot`, `decide_as_of`, `propagation_check`, `propagation_timeliness`, `threshold_result`,
`server_now`) подменены, реальны только `verdict`, `propagation_result`, `timeliness_result` — то есть
проверяется именно ПРОВОДКА, а не сами пробы (они уже под тестом в `test_propagation_probe_window.py`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from src.capture import service
from src.capture.model import CheckResult
from src.config.settings import AsOfThresholds, CaptureProbeSettings
from src.db.freshness import TimelinessProbe

_AS_OF = datetime(2026, 9, 7, 8, 53, 58)

#: Намеренно ОТЛИЧАЕТСЯ от `_AS_OF` (найдено гейтом `review`, круг 1): если `server_now` замокан тем
#: же значением, что и `decision.as_of`, мутант «мерить от `server_now(conn)` вместо `decision.as_of`»
#: (`src/capture/service.py:173`) проходит молча — `calls["timeliness_as_of"]` совпадает с `_AS_OF` в
#: обоих случаях. Разные значения делают зонд чувствительным к ОБОИМ вырождениям: `None` и
#: «серверное сейчас».
_SERVER_NOW = _AS_OF + timedelta(hours=5)


def _patch_everything_but_the_wiring(
    monkeypatch: pytest.MonkeyPatch, *, timeliness_probe: TimelinessProbe
) -> dict[str, Any]:
    """Подменить все внешние зависимости `check_readiness`, кроме самой проводки в `verdict`.

    Возвращает словарь, куда фиктивная `propagation_timeliness` записывает переданный ей `as_of` —
    единственное, что нужно проверить снаружи.
    """
    calls: dict[str, Any] = {}
    monkeypatch.setattr(
        "src.capture.service.stability_probe",
        lambda *a, **k: CheckResult("stability", "passed", "две одинаковые пробы подряд"),
    )
    monkeypatch.setattr("src.capture.service.snapshot", lambda conn: ())
    monkeypatch.setattr(
        "src.capture.service.decide_as_of", lambda *a, **k: SimpleNamespace(as_of=_AS_OF)
    )
    monkeypatch.setattr("src.capture.service.propagation_check", lambda conn, as_of: ())
    monkeypatch.setattr(
        "src.capture.service.threshold_result",
        lambda decision, thresholds: CheckResult("thresholds", "passed", "as_of в пределах порогов"),
    )
    monkeypatch.setattr("src.capture.service.server_now", lambda conn: _SERVER_NOW)

    def fake_propagation_timeliness(conn: object, as_of: object) -> TimelinessProbe:
        calls["timeliness_as_of"] = as_of
        return timeliness_probe

    monkeypatch.setattr("src.capture.service.propagation_timeliness", fake_propagation_timeliness)
    return calls


def test_check_readiness_wires_the_timeliness_probe_into_the_verdict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Снятие `timeliness=timeliness` из `verdict(...)` обязано покраснеть здесь (было 45 passed)."""
    probe = TimelinessProbe(due_by=_AS_OF, results=())
    _patch_everything_but_the_wiring(monkeypatch, timeliness_probe=probe)

    verdict, _decision, _freshness = service.check_readiness(
        object(), CaptureProbeSettings(), AsOfThresholds()
    )

    assert verdict.timeliness is not None, (
        "своевременность выпала из вердикта готовности — снятие проводки в check_readiness "
        "прошло бы молча (docs/gates/106-verify.md, deferred 1)"
    )


def test_check_readiness_measures_timeliness_at_the_decision_moment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Своевременность обязана мериться от `decision.as_of`, а не от `None`/серверного «сейчас».

    Иначе при политике `strict` (единственной, которую использует `check_readiness`) срок плыл бы по
    времени суток прогона — тот же класс дефекта, что и «смешаны две оси» (принцип IX,
    `docs/gates/106-review.md`, deferred 4).
    """
    probe = TimelinessProbe(due_by=_AS_OF, results=())
    calls = _patch_everything_but_the_wiring(monkeypatch, timeliness_probe=probe)

    service.check_readiness(object(), CaptureProbeSettings(), AsOfThresholds())

    assert calls["timeliness_as_of"] == _AS_OF, (
        f"своевременность измерена от {calls.get('timeliness_as_of')!r}, а не от decision.as_of — "
        "население пробы будет плыть по времени суток прогона"
    )
