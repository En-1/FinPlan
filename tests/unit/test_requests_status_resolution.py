"""Unit-тесты резолва владельца 06.11 — статус заявки «Не согласован» (окно 136, М-НС).

`0xa1675473ecec326649b4b85516d451ca` = «Не согласован» (`STATUS_NOT_APPROVED`): выгрузка заявок
US2 фильтрует статусы IN (Утвержден, Не согласован) по FR-002 (specs/001 spec.md:155-161),
pending-маркер снят, раздел requests сверки больше не помечается `not_covered`.

Мок `fetch_all` ставится в МОДУЛЕ-ВЛАДЕЛЬЦЕ (`src.extract.requests`) — правило окна 133: мок
обязан покрывать модуль-владелец guard'а; мок в `src.db.connection` проверял бы не тот вызов.
"""

from __future__ import annotations

import logging
from datetime import date

from src.config.pending_params import PENDING_PARAMS
from src.config.resolved_params import STATUS_APPROVED, STATUS_NOT_APPROVED
from src.extract.requests import RequestsFilter, extract_requests
from src.models.reconciliation_report import ReconciliationSection
from src.reconcile.coverage import SECTION_DEPENDENCIES, any_params_pending, apply_coverage

DATE1 = date(2026, 6, 1)


def test_extract_passes_both_status_guids_to_the_query(monkeypatch) -> None:
    """Оба GUID статуса FR-002 уходят в параметры запроса — порядок: два GUID статуса, затем
    `date1`. Зонд: возврат к одному статусу (`r.Статус = ?` и один GUID в параметрах) красит
    оба утверждения ниже.
    """
    captured: dict[str, object] = {}

    def fake_fetch_all(conn, sql, params):
        captured["sql"], captured["params"] = sql, params
        return []

    monkeypatch.setattr("src.extract.requests.fetch_all", fake_fetch_all)
    result = extract_requests(object(), RequestsFilter(date1=DATE1))

    assert result == []
    sql = " ".join(str(captured["sql"]).split())
    assert "AND r.Статус IN (?, ?)" in sql, "фильтр обязан покрывать оба статуса FR-002"
    assert captured["params"] == (STATUS_APPROVED, STATUS_NOT_APPROVED, DATE1)


def test_extract_emits_no_pending_status_warning(monkeypatch, caplog) -> None:
    """Warning «Фильтр статуса покрывает только 'Утвержден'» удалён вместе с состоянием, которое
    его обосновывало (резолв 06.11). Зонд: возврат предупреждения красит тест.
    """
    monkeypatch.setattr("src.extract.requests.fetch_all", lambda conn, sql, params: [])
    with caplog.at_level(logging.WARNING, logger="finplan"):
        extract_requests(object(), RequestsFilter(date1=DATE1))

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert not warnings, f"предупреждение о нерезолвленном статусе вернулось: {warnings}"


def test_requests_section_is_not_forced_not_covered() -> None:
    """Раздел `requests` больше не зависит от pending-параметров: matched-секция проходит через
    `apply_coverage` без изменений (идентичность объекта — самый сильный пин: подмена статуса
    на `not_covered` невозможна). Прежнее принудительное `not_covered` (pending-маркер) заменено
    этим позитивным covered-тестом.
    """
    section = ReconciliationSection(
        section="requests",
        filter_description="Проведен=0x01, Статус IN (Утвержден, Не согласован), Дата>=2026-06-01",
        row_count_extracted=1,
        row_count_source=1,
        qty_pcs_extracted=1.0,
        qty_pcs_source=1.0,
        qty_extracted=1.0,
        qty_source=1.0,
        tolerance=0.0,
        status="matched",
    )

    assert SECTION_DEPENDENCIES["requests"] == ()
    assert apply_coverage(section) is section


def test_pending_params_empty_after_resolution() -> None:
    """«СтатусНесогласована» снят из pending-набора (резолв владельца 06.11, окно 136): набор
    пуст, новый not_covered-механизм по этому параметру возникнуть не может.
    """
    assert PENDING_PARAMS == {}
    assert any_params_pending() is False
