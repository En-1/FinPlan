"""Идемпотентность публикации с `mass_fine_g` — окно 110, Э1-Б. T023 (tasks.md), FR-013.

Живой сервис в тесте не участвует: `POST /capture/load` — side-effecting вызов на общий контур,
публиковать в него ради теста нельзя (это создало бы настоящую версию в чужой системе). Используется
тот же `httpx.MockTransport`, что и `tests/unit/test_publish_idempotency.py` — исполняет НАСТОЯЩИЙ
клиент (сборка multipart, отпечаток, разбор ответа), подменяя только сеть (принцип X: проверка
обязана уметь падать, подмена самого `publish` этого не давала бы).
"""

from __future__ import annotations

from decimal import Decimal

from src.capture.model import Checksum
from tests.contract.test_publish_payload import meta_for, summary_row
from tests.unit.test_publish_idempotency import FakeRegister, publisher_over


def test_repeat_publish_with_mass_fine_g_returns_same_capture_id() -> None:
    """FR-013: mass_fine_g в payload не мешает идемпотентности — повтор не создаёт вторую версию."""
    register = FakeRegister()
    row = summary_row(mass_fine_g=Decimal("5.850"))
    meta = meta_for("summary")
    meta = type(meta)(**{
        **meta.__dict__,
        "checksums": {
            "ФактПлан": Checksum(
                row_count=1, sum_qty_pcs=row.qty_pcs, sum_mass_g=row.mass_g,
                sum_mass_fine_g=row.mass_fine_g,
            ),
        },
    })
    with publisher_over(register.handle) as publisher:
        first = publisher.publish(meta, [row])
        second = publisher.publish(meta, [row])
    assert first.capture_id == second.capture_id
    assert (first.created, second.created) == (True, False)
    assert register.load_calls == 2, "оба вызова обязаны дойти до сервиса (не закешированы локально)"
