"""Grain `balances`: строка товарного домена → строка захвата и свёртка по `balances_key`.

Фича 007 (контракт §4.6, data-model.md §1/§4). Отдельный конвейер от ЗЗ-домена
(`grains.to_capture_row`/`fold`): вход — `GoodsBalanceRow` (уровень таб2 единого запроса), у
которого нет каналов/периодов/чистоты — эти механики ЗЗ к нему неприменимы. Payload и ветки
существующих grain не затрагиваются.

Семантика полей для balances-строк (§4.6):
* `period` = `as_of` («остаток НА дату слепка»);
* `channel`/`analytic_group_*` = `None` — измерений нет на гранулярности (§4.4);
* `use_flag` = `True` — флаг «строка используется», не измерение (гасить нечем: сентинела
  периода здесь не существует);
* `mass_fine_g` = 0 при `mass_fine_declared = False` — мера чистоты не объявлена (окно 121).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from src.capture.model import BALANCES_SOURCES, CaptureRow
from src.extract.sources.goods_balances_src import GoodsBalanceRow

logger = logging.getLogger("finplan")


def to_capture_row_balances(row: GoodsBalanceRow, as_of: date) -> CaptureRow:
    """`GoodsBalanceRow` → `CaptureRow` grain `balances` (до свёртки)."""
    return CaptureRow(
        period=as_of,
        channel=None,
        analytic_group_code=None,
        analytic_group_name=None,
        source_code=row.source,
        contract_type_d=row.contract_type_d,
        use_flag=True,
        qty_pcs=row.qty,
        mass_g=row.mass,
        mass_fine_g=Decimal(0),
        series_ref=row.series_ref,
        nomenclature_ref=row.nomenclature_ref,
        warehouse_ref=row.warehouse_ref,
        warehouse_rest_ref=row.warehouse_rest_ref,
        wh_type=row.wh_type,
        wh_type_rest=row.wh_type_rest,
    )


@dataclass(frozen=True)
class BalancesFoldResult:
    """Строки захвата balances и счётчики конвенций домена.

    Счётчики считаются по строкам ЗАХВАТА (после свёртки) — та же конвенция единиц, что у
    `FoldResult` ЗЗ-домена (`grains.py`): счётчик сопоставим с `row_count` версии.
    """

    rows: list[CaptureRow]
    #: «шт > 0, масса = 0» — вес серии не заполнен в справочнике (прецедент окна 121):
    #: payload не меняется, ноль остаётся нулём, дефект виден в метаданных.
    zero_mass_rows: int
    #: Окно 141 (условие «Остаток > 0», решение владельца 13.11): нетто-отрицательные остатки
    #: ключей — ошибки учёта; в захват не едут, видны счётчиком (симметрия `zero_mass_rows`).
    negative_qty_rows: int
    #: Окно 141: нулевые остатки (шт=0, масса=0) — пустые строки, в захват не едут.
    zero_qty_rows: int
    #: Строк домена вне состава {Ост, Пути, Резерв} — отбрасываются явно со счётчиком,
    #: а не «не доезжают» (тот же довод, что у ЗЗ-`fold`: молчаливое расхождение состава —
    #: то, что должен ловить инвариант состава, а не создавать).
    skipped_sources: dict[str, int]


def fold_balances(rows: list[GoodsBalanceRow], as_of: date) -> BalancesFoldResult:
    """Свернуть строки товарного домена в захват grain `balances`.

    Свёртка дословна; условие «Остаток > 0» (окно 141, решение владельца 13.11) применяется
    ПОСТ-свёртки к нетто-остатку ключа: отрицательный — ошибка учёта, нулевой (шт=0, масса=0) —
    пустой; оба в захват не едут и видны счётчиками. Pre-фильтр исходных строк не вводится:
    компоненты одного ключа гасятся свёрткой раньше условия (до окна фильтра не было вовсе —
    дословность отменена решением владельца, повод — 422 row_invalid приёмника на publish 13.11).
    """
    acc: dict[tuple[object, ...], CaptureRow] = {}
    skipped_sources: dict[str, int] = {}
    for row in rows:
        if row.source not in BALANCES_SOURCES:
            skipped_sources[row.source] = skipped_sources.get(row.source, 0) + 1
            continue
        capture_row = to_capture_row_balances(row, as_of)
        key = capture_row.balances_key
        existing = acc.get(key)
        if existing is None:
            acc[key] = capture_row
        else:
            acc[key] = replace(
                existing,
                qty_pcs=existing.qty_pcs + capture_row.qty_pcs,
                mass_g=existing.mass_g + capture_row.mass_g,
            )
    folded_all = list(acc.values())
    # Окно 141 (условие «Остаток > 0», решение владельца 13.11): нетто-отрицательный остаток
    # ключа — ошибка учёта, нулевой (шт=0, масса=0) — пустой; в захват не едут, видны счётчиками.
    negative_qty = sum(1 for r in folded_all if r.qty_pcs < 0)
    zero_qty = sum(1 for r in folded_all if r.qty_pcs == 0)
    result = [r for r in folded_all if r.qty_pcs > 0]
    zero_mass = sum(1 for r in result if r.qty_pcs > 0 and r.mass_g == 0)
    logger.info(
        "Свёртка захвата (balances): строк=%d из таб2=%d (источников вне состава {%s}: %s); "
        "zero-mass (шт>0, масса=0) — %d строк; Остаток > 0 (окно 141): отрицательных %d, "
        "нулевых %d — в захват не едут",
        len(result),
        len(rows),
        ", ".join(BALANCES_SOURCES),
        ", ".join(f"{k}={v}" for k, v in sorted(skipped_sources.items())) or "нет",
        zero_mass,
        negative_qty,
        zero_qty,
    )
    return BalancesFoldResult(
        rows=result,
        zero_mass_rows=zero_mass,
        negative_qty_rows=negative_qty,
        zero_qty_rows=zero_qty,
        skipped_sources=skipped_sources,
    )
