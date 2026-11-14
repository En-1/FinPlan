"""Окно 142: сентинел пустого `warehouse_rest_ref` на проводе balances (ТЗ fin-plan §13.3).

Правило приёмника: ссылки — ровно 32 hex-символа, пустая ссылка источника = сентинел 32 нуля,
иное — 422 `row_invalid`. До окна «Пути» без СкладОст (~8,4 тыс строк таб2) уходили пустой
ячейкой. `wh_type_rest` остаётся NULL-легальной пустой ячейкой (их §13.3). Тело и суммы
правкой не меняются — меняются байты ячеек и отпечаток (свежий захват согласован их §16).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.capture.balances_grain import to_capture_row_balances
from src.capture.fingerprint import BALANCES_FIELDS
from src.capture.publisher import rows_csv
from src.extract.sources import goods_balances_src as gbs

_AS_OF = date(2026, 11, 14)
SENTINEL_HEX = "0" * 32


def _capture_row(warehouse_rest_ref: bytes | None):
    """e2e-мин: сырая строка -> _to_rows (сентинел там) -> to_capture_row_balances."""
    raw = type("Raw", (), {})()
    raw.source_code = "Пути"
    raw.qty = Decimal("1.000")
    raw.mass = Decimal("5.250")
    raw.series_ref = b"\x01" * 16
    raw.nomenclature_ref = b"\x02" * 16
    raw.warehouse_ref = b"\x03" * 16
    raw.warehouse_rest_ref = warehouse_rest_ref
    raw.wh_type = None
    raw.wh_type_rest = None
    raw.contract_type_d = False
    raw.measure_kind = "pcs"
    by_source: dict[str, int] = {}
    goods = gbs._to_rows([raw], by_source)[0]
    return to_capture_row_balances(goods, _AS_OF)


def test_wire_cell_is_sentinel_not_empty() -> None:
    """REQ-2: пустой СкладОст -> ячейка 32 нуля (не пустая), колонка в заголовке."""
    row = _capture_row(None)
    text = rows_csv([row], "balances")
    header, data = text.splitlines()
    cols = header.split(",")
    idx = cols.index("warehouse_rest_ref")
    assert idx == BALANCES_FIELDS.index("warehouse_rest_ref")
    cell = data.split(",")[idx]
    assert cell == SENTINEL_HEX


def test_wire_cell_keeps_real_ref() -> None:
    """Граница: настоящий СкладОст едет как есть (hex), не сентинелом."""
    row = _capture_row(b"\x0c" * 16)
    cell = rows_csv([row], "balances").splitlines()[1].split(",")[
        BALANCES_FIELDS.index("warehouse_rest_ref")
    ]
    assert cell == "0c" * 16


def test_wh_type_rest_stays_empty_cell() -> None:
    """Граница: wh_type_rest остаётся NULL-легальной ПУСТОЙ ячейкой (их §13.3) — не сентинелом."""
    row = _capture_row(None)
    data = rows_csv([row], "balances").splitlines()[1].split(",")
    assert data[BALANCES_FIELDS.index("wh_type_rest")] == ""
    assert data[BALANCES_FIELDS.index("wh_type")] == ""


def test_sentinel_is_hashed_in_fingerprint_line() -> None:
    """Отпечаток согласован с проводом: строка содержит hex-сентинел, не пустое поле."""
    from src.capture.fingerprint import row_to_line

    line = row_to_line(_capture_row(None), BALANCES_FIELDS, "balances")
    assert SENTINEL_HEX in line
