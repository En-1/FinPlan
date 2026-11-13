"""Grain `balances` (фича 007): INV-B, свёртка, строка захвата, провод/отпечаток, поезд, ретенция.

Моки — в модуле-владельце guard'а (канон: `test_zero_mass_counters.py`): SQL нового источника
здесь не гоняется, проверяется механика вокруг него. Живые проверки — `data_dependent` набор.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import pytest

from src.capture import scheduled as s
from src.capture.balances_grain import fold_balances, to_capture_row_balances
from src.capture.fingerprint import BALANCES_FIELDS, _FIELDS, fields_for, fingerprint, row_to_line
from src.capture.model import BALANCES_SOURCES, CaptureRow
from src.capture.publisher import columns_for, rows_csv
from src.capture.retention import DEFAULT_LIMITS
from src.capture.validate import (
    CaptureValidationError,
    assert_valid,
    check_balances_rows,
    rejection_summary,
)
from src.extract.sources.goods_balances_src import GoodsBalanceRow, goods_balances_params

_AS_OF = date(2026, 11, 9)


def _gbr(
    source: str = "Ост",
    qty: str = "2",
    mass: str = "10",
    series: bytes = b"\x01" * 16,
    wh_type: str | None = "Опт",
    wh_type_rest: str | None = None,
    contract_type_d: bool = False,
    measure_kind: str = "pcs",
) -> GoodsBalanceRow:
    return GoodsBalanceRow(
        source=source,
        qty=Decimal(qty),
        mass=Decimal(mass),
        series_ref=series,
        nomenclature_ref=b"\x02" * 16,
        warehouse_ref=b"\x03" * 16,
        warehouse_rest_ref=wh_type_rest and b"\x04" * 16,
        wh_type=wh_type,
        wh_type_rest=wh_type_rest,
        contract_type_d=contract_type_d,
        measure_kind=measure_kind,  # type: ignore[arg-type]
    )


def _capture_rows(**kw) -> list[CaptureRow]:
    return [to_capture_row_balances(_gbr(**kw), _AS_OF)]


def _checksums_stub(rows: list[CaptureRow]) -> dict[str, object]:
    from src.capture.fingerprint import checksums

    return checksums(rows)


_AS_OF_DT = datetime(2026, 11, 9, 8, 30)


def _assert_balances(rows: list[CaptureRow], **kw) -> None:
    assert_valid(rows, "balances", checksums=_checksums_stub(rows), declared_as_of=_AS_OF_DT,
                 applied_as_of=_AS_OF_DT, **kw)


# ── INV-B: нарушение ровно одного кода, видимость через rejection_summary ────────────────────────


def test_inv_b1_rejects_source_outside_domain() -> None:
    rows = _capture_rows(source="Заявки")
    with pytest.raises(CaptureValidationError) as ei:
        _assert_balances(rows)
    assert ei.value.codes == ("INV-B1",)
    assert "INV-B1" in rejection_summary(ei.value)["violated_invariants"]


def test_inv_b1_accepts_all_three_domain_sources() -> None:
    for source in BALANCES_SOURCES:
        _assert_balances(_capture_rows(source=source))


def test_inv_b3_rejects_short_series_ref() -> None:
    rows = _capture_rows(series=b"\x01" * 15)
    with pytest.raises(CaptureValidationError) as ei:
        _assert_balances(rows)
    assert ei.value.codes == ("INV-B3",)


def test_inv_b3_rejects_none_series_ref() -> None:
    row = to_capture_row_balances(_gbr(), _AS_OF)
    rows = [
        CaptureRow(
            period=row.period, channel=None, analytic_group_code=None, analytic_group_name=None,
            source_code=row.source_code, contract_type_d=False, use_flag=True,
            qty_pcs=Decimal(1), mass_g=Decimal(1), series_ref=None,
        )
    ]
    with pytest.raises(CaptureValidationError) as ei:
        _assert_balances(rows)
    assert ei.value.codes == ("INV-B3",)


def test_inv_b3_allows_none_warehouse_rest_by_construction() -> None:
    """`warehouse_rest_ref`/`wh_type_rest` = None — по построению источника (§4.6), не дефект."""
    _assert_balances(_capture_rows(wh_type_rest=None))


def test_inv_b4_counter_mismatch_is_rejected() -> None:
    violations = check_balances_rows(_capture_rows(), zero_mass_declared=7)
    assert [v.code for v in violations] == ["INV-B4"]


def test_inv_b4_counter_matches_recount() -> None:
    assert check_balances_rows(_capture_rows(), zero_mass_declared=0) == []


def test_balances_rows_do_not_trigger_zz_invariants() -> None:
    """`channel`/`analytic_group_*` = None и `period` = as_of законны: INV-1/INV-9/INV-10 молчат."""
    _assert_balances(_capture_rows())


# ── строка захвата: семантика полей §4.6 ─────────────────────────────────────────────────────────


def test_to_capture_row_balances_field_semantics() -> None:
    row = to_capture_row_balances(_gbr(contract_type_d=True, wh_type_rest="Опт"), _AS_OF)
    assert row.period == _AS_OF
    assert row.channel is None and row.analytic_group_code is None and row.analytic_group_name is None
    assert row.use_flag is True
    assert row.mass_fine_g == Decimal(0)  # мера не объявлена (окно 121)
    assert row.contract_type_d is True
    assert row.wh_type == "Опт" and row.wh_type_rest == "Опт"
    # ключ: зерно таб2 (контракт §4.6)
    assert row.balances_key == (
        _AS_OF, "Ост", b"\x01" * 16, b"\x02" * 16, b"\x03" * 16, b"\x04" * 16, "Опт", "Опт",
    )


def test_balances_key_distinguishes_wh_type() -> None:
    a = to_capture_row_balances(_gbr(wh_type="Опт"), _AS_OF)
    b = to_capture_row_balances(_gbr(wh_type="ОптКлиенты"), _AS_OF)
    assert a.balances_key != b.balances_key


# ── свёртка ──────────────────────────────────────────────────────────────────────────────────────


def test_fold_balances_sums_same_grain() -> None:
    rows = [_gbr(qty="2", mass="10"), _gbr(qty="3", mass="15")]
    folded = fold_balances(rows, _AS_OF)
    assert len(folded.rows) == 1
    assert folded.rows[0].qty_pcs == Decimal(5)
    assert folded.rows[0].mass_g == Decimal(25)


def test_fold_balances_keeps_distinct_wh_type_rest() -> None:
    folded = fold_balances(
        [_gbr(wh_type_rest=None), _gbr(wh_type_rest="Опт")], _AS_OF
    )
    assert len(folded.rows) == 2


def test_fold_balances_zero_mass_counter() -> None:
    folded = fold_balances(
        [_gbr(qty="1", mass="0", series=b"\x11" * 16), _gbr(qty="1", mass="5", series=b"\x12" * 16)],
        _AS_OF,
    )
    assert folded.zero_mass_rows == 1


def test_fold_balances_zero_mass_is_post_fold() -> None:
    """Счётчик — по строкам ЗАХВАТА (конвенция единиц, как у ЗЗ-`FoldResult`): нулевая масса,
    «растворившаяся» в ненулевую при свёртке одного зерна, счётчиком не считается."""
    folded = fold_balances(
        [_gbr(qty="1", mass="0"), _gbr(qty="1", mass="5")], _AS_OF
    )
    assert len(folded.rows) == 1
    assert folded.zero_mass_rows == 0


def test_fold_balances_skips_foreign_sources_with_counter() -> None:
    folded = fold_balances([_gbr(source="Заявки"), _gbr()], _AS_OF)
    assert len(folded.rows) == 1
    assert folded.skipped_sources == {"Заявки": 1}


def test_fold_balances_negative_qty_is_not_zero_mass() -> None:
    """Мутация «>= 0» вместо «> 0» в предикате zero-mass ловится здесь; после окна 141
    отрицательный остаток в результат не доходит вовсе — счётчик zero-mass его не считает
    (выжившая мутация зондирования, T013)."""
    folded = fold_balances([_gbr(qty="-1", mass="0", series=b"\x21" * 16)], _AS_OF)
    assert folded.zero_mass_rows == 0
    assert folded.rows == []
    assert folded.negative_qty_rows == 1


def test_fold_balances_drops_negative_qty() -> None:
    """Окно 141 (решение владельца 13.11): условие «Остаток > 0» — нетто-отрицательный остаток
    ключа считается ошибкой учёта и в захват не едет; дословность отменена этим решением."""
    folded = fold_balances([_gbr(qty="-1", mass="0")], _AS_OF)
    assert folded.rows == []
    assert folded.negative_qty_rows == 1


# ── отпечаток и провод: набор полей ПО GRAIN (регрессия существующих) ────────────────────────────


def test_fields_for_balances_is_own_set() -> None:
    assert fields_for("balances") == BALANCES_FIELDS
    assert fields_for("summary") == _FIELDS
    assert fields_for("detail") == _FIELDS
    # канал/группа в провод balances не едут (§4.6)
    assert "channel" not in BALANCES_FIELDS
    assert "analytic_group_code" not in BALANCES_FIELDS
    assert set(BALANCES_FIELDS) <= set(_FIELDS) | {"series_ref", "warehouse_ref",
                                                  "warehouse_rest_ref", "wh_type", "wh_type_rest"}


def test_existing_grain_fingerprint_regression_after_fields_for() -> None:
    """Правка `fields_for` не меняет каноническую строку существующих grain: `row_to_line` без
    `fields` остаётся по `_FIELDS`, и отпечаток summary/detail байт-в-байт прежним."""
    row = _capture_rows()[0]
    assert row_to_line(row) == row_to_line(row, _FIELDS)
    assert fields_for("summary") is _FIELDS


def test_columns_for_balances_and_csv_header() -> None:
    rows = _capture_rows()
    assert columns_for("balances") == BALANCES_FIELDS
    header = rows_csv(rows, "balances").splitlines()[0]
    assert header == ",".join(BALANCES_FIELDS)


def test_fingerprint_balances_stable_and_grain_scoped() -> None:
    rows = _capture_rows()
    assert fingerprint(rows, "balances") == fingerprint(rows, "balances")
    # меняется при изменении меры — в захвате есть что хешировать
    other = _capture_rows(mass="11")
    assert fingerprint(rows, "balances") != fingerprint(other, "balances")


# ── поезд: флаг шага и argv (симметрия `_resolve_publish`) ──────────────────────────────────────


def test_resolve_balances_default_off_manual_on_schedule() -> None:
    assert s._resolve_balances({}) is False
    assert s._resolve_balances({"CI_PIPELINE_SOURCE": "schedule"}) is True
    assert s._resolve_balances({"BALANCES_CAPTURE": "1"}) is True
    assert s._resolve_balances({"CI_PIPELINE_SOURCE": "schedule", "BALANCES_CAPTURE": "0"}) is False


def test_balances_capture_argv_has_no_periods() -> None:
    argv = s.balances_capture_argv(publish=True)
    assert argv[:4] == ["-m", "src.cli", "capture-balances", "--publish"][1:] or argv[1:3] == ["-m", "src.cli"]
    assert "capture-balances" in argv
    assert "--publish" in argv
    assert not any(a.startswith("--date") for a in argv)


# ── ретенция: отдельный лимит balances (§4.2/§9) ─────────────────────────────────────────────────


def test_retention_limit_for_balances_is_conservative_until_measured() -> None:
    assert DEFAULT_LIMITS["balances"] == DEFAULT_LIMITS["detail"]
    assert DEFAULT_LIMITS["summary"] == 60


# ── параметры источника: порядок и значения (трасса params.md «Этап 4») ─────────────────────────


def test_goods_balances_params_order() -> None:
    params = goods_balances_params()
    assert len(params) == 9
    assert params[0] == "Оптовое подразделение"
    assert params[1] == "Розничное подразделение"
    assert params[2] == "Интернет площадка (МП)"
    # GUID-константы — из resolved_params (переиспользованы, не дублированы)
    from src.config.resolved_params import (
        CONTRACTOR_JEROOM, NOMENCLATURE_TYPE_ITEM, WAREHOUSE_SHOP_IN_SHOP, WHOLESALE_ROOT,
    )
    assert params[3] == NOMENCLATURE_TYPE_ITEM
    assert params[4] == WAREHOUSE_SHOP_IN_SHOP
    assert params[5] == WHOLESALE_ROOT
    assert params[7] == CONTRACTOR_JEROOM
    assert params[8] == "3999-11-01"


def test_source_code_domain_is_exactly_three() -> None:
    assert BALANCES_SOURCES == ("Ост", "Пути", "Резерв")
