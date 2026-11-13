"""Окно 140: mass_fine_g на проводе balances — пустая ячейка, NULL-ключ (ТЗ §8.2, мандат 121).

Мера чистоты для balances не объявлена: «0.000» отвергается CHECK приёмника fin-plan (§6.2);
пустая ячейка + отсутствие ключа `sum_mass_fine_g` в checksums = NULL («меры нет») — приём 2xx
(их подтверждение §8.2). Существующие зерна (summary/detail) не меняются: их мера реальна,
ключ и значение остаются.
"""

from __future__ import annotations

import gzip
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from src.capture.fingerprint import (
    BALANCES_FIELDS,
    checksums,
    normalize,
    row_to_line,
    wire_value,
)
from src.capture.model import (
    CaptureMeta,
    CaptureRow,
    Checksum,
    CheckResult,
    Grain,
    ReadinessVerdict,
    SourceStamp,
)
from src.capture.publisher import meta_payload, rows_csv
from src.capture.store import read_rows_csv_gz, write_rows_csv_gz

AS_OF = datetime(2026, 11, 12, 6, 0, 14)


def _balance_row(**overrides: object) -> CaptureRow:
    base: dict[str, object] = {
        "period": date(2026, 11, 12),
        "channel": None,
        "analytic_group_code": None,
        "analytic_group_name": None,
        "source_code": "Ост",
        "contract_type_d": False,
        "use_flag": True,
        "qty_pcs": Decimal("3.000"),
        "mass_g": Decimal("7.250"),
        "mass_fine_g": Decimal(0),  # модель остаётся не-Optional (мандат 121)
        "series_ref": bytes.fromhex("11" * 16),
        "nomenclature_ref": bytes.fromhex("22" * 16),
        "warehouse_ref": bytes.fromhex("33" * 16),
    }
    base.update(overrides)
    return CaptureRow(**base)  # type: ignore[arg-type]


def _meta(grain: Grain, fine: Checksum | None = None) -> CaptureMeta:
    check = CheckResult(name="stability", status="passed", detail="две одинаковые пробы")
    fine = fine or Checksum(
        row_count=1,
        sum_qty_pcs=Decimal("3.000"),
        sum_mass_g=Decimal("7.250"),
        mass_fine_declared=grain != "balances",
    )
    return CaptureMeta(
        as_of=AS_OF,
        grain=grain,
        as_of_source="max_non_rollbackable",
        status="accepted",
        row_count=1,
        fingerprint="a" * 64,
        sources=(
            SourceStamp(
                source_code="Ост" if grain == "balances" else "ФактПлан",
                tables=("ТоварыНаСкладах2.Итоги",),
                load_class="snapshot",
                vintage=datetime(2026, 11, 12, 5, 55),
                residual_gap_seconds=74,
                cutoff_applied=False,
                threshold_seconds=86400,
            ),
        ),
        checksums={fine_source(grain): fine},
        readiness=ReadinessVerdict(
            stability=check,
            propagation=CheckResult(name="propagation", status="passed", detail="20/20"),
            thresholds=CheckResult(name="thresholds", status="passed", detail="разрыв 74 с"),
            decided_at=AS_OF,
        ),
        created_at=AS_OF,
        created_by="tester",
        tool_version="2.5.0",
    )


def fine_source(grain: Grain) -> str:
    return "Ост" if grain == "balances" else "ФактПлан"


def test_balances_wire_cell_empty_header_keeps_column() -> None:
    """REQ-1: колонка в заголовке есть, ячейка пустая — не «0.000»."""
    text = rows_csv([_balance_row()], "balances")
    header, data = text.splitlines()
    assert header == ",".join(BALANCES_FIELDS)
    assert "mass_fine_g" in BALANCES_FIELDS
    assert data.rsplit(",", 1)[1] == ""
    assert "0.000" not in data


def test_summary_wire_cell_keeps_value() -> None:
    """Граница: существующие зерна не тронуты — у summary значение едет как есть."""
    row = _balance_row(
        channel="Остатки Выст",
        analytic_group_code="00002",
        analytic_group_name="Массовка",
        source_code="ФактПлан",
        mass_fine_g=Decimal("5.850"),
        series_ref=None,
        nomenclature_ref=None,
        warehouse_ref=None,
    )
    assert rows_csv([row], "summary").splitlines()[1].rsplit(",", 1)[1] == "5.850"


def test_meta_payload_balances_has_no_mass_fine_keys() -> None:
    """REQ-2: итог и по-источникам — ключа sum_mass_fine_g нет (= NULL у приёмника, §8.2)."""
    payload = meta_payload(_meta("balances"))
    assert set(payload["checksums"]) == {"qty_pcs", "mass_g"}
    per_source = payload["source_diagnostics"]["checksums_by_source"]["Ост"]
    assert set(per_source) == {"row_count", "qty_pcs", "mass_g"}


def test_meta_payload_summary_keeps_mass_fine_key() -> None:
    """Граница: у summary мера объявлена — ключ остаётся и в итоге, и по источникам."""
    payload = meta_payload(
        _meta(
            "summary",
            fine=Checksum(
                row_count=1,
                sum_qty_pcs=Decimal("3.000"),
                sum_mass_g=Decimal("7.250"),
                sum_mass_fine_g=Decimal("5.850"),
            ),
        )
    )
    assert payload["checksums"]["mass_fine_g"] == "5.850"
    by_source = payload["source_diagnostics"]["checksums_by_source"]["ФактПлан"]
    assert by_source["mass_fine_g"] == "5.850"


def test_checksums_declared_flag_is_grain_scoped() -> None:
    """REQ-3: balances — не объявлена; вызов без grain (ЗЗ-путь) — объявлена."""
    fine = checksums([_balance_row()], "balances")["Ост"]
    assert fine.mass_fine_declared is False
    legacy = checksums([_balance_row()])["Ост"]
    assert legacy.mass_fine_declared is True


def test_balances_fingerprint_line_omits_zero_cell() -> None:
    """REQ-4: отпечаток согласован с проводом — «0.000» в mass_fine-позиции нет."""
    row = _balance_row()
    assert wire_value(row, "mass_fine_g", "balances") is None
    assert wire_value(row, "mass_fine_g", "summary") == Decimal(0)
    line = row_to_line(row, BALANCES_FIELDS, "balances")
    assert "0.000" not in line
    assert line.endswith("\x1f")  # mass_fine_g — последнее поле BALANCES_FIELDS
    assert normalize(wire_value(row, "mass_fine_g", "balances")) == ""


def test_archive_round_trip_empty_cell_reads_as_zero(tmp_path: Path) -> None:
    """REQ-6: архив согласован с проводом (пустая ячейка), чтение даёт Decimal(0) в памяти."""
    path = tmp_path / "rows.csv.gz"
    write_rows_csv_gz(path, [_balance_row()], "balances")
    raw = gzip.decompress(path.read_bytes()).decode("utf-8-sig")
    fields = raw.splitlines()[0].split(";")
    data = raw.splitlines()[1].split(";")
    assert fields.index("mass_fine_g") == 9  # 10-я колонка _FIELDS, сразу после mass_g
    assert data[9] == ""
    restored = read_rows_csv_gz(path, "balances")
    assert restored[0].mass_fine_g == Decimal(0)
