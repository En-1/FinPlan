"""Unit-тест применения корректировок заявок (tasks.md T023).

Проверяет: несколько последовательных корректировок в источнике уже агрегированы SQL-запросом
(SUM+GROUP BY) в одну актуальную сумму — apply_corrections лишь заменяет qty/qty_pcs заявки на этот
агрегат, не складывая с исходной строкой (spec.md Edge Case: «актуальное состояние, не промежуточные»).
"""

from __future__ import annotations

from datetime import date

from src.config.resolved_params import (
    STATUS_APPROVED,
    SUPPLIER_KOSTROMA_CHAIN_FACTORY,
    SUPPLIER_TOPAZ_KOYUZ,
)
from src.extract.corrections import EMPTY_SERIES, CorrectionTotal, apply_corrections, extract_corrections
from src.models.contractor_warehouse import ContractorWarehouse
from src.models.request import RequestLine

CW = ContractorWarehouse(kind="warehouse", raw_guid=b"\x00" * 16, warehouse_ref=b"\x01" * 16)


def _request(request_ref: bytes, nomenclature_ref: bytes, qty: float) -> RequestLine:
    return RequestLine(
        request_ref=request_ref,
        request_date=date(2026, 7, 1),
        status="approved",
        nomenclature_ref=nomenclature_ref,
        qty_pcs=qty,
        qty=qty,
        has_correction=False,
        has_reservation=False,
        contractor_warehouse=CW,
    )


def test_correction_replaces_quantity_not_adds() -> None:
    req = _request(b"\x10" * 16, b"\x20" * 16, qty=5.0)
    correction = CorrectionTotal(
        request_ref=b"\x10" * 16, nomenclature_ref=b"\x20" * 16, qty_pcs=3.0, qty=3.0
    )

    result = apply_corrections([req], [correction])

    assert len(result) == 1
    assert result[0].qty == 3.0  # заменено корректировкой, а не 5.0 + 3.0
    assert result[0].has_correction is True


def test_request_without_correction_is_unchanged() -> None:
    req = _request(b"\x10" * 16, b"\x20" * 16, qty=5.0)

    result = apply_corrections([req], corrections=[])

    assert result == [req]
    assert result[0].has_correction is False


def test_extract_filters_series_and_binds_empty_guid(monkeypatch) -> None:
    """Г1 (окно 133): отбор выгрузки симметричен расчёту B7 — серия = пустой GUID (`corrections_src.py`).

    Негатив: снятие фильтра серии из SQL ИЛИ сдвиг параметра-GUID (порядок связывания) красит тест —
    до окна 133 выгрузка брала и серийные корректировки, которых нет в населении расчёта.
    fetch_all мокается в модуле-владельце (`src.extract.corrections`) — гейтовый вызов идёт оттуда.
    """
    captured: dict[str, object] = {}

    def fake_fetch_all(conn, sql, params):
        captured["sql"], captured["params"] = sql, params
        return []

    monkeypatch.setattr("src.extract.corrections.fetch_all", fake_fetch_all)
    extract_corrections(object(), date0=date(2026, 1, 1), date1=date(2026, 6, 1))

    sql = " ".join(str(captured["sql"]).split())
    params = captured["params"]
    assert "кт.СерияНоменклатуры = ?" in sql, "фильтр серии отсутствует в выгрузке корректировок"
    # полное равенство кортежа (review 136, круг 1): ловит сдвиг порядка связывания И уход от
    # одностатусного фильтра B7 в qual — расширенный до IN (?, ?) отбор дал бы 8 позиций кортежа
    assert params == (
        STATUS_APPROVED,
        date(2026, 1, 1),
        SUPPLIER_TOPAZ_KOYUZ,
        SUPPLIER_KOSTROMA_CHAIN_FACTORY,
        date(2026, 6, 1),
        EMPTY_SERIES,
        date(2026, 6, 1),
    )
