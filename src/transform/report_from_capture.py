"""Сводные данные отчёта из захвата — FR-027, FR-028, FR-031.

После этапа 2.5 отчёт строится **из регистра**, а не из живой BI. Что именно строится, определяет
контракт §3: `summary` — это «гранулярность **сводных данных отчёта**, а не вывода эталона». Вывод
`build-report` — сырьё; сам отчёт — сводная таблица `Дата отчёта × Показатель × Период` по строкам
`Канал × Группа`.

## Честное ограничение

Лист «Запуск» в нынешнем виде из регистра **не воспроизводится**: в нём есть `Резерв`, `Ручник`,
`Поле3`, `Авторазмещение`, `ДатаАктуальности`, которых в регистре сознательно нет (контракт §4.2.1).
Из `summary` строятся сводные данные и сверка; из `detail` — всё, кроме перечисленных полей. Это
ограничение названо здесь, а не обнаруживается на гейте.

## Почему свёртка `detail → summary` живёт тут

Потребитель, получивший недельную версию, обязан уметь построить тот же отчёт, что и из суточной
(контракт §8: «`detail` — это `summary` плюс одно измерение»). Свёртка выполняется по тем же ключам,
что и захват, поэтому «отчёт из detail» и «отчёт из summary» одного дня совпадают по построению.
"""

from __future__ import annotations

from typing import cast

import logging
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from src.capture.model import CaptureRow, Grain

logger = logging.getLogger("finplan")


@dataclass(frozen=True)
class ReportPivotRow:
    """Строка сводных данных отчёта: `Канал × Группа × Источник × Период → меры`."""

    channel: str
    analytic_group_code: str
    analytic_group_name: str
    source_code: str
    period: date | None
    contract_type_d: bool
    qty_pcs: Decimal
    mass_g: Decimal

    @property
    def key(self) -> tuple[object, ...]:
        return (
            self.channel,
            self.analytic_group_code,
            self.source_code,
            self.period,
            self.contract_type_d,
        )


def to_summary_rows(rows: list[CaptureRow], grain: Grain) -> list[CaptureRow]:
    """Привести строки любой гранулярности к сводной.

    Для `summary` — тождественная операция. Для `detail` — свёртка по сводному ключу с отбрасыванием
    строк, не идущих в отчёт: суточный слой по определению содержит только их.
    """
    if grain == "summary":
        return rows
    acc: dict[tuple[object, ...], CaptureRow] = {}
    for row in rows:
        if not row.use_flag:
            continue
        plain = CaptureRow(
            period=row.period,
            channel=row.channel,
            analytic_group_code=row.analytic_group_code,
            analytic_group_name=row.analytic_group_name,
            source_code=row.source_code,
            contract_type_d=row.contract_type_d,
            use_flag=row.use_flag,
            qty_pcs=row.qty_pcs,
            mass_g=row.mass_g,
            # Окно 110 (Э1-Б, найдено на /speckit-review): mass_fine_g — ОБЩЕЕ поле (десятое,
            # publisher._SHARED_COLUMN_COUNT), не detail-only измерение — свёртка обязана его
            # переносить/суммировать, а не молча оставлять на дефолте Decimal(0).
            mass_fine_g=row.mass_fine_g,
        )
        key = plain.summary_key
        existing = acc.get(key)
        acc[key] = (
            plain
            if existing is None
            else replace(
                existing,
                qty_pcs=existing.qty_pcs + plain.qty_pcs,
                mass_g=existing.mass_g + plain.mass_g,
                mass_fine_g=existing.mass_fine_g + plain.mass_fine_g,
            )
        )
    return list(acc.values())


def build_pivot(rows: list[CaptureRow], grain: Grain = "summary") -> list[ReportPivotRow]:
    """Сводные данные отчёта из строк захвата, отсортированные воспроизводимо."""
    summary = to_summary_rows(rows, grain)
    pivot = [
        ReportPivotRow(
            channel=cast(str, r.channel),
            analytic_group_code=cast(str, r.analytic_group_code),
            analytic_group_name=cast(str, r.analytic_group_name),
            source_code=r.source_code,
            period=r.period,
            contract_type_d=r.contract_type_d,
            qty_pcs=r.qty_pcs,
            mass_g=r.mass_g,
        )
        for r in summary
    ]
    pivot.sort(
        key=lambda r: (
            r.channel,
            r.analytic_group_code,
            r.source_code,
            r.period or date.min,
            r.contract_type_d,
        )
    )
    logger.info("Сводные данные отчёта из захвата: строк=%d (гранулярность %s)", len(pivot), grain)
    return pivot


def totals_by_source(rows: list[CaptureRow]) -> dict[str, tuple[Decimal, Decimal]]:
    """Итоги по источникам — то, что уходит в сверку с 1С (штуки и масса)."""
    totals: dict[str, tuple[Decimal, Decimal]] = {}
    for row in rows:
        pcs, mass = totals.get(row.source_code, (Decimal(0), Decimal(0)))
        totals[row.source_code] = (pcs + row.qty_pcs, mass + row.mass_g)
    return totals


def totals_by_channel(rows: list[CaptureRow]) -> dict[str, tuple[Decimal, Decimal]]:
    """Итоги по каналам — раздел `by_channel` сверки (имена уже отчётные)."""
    totals: dict[str, tuple[Decimal, Decimal]] = {}
    for row in rows:
        ch = cast(str, row.channel)
        pcs, mass = totals.get(ch, (Decimal(0), Decimal(0)))
        totals[ch] = (pcs + row.qty_pcs, mass + row.mass_g)
    return totals


@dataclass(frozen=True)
class PivotDiff:
    """Расхождение сводных данных между двумя источниками (захват и живая BI)."""

    key: tuple[object, ...]
    left: tuple[Decimal, Decimal] | None
    right: tuple[Decimal, Decimal] | None

    def __str__(self) -> str:
        return f"{self.key}: захват={self.left}, живая BI={self.right}"


def compare_pivots(
    left: list[ReportPivotRow], right: list[ReportPivotRow]
) -> list[PivotDiff]:
    """Построчное сравнение сводных данных (SC-001).

    Сравнивается и **состав ключей**, и меры: совпадение сумм при разном числе строк означало бы, что
    расхождения компенсировали друг друга, — именно такую дыру нашёл `formula-verifier` в фиче 003
    (мутация `Поле1 > 0` → `>= 0` не меняла сумм, но давала ×3 строк).
    """
    left_map = {r.key: (r.qty_pcs, r.mass_g) for r in left}
    right_map = {r.key: (r.qty_pcs, r.mass_g) for r in right}
    diffs: list[PivotDiff] = []
    for key in sorted(set(left_map) | set(right_map), key=str):
        lhs = left_map.get(key)
        rhs = right_map.get(key)
        if lhs != rhs:
            diffs.append(PivotDiff(key=key, left=lhs, right=rhs))
    return diffs
