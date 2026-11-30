"""Grain `sales`: строка домена продаж → строка захвата и свёртка по `sales_key`.

Фича 008 (контракт §4.7, data-model.md §1/§4). Отдельный конвейер от ЗЗ-домена
(`grains.to_capture_row`/`fold`) и от balances (`balances_grain.py`): вход — `SalesRow`
(зерно запроса 1С с бакетом месяца), у которого нет ЗЗ-механик (каналы отчётные, чистота,
периоды планов). Payload и ветки существующих grain не затрагиваются.

Семантика полей для sales-строк (§4.7):
* `period` = бакет месяца факта (`началопериода(Период, месяц)`), НЕ `as_of` — ось «месяц»,
  особая для этого grain (аналог особой оси ЗаяФакт §4.3); всегда разрешим, сентинела
  3999-11-01 не существует;
* `channel` = дословные литералы ТипПодр запроса (ВЭД/КЗХ/Сети/ОСП) — НЕ отчётные значения
  §4.5 (переименование/схлопывание — при потреблении); `None` для веток 2–4 — «измерения
  нет» (§4.4), тот же случай, что у balances;
* `analytic_group_code/name` — аналитгруппа В ЗЕРНЕ (решение владельца 27.11): потребитель
  витрины Э2 соседей не имеет BI и не может резолвить зависимость сам; пустая группа →
  сентинел `'00000'` (§4.4, конвенция ЗЗ);
* `source_code` = `'Продажи'` — единый источник домена; ветки не кодируются (clarify 27.11:
  выводимы из зерна — channel/dept_group/contract_type_d NULL → ветки 2–4, контрагент-литерал
  → ветка 4);
* `use_flag` = `True` — флаг «строка используется», не измерение (гасить нечем: сентинела
  периода нет);
* `mass_fine_g` = 0 при wire-None — мера чистоты не объявлена (механика «мера не объявлена»,
  окно 121; `cost_rub` при этом неактивен только wire-уровнем, значение несётся строкой);
* `cost_rub` = `None` — «мера не объявлена для строки» (нераспознанный вид регистратора):
  NULL по построению источника, НЕ ноль (§4.2.2); свёртка складывает только объявленные
  значения и NULL не подменяет (СУММА 1С пропускает NULL — та же семантика).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from src.capture.model import EMPTY_GROUP_CODE, EMPTY_GROUP_NAME, SALES_SOURCES, CaptureRow
from src.extract.sources.sales_src import SalesRow

logger = logging.getLogger("finplan")


def to_capture_row_sales(row: SalesRow) -> CaptureRow:
    """`SalesRow` → `CaptureRow` grain `sales` (до свёртки)."""
    return CaptureRow(
        period=row.period,
        channel=row.channel,
        analytic_group_code=row.analytic_group_code or EMPTY_GROUP_CODE,
        analytic_group_name=row.analytic_group_name or EMPTY_GROUP_NAME,
        source_code=SALES_SOURCES[0],
        contract_type_d=row.contract_type_d,
        use_flag=True,
        qty_pcs=row.qty_pcs,
        mass_g=row.mass_g,
        series_ref=row.series_ref,
        nomenclature_ref=row.nomenclature_ref,
        contractor_ref=row.contractor_ref,
        dept_group=row.dept_group,
        cost_rub=row.cost_rub,
    )


@dataclass(frozen=True)
class SalesFoldResult:
    """Строки захвата sales и счётчики конвенций домена.

    Счётчики считаются по строкам ЗАХВАТА (после свёртки) — та же конвенция единиц, что у
    `BalancesFoldResult` и ЗЗ-`FoldResult`: счётчик сопоставим с `row_count` версии.
    """

    rows: list[CaptureRow]
    #: Строки захвата с NULL-мерой `cost_rub` — «мера не объявлена для строки» (нераспознанный
    #: вид регистратора, ≈2 из 200 314 по замеру 26.11): NULL остаётся NULL, счётчик делает
    #: это видимым в метаданных (INV-S4, симметрия zero_mass_rows).
    null_rub_rows: int
    #: Строки захвата с сентинелом группы '00000' — та же конвенция, что у ЗЗ-домена
    #: (`CaptureMeta.empty_group_rows`).
    empty_group_rows: int
    #: Исходных строк ветки 1 с нераспознанным видом регистратора (до свёртки) — наблюдаемость
    #: полиморфных джойнов (FR-004); единица — строка регистра, не строка захвата.
    unrecognized_registrar_rows: int


def fold_sales(rows: list[SalesRow]) -> SalesFoldResult:
    """Свернуть строки домена продаж в захват grain `sales`.

    Свёртка defensive: SQL уже группирует по зерну запроса, межветковых пересечений ключей нет
    (фильтры веток не пересекаются — замер 26.11); аккумуляция по `sales_key` гарантирует
    идемпотентность свёртки при любых повторах ключей. Нетто-семантика: возвраты/корректировки
    входят отрицательными строками (как в запросе) и сворачиваются в нетто — фильтр «> 0»
    НЕ применяется (остаточный домен — не запас; решение владельца запросом 1С).
    """
    acc: dict[tuple[object, ...], CaptureRow] = {}
    unrecognized = 0
    for row in rows:
        unrecognized += row.unrecognized
        capture_row = to_capture_row_sales(row)
        key = capture_row.sales_key
        existing = acc.get(key)
        if existing is None:
            acc[key] = capture_row
        else:
            # NULL-руб: складываются только объявленные значения; NULL+число = число,
            # NULL+NULL = NULL (СУММА 1С пропускает NULL — дословно).
            if existing.cost_rub is None:
                merged_rub = capture_row.cost_rub
            elif capture_row.cost_rub is None:
                merged_rub = existing.cost_rub
            else:
                merged_rub = existing.cost_rub + capture_row.cost_rub
            acc[key] = replace(
                existing,
                qty_pcs=existing.qty_pcs + capture_row.qty_pcs,
                mass_g=existing.mass_g + capture_row.mass_g,
                cost_rub=merged_rub,
            )
    result = list(acc.values())
    null_rub = sum(1 for r in result if r.cost_rub is None)
    empty_group = sum(1 for r in result if r.analytic_group_code == EMPTY_GROUP_CODE)
    logger.info(
        "Свёртка захвата (sales): строк=%d из домена=%d; NULL-СтоимостьРуб (после свёртки) = %d; "
        "сентинел группы '00000' = %d; нераспознанных видов регистратора в.1 = %d исходных строк",
        len(result), len(rows), null_rub, empty_group, unrecognized,
    )
    return SalesFoldResult(
        rows=result,
        null_rub_rows=null_rub,
        empty_group_rows=empty_group,
        unrecognized_registrar_rows=unrecognized,
    )
