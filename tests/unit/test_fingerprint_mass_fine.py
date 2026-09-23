"""`mass_fine_g` в отпечатке и контрольных суммах — окно 110, Э1-Б. T022 (tasks.md), FR-011/FR-012.

`_FIELDS` — источник и отпечатка, и колонок провода (`publisher.SUMMARY_COLUMNS`/`DETAIL_COLUMNS`,
`docs/capture/fingerprint.py` докстринг): `mass_fine_g` обязан быть в этом единственном списке, а не
переписан рядом.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.capture.fingerprint import _FIELDS, checksums, fingerprint
from src.capture.model import CaptureRow
from src.capture.publisher import DETAIL_COLUMNS, SUMMARY_COLUMNS


def _row(mass_fine: str = "5.850", **over) -> CaptureRow:
    base = dict(
        period=date(2026, 8, 1), channel="Остатки ОСП", analytic_group_code="00002",
        analytic_group_name="Массовка", source_code="ФактПлан", contract_type_d=False,
        use_flag=True, qty_pcs=Decimal(10), mass_g=Decimal("10.000"),
        mass_fine_g=Decimal(mass_fine),
    )
    base.update(over)
    return CaptureRow(**base)


def test_mass_fine_g_is_in_fields_right_after_mass_g() -> None:
    idx_mass = _FIELDS.index("mass_g")
    assert _FIELDS[idx_mass + 1] == "mass_fine_g"


def test_mass_fine_g_is_a_shared_summary_column() -> None:
    """F8.4: соседи приняли меру десятым ОБЩИМ полем — она обязана быть и в summary, и в detail."""
    assert "mass_fine_g" in SUMMARY_COLUMNS
    assert "mass_fine_g" in DETAIL_COLUMNS


def test_checksums_include_mass_fine_g() -> None:
    rows = [_row(mass_fine="5.850"), _row(mass_fine="2.925", source_code="ФактБрак")]
    result = checksums(rows)
    total = sum((c.sum_mass_fine_g for c in result.values()), Decimal(0))
    assert total == Decimal("8.775")


def test_fingerprint_changes_when_mass_fine_g_changes() -> None:
    """Отпечаток обязан зависеть от НОВОЙ меры — иначе изменение mass_fine_g не даст новую версию."""
    base = [_row(mass_fine="5.850")]
    changed = [_row(mass_fine="9.999")]
    assert fingerprint(base, "summary") != fingerprint(changed, "summary")


def test_fingerprint_stable_when_mass_fine_g_unchanged() -> None:
    a = [_row(mass_fine="5.850")]
    b = [_row(mass_fine="5.850")]
    assert fingerprint(a, "summary") == fingerprint(b, "summary")
