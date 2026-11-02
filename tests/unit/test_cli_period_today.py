"""Серверный `today` в `PeriodParams` (окно 120, блок №5): `--today` без флага — момент сервера BI.

Правило — `specs/003-*/research.md:349`: ось времени прогона задаёт сервер BI, а не машина клиента.
Расписания CI идут в UTC, сервер BI живёт в UTC+3 (измерено), станция прогона — в любой зоне: на
границе суток локальный `date.today()` расходился бы с `as_of`, и метки периода уезжали бы классом
дефекта окна 112. БД не нужна: `server_now` подменяется на фиксированный серверный момент, а локальная
дата — на «дату станции в другой зоне» (фиксированное смещение TZ, моделируется подменой).
"""

from __future__ import annotations

from datetime import date, datetime

import src.cli as cli_module
import src.db.freshness as freshness


class _Marker(RuntimeError):
    pass


def _patch_server_now(monkeypatch, moment: datetime) -> None:
    monkeypatch.setattr(freshness, "server_now", lambda conn: moment, raising=True)


def test_explicit_today_wins_and_server_now_is_not_called(monkeypatch) -> None:
    """Явный `--today` сохраняет приоритет: сервер не опрашивается вовсе."""
    _patch_server_now(monkeypatch, datetime(2026, 11, 2, 0, 10))
    monkeypatch.setattr(
        freshness, "server_now", lambda conn: (_ for _ in ()).throw(_Marker("сервер не нужен")),
    )
    period = cli_module._period_params(
        datetime(2018, 10, 1), datetime(2026, 7, 1), datetime(2026, 8, 1), datetime(2026, 9, 1),
        datetime(2026, 6, 20), datetime(2026, 11, 1), conn=None, today_=datetime(2026, 9, 30),
    )
    assert period.today == date(2026, 9, 30)


def test_today_without_flag_is_server_moment_not_station_clock(monkeypatch) -> None:
    """Без флага `today` — СЕРВЕРНАЯ дата; локальные часы станции в другой зоне игнорируются.

    Сервер (UTC+3): 2026-11-02 00:10 — уже второе число. Станция смоделирована «позади» (подмена
    локального `date.today()` на 2026-11-01 через ссылку модуля): именно здесь клиентский `today()`
    уводил метку периода во вчерашний день.
    """
    _patch_server_now(monkeypatch, datetime(2026, 11, 2, 0, 10))

    class _StationDate(date):
        @classmethod
        def today(cls) -> date:  # «часы станции» — вчерашний день против серверного
            return date(2026, 11, 1)

    monkeypatch.setattr(cli_module, "date", _StationDate)
    period = cli_module._period_params(
        datetime(2018, 10, 1), datetime(2026, 7, 1), datetime(2026, 8, 1), datetime(2026, 9, 1),
        datetime(2026, 6, 20), datetime(2026, 11, 1), conn=None,
    )
    assert period.today == date(2026, 11, 2)  # серверная дата, не станционная


def test_period_params_passes_all_dates_through(monkeypatch) -> None:
    """Сборка периода не искажает остальные даты (контроль от редкостной поломки конвертации)."""
    _patch_server_now(monkeypatch, datetime(2026, 11, 2, 12, 0))
    period = cli_module._period_params(
        datetime(2018, 10, 1), datetime(2026, 7, 1), datetime(2026, 8, 1), datetime(2026, 9, 1),
        datetime(2026, 6, 20), datetime(2026, 11, 1), conn=None,
    )
    assert (period.date0, period.date1, period.date2, period.date3) == (
        date(2018, 10, 1), date(2026, 7, 1), date(2026, 8, 1), date(2026, 9, 1))
    assert (period.shipping_end1, period.shipping_end2) == (date(2026, 6, 20), date(2026, 11, 1))
