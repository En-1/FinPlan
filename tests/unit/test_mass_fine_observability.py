"""Сквозная наблюдаемость `sum_mass_fine_g` и счётчика масса=0 — окно 121 (нарезка E).

Дыра №2 разбора 30.10 (`docs/escalation/2026-10-30-defect-candidates-review.md`): мера считалась
отпечатком и публиковалась, но не проверялась INV-5, не сохранялась в `meta.json`, при чтении из
регистра восстанавливалась нулём, паспорт её не нёс — сверка «прочитанное == записанное» по чистоте
была невозможна, дрейф при чтении невидим. А3 той же таблицы: строки «штуки > 0, масса = 0» уходили
в payload молча, предупреждение оставалось единственным следом.

Здесь проверяется весь оставшийся путь меры: инвариант → хранение → чтение (локально и из БД) →
паспорт. Отдельная ось — различие «мера не объявлена» (`mass_fine_declared=False`, версии до окна)
и «объявлен ноль»: без него legacy-версии читались бы отказом INV-5, а подмена чистоты нулём —
ложным пропуском.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from src.capture.db_reader import _meta_from_row
from src.capture.model import Checksum
from src.capture.service import capture_passport
from src.capture.store import LocalCaptureStore
from src.capture.validate import check_checksums
from tests.contract.test_publish_payload import meta_for, summary_row
from tests.unit.test_capture_read_path import FakeRow, diagnostics


def _checksums(fine: str) -> dict[str, Checksum]:
    return {
        "ФактПлан": Checksum(
            row_count=1,
            sum_qty_pcs=Decimal("10.000"),
            sum_mass_g=Decimal("20.500"),
            sum_mass_fine_g=Decimal(fine),
        )
    }


def _meta_with_fine(fine: str | None, zero_mass_rows: int) -> object:
    """`fine=None` — legacy-версия: сумма 0 и `mass_fine_declared=False`."""
    base = meta_for("summary")
    return type(base)(
        **{
            **base.__dict__,
            "checksums": {
                "ФактПлан": Checksum(
                    row_count=1,
                    sum_qty_pcs=Decimal("10.000"),
                    sum_mass_g=Decimal("20.500"),
                    sum_mass_fine_g=Decimal(fine) if fine is not None else Decimal(0),
                    mass_fine_declared=fine is not None,
                )
            },
            "zero_mass_rows": zero_mass_rows,
        }
    )


# --- INV-5: чистота — четвёртое слагаемое --------------------------------------------------------


def test_inv5_accepts_honest_mass_fine_sum() -> None:
    rows = [summary_row(mass_fine_g=Decimal("5.850"))]
    assert check_checksums(rows, _checksums("5.850")) == []


def test_inv5_rejects_substituted_mass_fine_sum() -> None:
    """Подмена суммы чистоты обязана давать отказ — симметрично штукам и массе."""
    rows = [summary_row(mass_fine_g=Decimal("5.850"))]
    violations = check_checksums(rows, _checksums("9.999"))
    assert [v.code for v in violations] == ["INV-5"]
    assert "чистота" in str(violations[0]), "отказ обязан называть меру, по которой разошлись"


def test_inv5_rejects_declared_zero_when_rows_carry_fine() -> None:
    """Объявленный `Decimal(0)` — значение, а не «меры не было»: пропуск здесь — ложный PASS."""
    rows = [summary_row(mass_fine_g=Decimal("5.850"))]
    assert [v.code for v in check_checksums(rows, _checksums("0.000"))] == ["INV-5"]


def test_inv5_skips_mass_fine_for_legacy_versions() -> None:
    """`mass_fine_declared=False` — версия до окна: меры в метаданных не было, отказ лишил бы
    легаси аудита."""
    rows = [summary_row(mass_fine_g=Decimal("5.850"))]
    legacy = {
        "ФактПлан": Checksum(
            row_count=1,
            sum_qty_pcs=Decimal("10.000"),
            sum_mass_g=Decimal("20.500"),
            sum_mass_fine_g=Decimal(0),
            mass_fine_declared=False,
        )
    }
    assert check_checksums(rows, legacy) == []


# --- store: meta.json несёт меру, legacy читается без отказа --------------------------------------


def test_store_round_trip_restores_mass_fine_and_zero_mass_counter(tmp_path: Path) -> None:
    store = LocalCaptureStore(tmp_path)
    store.save(_meta_with_fine("5.850", 2), [summary_row(period=date(2026, 5, 1))])
    raw = json.loads(next(tmp_path.glob("*/meta.json")).read_text(encoding="utf-8"))
    assert raw["checksums"]["ФактПлан"]["sum_mass_fine_g"] == "5.850"
    assert raw["zero_mass_rows"] == 2
    restored = store.latest("summary")
    assert restored is not None
    assert restored.checksums["ФактПлан"].sum_mass_fine_g == Decimal("5.850"), (
        "дыра №2: при чтении локальной версии чистота обязана восстанавливаться, а не обнуляться"
    )
    assert restored.checksums["ФактПлан"].mass_fine_declared is True
    assert restored.zero_mass_rows == 2


def test_store_reads_legacy_meta_json_without_the_measure(tmp_path: Path) -> None:
    """`meta.json` версии до окна: ключей нет — читается как «не объявлена»/ноль, без отказа."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta_with_fine("5.850", 2), [summary_row(period=date(2026, 5, 1))])
    meta_file = next(tmp_path.glob("*/meta.json"))
    data = json.loads(meta_file.read_text(encoding="utf-8"))
    del data["checksums"]["ФактПлан"]["sum_mass_fine_g"]
    del data["zero_mass_rows"]
    meta_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    restored = LocalCaptureStore(tmp_path).latest("summary")
    assert restored is not None
    assert restored.checksums["ФактПлан"].mass_fine_declared is False, (
        "«ключа нет» — отсутствие объявления, а не ноль: INV-5 по чистоте для legacy не работает"
    )
    assert restored.checksums["ФактПлан"].sum_mass_fine_g == Decimal(0)
    assert restored.zero_mass_rows == 0


# --- db_reader: чтение версии из регистра --------------------------------------------------------


def test_db_reader_restores_mass_fine_from_diagnostics() -> None:
    """Публикация кладёт чистоту в `checksums_by_source` с окна 110 — чтение обязано её брать."""
    diag = diagnostics(
        checksums_by_source={
            "ФактПлан": {
                "row_count": 262,
                "qty_pcs": "766147.000",
                "mass_g": "762730.530",
                "mass_fine_g": "447170.610",
            }
        }
    )
    meta = _meta_from_row(FakeRow(source_diagnostics=diag))  # type: ignore[arg-type]
    assert meta.checksums["ФактПлан"].sum_mass_fine_g == Decimal("447170.610")
    assert meta.checksums["ФактПлан"].mass_fine_declared is True


def test_db_reader_reads_legacy_diagnostics_without_mass_fine_as_absent() -> None:
    diag = diagnostics()  # диагностика без ключа mass_fine_g — версия, изданная до окна 110
    meta = _meta_from_row(FakeRow(source_diagnostics=diag))  # type: ignore[arg-type]
    assert meta.checksums["ФактПлан"].mass_fine_declared is False


def test_db_reader_fallback_total_carries_the_mass_fine_column() -> None:
    """Версия без разбивки по источникам: итог чистоты — из колонки `capture_batch` (F8.4 соседа)."""
    with_fine = _meta_from_row(FakeRow(checksum_mass_fine_g=Decimal("7.775")))  # type: ignore[arg-type]
    assert with_fine.checksums[""].sum_mass_fine_g == Decimal("7.775")
    assert with_fine.checksums[""].mass_fine_declared is True
    legacy = _meta_from_row(FakeRow(checksum_mass_fine_g=None))  # type: ignore[arg-type]
    assert legacy.checksums[""].mass_fine_declared is False, "NULL — «мера не объявлена», не ноль"


def test_db_reader_reads_zero_mass_rows_from_diagnostics() -> None:
    meta = _meta_from_row(  # type: ignore[arg-type]
        FakeRow(source_diagnostics=diagnostics(zero_mass_rows=4))
    )
    assert meta.zero_mass_rows == 4
    absent = _meta_from_row(FakeRow(source_diagnostics=diagnostics()))  # type: ignore[arg-type]
    assert absent.zero_mass_rows == 0


# --- паспорт прогона ------------------------------------------------------------------------------


def test_passport_carries_mass_fine_and_zero_mass_counter() -> None:
    passport = capture_passport(_meta_with_fine("5.850", 2), published=None)
    assert passport["checksums"]["ФактПлан"]["mass_fine_g"] == "5.850"
    assert passport["zero_mass_rows"] == 2


def test_passport_names_legacy_absence_as_null_not_zero() -> None:
    passport = capture_passport(_meta_with_fine(None, 0), published=None)
    assert passport["checksums"]["ФактПлан"]["mass_fine_g"] is None, (
        "«мера не объявлена» в паспорте — null; строка \"None\" или \"0\" лгала бы о версии"
    )
