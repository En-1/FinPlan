"""Детерминизм `#ШиШ` при коллизии контрагентов одного ИНН — №3 (окно 131, замер 116 п.2).

До окна при >1 контрагенте одного ИНН (после фильтров) победитель зависел от порядка строк БД —
«перезапись последним». Правило окна: MIN по ссылке головного контрагента — результат не зависит
от порядка строк и воспроизводим (принцип III). Замер 116: ИНН с >1 различным головным — 0,
правило закрывает латентный случай и чисел сегодня не меняет.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.extract import shish
from src.extract.shish import ChannelFlags, extract_shish

WAREHOUSE = b"\x22" * 16
CONTRACTOR_A = b"\x0a" * 16
CONTRACTOR_B = b"\x0b" * 16
HEAD_HIGH = b"\x7f" * 16  # «больше» по байтам
HEAD_LOW = b"\x01" * 16   # «меньше» по байтам

_FLAGS = {
    CONTRACTOR_A: ChannelFlags(opt=True),
    CONTRACTOR_B: ChannelFlags(opt=True),
}


def _row(contractor: bytes, head: bytes | None) -> SimpleNamespace:
    return SimpleNamespace(
        warehouse_ref=WAREHOUSE, org_inn="7700000000",
        contractor_ref=contractor, head_contractor_ref=head, parent_name=None,
    )


def _shish(monkeypatch: pytest.MonkeyPatch, rows: list[Any]) -> dict[bytes, bytes]:
    """`extract_shish` на фейковом `fetch_all` (контроль: запрос реально ушёл в подмену)."""
    captured: dict[str, str] = {}

    def fake_fetch_all(conn: object, sql: str, params: tuple[object, ...]) -> list[Any]:
        captured["sql"] = sql
        return rows

    monkeypatch.setattr(shish, "fetch_all", fake_fetch_all)
    result = extract_shish(conn=None, channel_flags=_FLAGS)  # type: ignore[arg-type]
    assert "Склады" in captured["sql"], "контроль: фейковый fetch_all реально вызван"
    return result


def test_two_contractors_same_inn_winner_is_min_head_regardless_of_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Оба порядка строк дают одного победителя — MIN по ссылке головного контрагента."""
    assert HEAD_LOW < HEAD_HIGH
    direct = _shish(monkeypatch, [_row(CONTRACTOR_A, HEAD_HIGH), _row(CONTRACTOR_B, HEAD_LOW)])
    monkeypatch.undo()
    reversed_ = _shish(monkeypatch, [_row(CONTRACTOR_B, HEAD_LOW), _row(CONTRACTOR_A, HEAD_HIGH)])
    assert direct == {WAREHOUSE: HEAD_LOW}, "победитель — МЕНЬШАЯ ссылка головного контрагента"
    assert direct == reversed_, "результат не зависит от порядка строк БД"


def test_single_contractor_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    result = _shish(monkeypatch, [_row(CONTRACTOR_A, HEAD_HIGH)])
    assert result == {WAREHOUSE: HEAD_HIGH}


def test_headless_contractor_is_skipped_and_does_not_block_the_winner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Контрагент без головного не участвует в выборе — но не мешает тому, у кого головной есть."""
    rows = [_row(CONTRACTOR_A, None), _row(CONTRACTOR_B, HEAD_LOW)]
    assert _shish(monkeypatch, rows) == {WAREHOUSE: HEAD_LOW}
