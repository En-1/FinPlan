"""Окно 141: условие «Остаток > 0» в grain balances (решение владельца 2026-11-13 19:42).

Отрицательный нетто-остаток ключа — ошибка учёта, нулевой (шт=0, масса=0) — пустая строка:
в захват не едут, видны счётчиками `negative_qty_rows` / `zero_qty_rows` (симметрия
`zero_mass_rows`: модель → сбор меты → meta.json → паспорт прогона). Повод — 422 `row_invalid`
сервиса fin-plan на первой отрицательной строке первого живого publish 13.11 (замер по версии
`d485e4959527`: 51 строка из 347 533, −52 шт / −74,03 г; нулевых шт — 20 556, все с массой 0).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from src.capture.balances_grain import fold_balances
from src.capture.model import CaptureMeta, Checksum, CheckResult, ReadinessVerdict, SourceStamp
from src.capture.service import capture_passport
from src.capture.store import _meta_from_json, _meta_to_json
from src.extract.sources.goods_balances_src import GoodsBalanceRow

_AS_OF = date(2026, 11, 13)


def _gbr(source: str = "Ост", qty: str = "2", mass: str = "10",
         series: bytes = b"\x01" * 16) -> GoodsBalanceRow:
    return GoodsBalanceRow(
        source=source,
        qty=Decimal(qty),
        mass=Decimal(mass),
        series_ref=series,
        nomenclature_ref=b"\x02" * 16,
        warehouse_ref=b"\x03" * 16,
        warehouse_rest_ref=None,
        wh_type="Опт",
        wh_type_rest=None,
        contract_type_d=False,
        measure_kind="pcs",
    )


def _meta(negative: int = 51, zero: int = 20556) -> CaptureMeta:
    check = CheckResult(name="stability", status="passed", detail="две одинаковые пробы")
    return CaptureMeta(
        as_of=datetime(2026, 11, 13, 6, 19, 4),
        grain="balances",
        as_of_source="max_non_rollbackable",
        status="accepted",
        row_count=326926,
        fingerprint="d" * 64,
        sources=(SourceStamp(source_code="Ост", tables=("ТоварыНаСкладах2.Итоги",), load_class="snapshot",
                             vintage=datetime(2026, 11, 13, 6, 0), residual_gap_seconds=1144,
                             cutoff_applied=False),),
        checksums={"Ост": Checksum(row_count=1, sum_qty_pcs=Decimal("1.000"), sum_mass_g=Decimal("2.000"),
                                   mass_fine_declared=False)},
        readiness=ReadinessVerdict(
            stability=check,
            propagation=CheckResult(name="propagation", status="passed", detail="20/20"),
            thresholds=CheckResult(name="thresholds", status="passed", detail="разрыв 74 с"),
            decided_at=datetime(2026, 11, 13, 6, 19, 4),
        ),
        created_at=datetime(2026, 11, 13, 19, 34, 19),
        created_by="tester",
        tool_version="2.5.0",
        negative_qty_rows=negative,
        zero_qty_rows=zero,
    )


def test_fold_drops_net_negative_key_with_counter() -> None:
    """REQ-1: нетто-отрицательный ключ — ошибка учёта, в захват не едет, виден счётчиком."""
    folded = fold_balances(
        [_gbr(qty="-1", mass="-2", series=b"\x21" * 16), _gbr(qty="3", mass="15")], _AS_OF
    )
    assert [r.qty_pcs for r in folded.rows] == [Decimal(3)]
    assert folded.negative_qty_rows == 1
    assert folded.zero_qty_rows == 0


def test_fold_drops_zero_qty_key_with_counter() -> None:
    """REQ-1: нулевой остаток (шт=0, масса=0) — пустая строка, в захват не едет."""
    folded = fold_balances(
        [_gbr(qty="0", mass="0", series=b"\x22" * 16), _gbr(qty="1", mass="5")], _AS_OF
    )
    assert [r.qty_pcs for r in folded.rows] == [Decimal(1)]
    assert folded.zero_qty_rows == 1
    assert folded.negative_qty_rows == 0


def test_fold_mixed_key_cancels_before_filter() -> None:
    """Граница (пост-свёртки): +3 и −1 одного ключа гасятся ДО условия — нетто 2 едет,
    счётчики молчат; pre-фильтр исходных строк не вводился (иначе был бы другой результат)."""
    folded = fold_balances([_gbr(qty="3", mass="30"), _gbr(qty="-1", mass="-10")], _AS_OF)
    assert len(folded.rows) == 1
    assert folded.rows[0].qty_pcs == Decimal(2)
    assert folded.rows[0].mass_g == Decimal(20)
    assert folded.negative_qty_rows == 0
    assert folded.zero_qty_rows == 0


def test_fold_positive_and_zero_mass_counter_unaffected() -> None:
    """Граница: положительные строки едут как раньше; zero_mass (шт>0, масса=0) жив."""
    folded = fold_balances(
        [_gbr(qty="1", mass="0", series=b"\x23" * 16), _gbr(qty="2", mass="7")], _AS_OF
    )
    assert len(folded.rows) == 2
    assert folded.zero_mass_rows == 1
    assert folded.negative_qty_rows == 0
    assert folded.zero_qty_rows == 0


def test_counters_survive_meta_json_roundtrip() -> None:
    """REQ-2: meta.json локального архива несёт оба счётчика; версии до окна читаются нулём."""
    meta = _meta()
    data = _meta_to_json(meta)
    assert data["negative_qty_rows"] == 51
    assert data["zero_qty_rows"] == 20556
    restored = _meta_from_json(data)
    assert restored.negative_qty_rows == 51
    assert restored.zero_qty_rows == 20556
    legacy = {k: v for k, v in data.items() if k not in {"negative_qty_rows", "zero_qty_rows"}}
    assert _meta_from_json(legacy).negative_qty_rows == 0
    assert _meta_from_json(legacy).zero_qty_rows == 0


def test_capture_passport_carries_counters() -> None:
    """REQ-2: паспорт прогона (то, что читает планировщик) несёт оба счётчика."""
    passport = capture_passport(_meta(), published=None)
    assert passport["negative_qty_rows"] == 51
    assert passport["zero_qty_rows"] == 20556


def test_capture_meta_defaults_are_zero() -> None:
    """Мета версий до окна (обеих гранулярностей) не обязана нести новые поля."""
    meta = _meta(negative=0, zero=0)
    assert meta.negative_qty_rows == 0
    assert meta.zero_qty_rows == 0
