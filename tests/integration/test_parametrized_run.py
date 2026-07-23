"""Integration-тест: два прогона CLI на разных периодах без изменения кода (tasks.md T037, SC-003).

Требует реальной БД — см. tests/conftest.py.
"""

from __future__ import annotations

from click.testing import CliRunner

from src.cli import cli


def test_two_periods_run_without_code_changes() -> None:
    runner = CliRunner()

    first = runner.invoke(
        cli,
        [
            "extract-and-reconcile",
            "--date1", "2026-05-01",
            "--date2", "2026-06-01",
            "--date3", "2026-07-01",
            "--shipping-end1", "2026-04-20",
            "--shipping-end2", "2026-09-01",
        ],
    )
    second = runner.invoke(
        cli,
        [
            "extract-and-reconcile",
            "--date1", "2026-06-01",
            "--date2", "2026-07-01",
            "--date3", "2026-08-01",
            "--shipping-end1", "2026-04-20",
            "--shipping-end2", "2026-09-01",
        ],
    )

    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    assert first.output != second.output  # разные периоды => разный (не обязательно, но правдоподобно) результат
