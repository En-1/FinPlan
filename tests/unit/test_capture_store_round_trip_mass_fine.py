"""`mass_fine_g` переживает round-trip через `CSV.gz` — окно 110, Э1-Б.

Найдено на `/speckit-verify` (2026-09-24): `write_rows_csv_gz` уже писала меру (`_FIELDS` её несёт), а
`store._record_to_row`/`db_reader._row_from_db` не читали её обратно — round-trip молча терял
опубликованное число. Живой тест на это (`tests/integration/test_capture_equals_live.py::
test_measures_survive_serialization_exactly`) сегодня скипается по свежести `as_of`, поэтому нужен и
детерминированный unit-тест, не зависящий от живых данных.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from src.capture.model import CaptureRow
from src.capture.store import read_rows_csv_gz, write_rows_csv_gz


def _row(mass_fine_g: Decimal) -> CaptureRow:
    return CaptureRow(
        period=date(2026, 8, 1), channel="Остатки ОСП", analytic_group_code="00002",
        analytic_group_name="Массовка", source_code="ФактПлан", contract_type_d=False,
        use_flag=True, qty_pcs=Decimal("5.000"), mass_g=Decimal("7.250"),
        mass_fine_g=mass_fine_g,
    )


def test_mass_fine_g_survives_csv_gz_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "rows.csv.gz"
    original = [_row(Decimal("4.241"))]
    write_rows_csv_gz(path, original, "summary")
    restored = read_rows_csv_gz(path, "summary")
    assert len(restored) == 1
    assert restored[0].mass_fine_g == Decimal("4.241")


def test_mass_fine_g_zero_survives_round_trip(tmp_path: Path) -> None:
    """Нулевая мера — не то же самое, что «поля нет»; обе стороны обязаны различать этот случай."""
    path = tmp_path / "rows.csv.gz"
    write_rows_csv_gz(path, [_row(Decimal("0"))], "summary")
    restored = read_rows_csv_gz(path, "summary")
    assert restored[0].mass_fine_g == Decimal("0")
