"""Grain `sales` (фича 008): INV-S, свёртка, строка захвата, провод/отпечаток, поезд, ретенция.

Моки — в модуле-владельце guard'а (канон: `test_zero_mass_counters.py`): SQL нового источника
здесь не гоняется, проверяется механика вокруг него. Живые проверки (состав веток, ФЗ
аналитгруппы) — `data_dependent` набор.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from src.capture import scheduled as s
from src.capture.fingerprint import (
    _FIELDS,
    BALANCES_FIELDS,
    SALES_FIELDS,
    checksums,
    fields_for,
    normalize,
    wire_value,
)
from src.capture.model import EMPTY_GROUP_CODE, SALES_SOURCES, CaptureMeta, CaptureRow, Checksum
from src.capture.publisher import columns_for, rows_csv
from src.capture.retention import DEFAULT_LIMITS
from src.capture.sales_grain import fold_sales, to_capture_row_sales
from src.capture.validate import (
    assert_valid,
    check_rows,
    check_sales_rows,
)
from src.extract.sources.sales_src import (
    ECOM_ORGS,
    SalesRow,
    _sample_org_filter,
    sales_window,
)

_AS_OF_DT = datetime(2026, 11, 30, 8, 30)
_PERIOD = date(2026, 11, 1)  # бакет месяца факта


def _sr(
    contractor: bytes = b"\x01" * 16,
    contract_type_d: bool = False,
    channel: str | None = "ВЭД",
    dept_group: str | None = "Остатки ОСП",
    group_code: str | None = "00002",
    group_name: str | None = "Цепи",
    qty: str = "3",
    mass: str = "9.5",
    cost_rub: str | None = "1500.00",
    unrecognized: int = 0,
) -> SalesRow:
    return SalesRow(
        contractor_ref=contractor,
        contract_type_d=contract_type_d,
        channel=channel,
        dept_group=dept_group,
        nomenclature_ref=b"\x02" * 16,
        series_ref=b"\x03" * 16,
        analytic_group_code=group_code,
        analytic_group_name=group_name,
        qty_pcs=Decimal(qty),
        mass_g=Decimal(mass),
        cost_rub=Decimal(cost_rub) if cost_rub is not None else None,
        period=_PERIOD,
        unrecognized=unrecognized,
    )


# --- Строка захвата: маппинг полей (data-model §1) -------------------------------------------------


def test_to_capture_row_sales_mapping() -> None:
    row = to_capture_row_sales(_sr(contract_type_d=True))
    assert row.period == _PERIOD  # бакет месяца факта, НЕ as_of (§4.7: особая ось)
    assert row.source_code == "Продажи"
    assert row.contract_type_d is True
    assert row.channel == "ВЭД"  # дословный литерал ТипПодр, не отчётный канал §4.5
    assert row.dept_group == "Остатки ОСП"
    assert row.use_flag is True  # гасить нечем: сентинела периода нет
    assert row.qty_pcs == Decimal("3")
    assert row.mass_g == Decimal("9.5")
    assert row.cost_rub == Decimal("1500.00")
    assert row.series_ref == b"\x03" * 16
    assert row.nomenclature_ref == b"\x02" * 16


def test_to_capture_row_sales_branch23_nulls_and_group_sentinel() -> None:
    """Ветки 2–4: NULL-измерения по построению; пустая группа — сентинел '00000' (§4.4)."""
    row = to_capture_row_sales(_sr(channel=None, dept_group=None, group_code=None, group_name=None))
    assert row.channel is None
    assert row.dept_group is None
    assert row.analytic_group_code == EMPTY_GROUP_CODE
    assert row.analytic_group_name == "00000"


def test_sales_key_is_query_grain() -> None:
    row = to_capture_row_sales(_sr())
    key = row.sales_key
    assert key == (
        row.period,
        row.source_code,
        row.contractor_ref,
        row.contract_type_d,
        row.channel,
        row.analytic_group_code,
        row.dept_group,
        row.nomenclature_ref,
        row.series_ref,
    )
    assert row.key("sales") == key  # диспетчер key() ведёт в sales_key


# --- Свёртка: NULL-руб, нетто, счётчики ---------------------------------------------------------------


def test_fold_sales_null_rub_counter() -> None:
    """NULL-маска «мера не объявлена для строки»: NULL остаётся NULL и считается счётчиком."""
    folded = fold_sales([_sr(cost_rub=None), _sr(contractor=b"\x09" * 16)])
    assert folded.null_rub_rows == 1
    assert folded.rows[0].cost_rub is None
    assert folded.rows[1].cost_rub == Decimal("1500.00")


def test_fold_sales_null_plus_value_merges_as_1c_sum() -> None:
    """NULL+число = число, NULL+NULL = NULL — СУММА 1С пропускает NULL (дословно)."""
    base = dict(contractor=b"\x01" * 16, qty="1", mass="1")
    folded = fold_sales([
        _sr(cost_rub=None, **base),
        _sr(cost_rub="10.00", **base),
        _sr(cost_rub="5.00", **base),
    ])
    assert len(folded.rows) == 1
    assert folded.rows[0].cost_rub == Decimal("15.00")
    assert folded.null_rub_rows == 0

    folded2 = fold_sales([_sr(cost_rub=None, **base), _sr(cost_rub=None, **base)])
    assert folded2.rows[0].cost_rub is None
    assert folded2.null_rub_rows == 1


def test_fold_sales_aggregates_measures_and_netto() -> None:
    """Возвраты — отрицательные строки: свёртка в нетто, фильтр «> 0» НЕ применяется."""
    base = dict(contractor=b"\x01" * 16)
    folded = fold_sales([
        _sr(qty="5", mass="10", cost_rub="100.00", **base),
        _sr(qty="-2", mass="-4", cost_rub="-40.00", **base),
    ])
    assert len(folded.rows) == 1
    assert folded.rows[0].qty_pcs == Decimal("3")
    assert folded.rows[0].mass_g == Decimal("6")
    assert folded.rows[0].cost_rub == Decimal("60.00")


def test_fold_sales_counters() -> None:
    folded = fold_sales([
        _sr(cost_rub=None),
        _sr(group_code=None, group_name=None),
        _sr(contractor=b"\x09" * 16, unrecognized=2),
    ])
    assert folded.empty_group_rows == 1
    assert folded.unrecognized_registrar_rows == 2


# --- INV-S (validate) ---------------------------------------------------------------------------------


def _assert_sales(rows: list[CaptureRow], **kw) -> None:
    assert_valid(rows, "sales", checksums=checksums(rows), declared_as_of=_AS_OF_DT,
                 applied_as_of=_AS_OF_DT, **kw)


def test_inv_s1_rejects_foreign_source() -> None:
    row = to_capture_row_sales(_sr())
    rows = [row]
    codes = {v.code for v in check_sales_rows(rows)}
    assert codes == set()  # валидная строка: нарушений нет
    bad = CaptureRow(**{**row.__dict__, "source_code": "ЗаяФакт"})  # чужой источник
    violations = check_sales_rows([bad])
    assert [v.code for v in violations] == ["INV-S1"]


def test_inv_s3_rejects_short_and_missing_refs() -> None:
    row = to_capture_row_sales(_sr())
    bad = CaptureRow(**{**row.__dict__, "contractor_ref": b"\x01" * 8})
    codes = {v.code for v in check_sales_rows([bad])}
    assert "INV-S3" in codes

    none_ref = CaptureRow(**{**row.__dict__, "series_ref": None})
    codes = {v.code for v in check_sales_rows([none_ref])}
    assert "INV-S3" in codes


def test_inv_s3_rejects_empty_group_columns() -> None:
    row = to_capture_row_sales(_sr())
    bad = CaptureRow(**{**row.__dict__, "analytic_group_code": "", "analytic_group_name": ""})
    codes = {v.code for v in check_sales_rows([bad])}
    assert "INV-S3" in codes  # группа NOT NULL: сентинел '00000', не пустота


def test_inv_s4_counter_must_match_rows() -> None:
    rows = [to_capture_row_sales(_sr(cost_rub=None))]
    violations = check_sales_rows(rows, null_rub_declared=0)
    assert [v.code for v in violations] == ["INV-S4"]
    assert not check_sales_rows(rows, null_rub_declared=1)


def test_check_rows_dispatches_sales_before_inv1() -> None:
    """channel 'ВЭД' — дословный литерал ТипПодр: без ветки по grain INV-1 дал бы ложный отказ
    (значение не входит в отчётные восемь §4.5)."""
    rows = [to_capture_row_sales(_sr())]
    assert check_rows(rows, "sales") == []


def test_assert_valid_sales_green() -> None:
    """Валидная строка с NULL-руб проходит INV целиком: NULL не считается нулём (INV-5
    сходится: сумма по не-NULL), состав/ссылки/сентинелы зелёные."""
    rows = [to_capture_row_sales(_sr(cost_rub=None))]
    _assert_sales(rows)


# --- Контрольные суммы: руб-мера (INV-2/INV-5) --------------------------------------------------------


def test_checksums_rub_only_for_sales() -> None:
    rows = [to_capture_row_sales(_sr()), to_capture_row_sales(_sr(cost_rub=None, contractor=b"\x09" * 16))]
    sums = checksums(rows, "sales")
    assert sums["Продажи"].sum_rub == Decimal("1500.00")  # NULL-строка не увеличивает сумму
    assert sums["Продажи"].mass_fine_declared is False  # чистота не объявлена и для sales
    # Меры прочих grain руб не несут: None = «мера не объявлена», не ноль
    assert sums["Продажи"].sum_rub is not None


def test_checksums_rub_is_none_for_legacy_grains() -> None:
    row = to_capture_row_sales(_sr())
    sums = checksums([row], "summary")
    assert sums["Продажи"].sum_rub is None


def test_check_checksums_rub_mismatch_rejected() -> None:
    from src.capture.validate import check_checksums

    rows = [to_capture_row_sales(_sr())]
    declared = {"Продажи": Checksum(row_count=1, sum_qty_pcs=Decimal("3"), sum_mass_g=Decimal("9.5"),
                                    sum_rub=Decimal("999.00"))}
    violations = check_checksums(rows, declared)
    assert [v.code for v in violations] == ["INV-5"]
    assert "руб=999.00" in violations[0].message


# --- Отпечаток и провод: SALES_FIELDS, payload существующих grain не меняется ------------------------


def test_fields_for_sales_and_legacy_untouched() -> None:
    assert fields_for("sales") == SALES_FIELDS
    # Канонические наборы существующих grain не изменились (идемпотентность переиздания)
    assert fields_for("summary") == _FIELDS
    assert fields_for("balances") == BALANCES_FIELDS


def test_sales_fields_content() -> None:
    assert SALES_FIELDS == (
        "period", "source_code", "contractor_ref", "contract_type_d", "channel",
        "analytic_group_code", "analytic_group_name", "dept_group", "nomenclature_ref",
        "series_ref", "use_flag", "qty_pcs", "mass_g", "mass_fine_g", "cost_rub",
    )


def test_wire_value_mass_fine_not_declared_for_sales() -> None:
    row = to_capture_row_sales(_sr())
    assert wire_value(row, "mass_fine_g", "sales") is None  # мера не объявлена — пустая ячейка
    assert wire_value(row, "cost_rub", "sales") == Decimal("1500.00")


def test_rows_csv_sales_header_and_null_cells() -> None:
    rows = [
        to_capture_row_sales(_sr()),
        to_capture_row_sales(_sr(cost_rub=None, contractor=b"\x09" * 16)),
    ]
    csv_text = rows_csv(rows, "sales")
    lines = csv_text.splitlines()
    assert lines[0].split(",") == list(SALES_FIELDS)  # columns_for == fields_for (один источник)
    # NULL-cost_rub — пустая ячейка, mass_fine_g — пустая (мера не объявлена)
    fields_last = lines[2].split(",")
    assert fields_last[SALES_FIELDS.index("cost_rub")] == ""
    assert fields_last[SALES_FIELDS.index("mass_fine_g")] == ""
    assert fields_last[SALES_FIELDS.index("qty_pcs")] == "3.000"


def test_columns_for_sales() -> None:
    assert columns_for("sales") == SALES_FIELDS


def test_normalize_decimal_rub_scale() -> None:
    # Каноническая шкала провода — 3 знака (fingerprint.normalize): руб едет как 1500.000
    assert normalize(Decimal("1500.00")) == "1500.000"


# --- Реестр источников и grain-состав ------------------------------------------------------------------


def test_registry_sales_blocks() -> None:
    from src.config.source_registry import BY_NAME

    assert "sales" in BY_NAME["РегистрыНакопления.Продажи"].blocks  # блок bal расширен
    assert "sales" in BY_NAME["Документы.РеализацияТоваровУслуг"].blocks
    # Новые fact-записи домена: полиморфные шапки + ДР + ОРП
    for name in (
        "Документы.РеализацияТоваровУслуг.ДополнительныеРеквизиты",
        "Документы.ВозвратТоваровОтПокупателя",
        "Документы.КорректировкаРеализации",
        "Документы.ОтчетОРозничныхПродажах",
    ):
        table = BY_NAME[name]
        assert "sales" in table.blocks
        assert table.in_as_of  # fact-источники участвуют в расчёте as_of (правило 12)


def test_grain_sources_composition() -> None:
    from src.capture.service import _GRAIN_SOURCES, _SOURCE_TABLES

    assert _GRAIN_SOURCES["sales"] == SALES_SOURCES
    assert _SOURCE_TABLES["Продажи"] == (
        "РегистрыНакопления.Продажи",
        "Документы.РеализацияТоваровУслуг",
        "Документы.РеализацияТоваровУслуг.ДополнительныеРеквизиты",
        "Документы.ВозвратТоваровОтПокупателя",
        "Документы.КорректировкаРеализации",
        "Документы.ОтчетОРозничныхПродажах",
    )


# --- Окно периода и sample-срез ------------------------------------------------------------------------


def test_sales_window_half_open() -> None:
    assert sales_window(date(2026, 11, 30)) == (date(2026, 10, 1), date(2026, 12, 1))
    assert sales_window(date(2026, 12, 1)) == (date(2026, 11, 1), date(2027, 1, 1))
    assert sales_window(date(2026, 1, 15)) == (date(2025, 12, 1), date(2026, 2, 1))


def test_sample_org_filter_whitelist() -> None:
    assert _sample_org_filter(None) == ""
    assert _sample_org_filter(ECOM_ORGS[0]) == f"  AND o.Наименование = N'{ECOM_ORGS[0]}'"
    with pytest.raises(ValueError, match="белый список"):
        _sample_org_filter("ЗАО Ромашка")


# --- Поезд: шаг после balances --------------------------------------------------------------------------


def test_scheduled_sales_flags_and_argv() -> None:
    assert s.EXIT_SALES_FAILED == 33
    assert s._resolve_sales({}) is False  # ручной прогон — шаг тяжёлый, осознанный
    assert s._resolve_sales({"CI_PIPELINE_SOURCE": "schedule"}) is True
    assert s._resolve_sales({"SALES_CAPTURE": "1"}) is True
    assert s._resolve_sales({"SALES_CAPTURE": "0", "CI_PIPELINE_SOURCE": "schedule"}) is False
    assert s.sales_capture_argv(publish=False) == [s.sys.executable, "-m", "src.cli", "capture-sales"]
    assert s.sales_capture_argv(publish=True)[-1] == "--publish"


# --- Ретенция ------------------------------------------------------------------------------------------------


def test_retention_sales_limit() -> None:
    assert DEFAULT_LIMITS["sales"] == 6  # старт от порядка величины; пересчёт от первого тела


# --- Круг 1 (verify): счётчики домена и окно периода в метаданных ----------------------------------


def _sales_meta(**kw: object) -> "CaptureMeta":
    from src.capture.model import CheckResult, ReadinessVerdict

    def _check(name: str) -> CheckResult:
        return CheckResult(name=name, status="passed", detail="")

    base: dict[str, object] = dict(
        as_of=_AS_OF_DT, grain="sales", as_of_source="test", status="accepted",
        row_count=1, fingerprint="0" * 64, sources=(), checksums={},
        readiness=ReadinessVerdict(
            stability=_check("stability"), propagation=_check("propagation"),
            thresholds=_check("thresholds"), decided_at=_AS_OF_DT,
        ),
        created_at=_AS_OF_DT, created_by="test", tool_version="test",
        null_rub_rows=1, future_period_cut_rows=2, unrecognized_registrar_rows=3,
        adm_deleted_rows=4, period_from=date(2026, 10, 1), period_to=date(2026, 12, 1),
    )
    base.update(kw)
    return CaptureMeta(**base)  # type: ignore[arg-type]


def test_capture_meta_sales_counters_and_window_in_passport() -> None:
    """Круг 1 (verify, must_fix 1–2): счётчики и окно едут в паспорт версии."""
    from src.capture.service import capture_passport

    passport = capture_passport(_sales_meta(), None)
    assert passport["null_rub_rows"] == 1
    assert passport["future_period_cut_rows"] == 2
    assert passport["unrecognized_registrar_rows"] == 3
    assert passport["adm_deleted_rows"] == 4
    assert passport["period_from"] == "2026-10-01"
    assert passport["period_to"] == "2026-12-01"


def test_capture_meta_sales_fields_default_for_legacy() -> None:
    """Поля с умолчаниями: прочие grain их не несут (None/0), legacy-чтение не ломается."""
    meta = _sales_meta(unrecognized_registrar_rows=0, adm_deleted_rows=0,
                       period_from=None, period_to=None)
    assert meta.period_from is None
    assert meta.adm_deleted_rows == 0
