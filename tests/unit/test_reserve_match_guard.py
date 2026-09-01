"""Ограждение «диагностический режим НЕ публикует» (фича 005, FR-013) — найдено на `/speckit-review`.

Единственное, что не даёт выпустить отчёт с заведомо неверным резервом, — семь строк отказа в
`build_report_cmd`. До этого файла их не покрывала ни одна проверка: их можно было удалить, и все
тесты остались бы зелёными. Для фичи, весь смысл которой в «проверка обязана уметь падать»
(конституция, принцип X), это несамосогласованно.

БД не нужна: отказ происходит **до** `get_connection`, что само по себе часть требования — считать
в этом режиме нечего.
"""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from src.cli import cli

_ARGS = [
    "build-report",
    "--date1", "2026-05-01",
    "--date2", "2026-06-01",
    "--date3", "2026-07-01",
    "--shipping-end1", "2026-01-01",
    "--shipping-end2", "2026-12-31",
]


def test_build_report_refuses_bridge_via_flag() -> None:
    """`--reserve-match bridge` не публикует отчёт: отказ с кодом использования."""
    result = CliRunner().invoke(cli, [*_ARGS, "--reserve-match", "bridge"])
    assert result.exit_code == 2, (
        f"ожидался отказ, получено {result.exit_code}: {result.output}"
    )
    assert "FR-013" in result.output, "сообщение обязано называть требование, которое защищается"
    assert "reserve-match-ab" in result.output, (
        "отказ обязан указывать, чем пользоваться вместо запрещённого режима"
    )


def test_build_report_refuses_bridge_via_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Тот же отказ, когда режим задан через окружение, а не флагом.

    Отдельный случай, потому что путь другой: `load_reserve_match(None)` читает `RESERVE_MATCH`.
    Ограждение, работающее только на флаге, обходилось бы одной строкой в `.env`.
    """
    monkeypatch.setenv("RESERVE_MATCH", "bridge")
    result = CliRunner().invoke(cli, _ARGS)
    assert result.exit_code == 2, (
        f"ожидался отказ, получено {result.exit_code}: {result.output}"
    )
    assert "FR-013" in result.output


def test_build_report_refuses_before_touching_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Отказ обязан произойти ДО подключения к БД — в этом режиме считать нечего."""
    import src.cli as cli_module

    def _fail(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("подключение к БД не должно происходить в запрещённом режиме")

    monkeypatch.setattr(cli_module, "get_connection", _fail)
    result = CliRunner().invoke(cli, [*_ARGS, "--reserve-match", "bridge"])
    assert result.exit_code == 2
    assert not isinstance(result.exception, AssertionError), (
        "отказ сработал после подключения к БД — ограждение стоит не там"
    )


def test_default_mode_does_not_hit_the_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Контроль: в режиме по умолчанию ограждение НЕ срабатывает.

    Без него «отказывает всегда» выглядело бы как работающее ограждение.

    Подменяются НЕ только `get_connection`, но и загрузчики настроек: их аргументы вычисляются до
    вызова и требуют `MSSQL_HOST`/`USER`/`PASSWORD`. Без подмены тест краснел бы на форке без
    секретов — а `scripts/ci/test.sh` гоняет `tests/unit` в том числе там, и от секретов защищены
    только `tests/integration/` (`tests/conftest.py`). Найдено на повторном `/speckit-review`;
    класс ровно тот же, который фича уже чинила, только хуже: не skip, а fail.
    """
    import src.cli as cli_module

    class _Marker(RuntimeError):
        pass

    def _stop(*_args: object, **_kwargs: object) -> None:
        raise _Marker("дошли до подключения — ограждение пропустило штатный режим")

    monkeypatch.setattr(cli_module, "load_mssql_settings", lambda *a, **k: None)
    monkeypatch.setattr(cli_module, "load_retry_settings", lambda *a, **k: None)
    monkeypatch.setattr(cli_module, "get_connection", _stop)
    result = CliRunner().invoke(cli, [*_ARGS, "--reserve-match", "ka"])
    assert isinstance(result.exception, _Marker), (
        f"штатный режим не должен отвергаться ограждением; получено: {result.output}"
    )
