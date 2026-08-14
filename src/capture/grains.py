"""Свёртка `#таб` в строки захвата: сводная и детальная гранулярности (FR-009, FR-012).

## Почему это отдельная свёртка, а не переиспользование `AggRow`

Ключ агрегации отчёта (`src/transform/aggregate.py`) содержит `auto_placement`, `auto_reservation`,
`warehouse_sender_ref`, `pole3`, `actuality_month`, `ruchnik` — и **не содержит** `nomenclature_ref`,
без которого детальная гранулярность невозможна (контракт §4.2). Достроить номенклатуру из `AggRow`
нельзя: она уже свёрнута.

Суммы при этом совпадают: обе свёртки группируют **одно и то же население** (строки `#таб` с
`КоличествоШт > 0`), а группировка ассоциативна — разный набор ключей меняет число строк, но не суммы.
Именно на этом стоит приёмочное равенство SC-001.

## Что переиспользуется дословно

Фильтр `qty_pcs > 0`, `classify_channel`, `compute_birom` и правило `ВидДоговораД` берутся из тех же
функций, что и отчёт. Скопировать их сюда означало бы завести вторую реализацию одной логики — и
доказывать равенство отчёта и захвата пришлось бы для двух разных кодов, которые расходятся при первой
же правке одного из них.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal

from src.capture.analytic_groups import AnalyticGroup
from src.capture.model import CAPTURE_SOURCES, CaptureRow, Grain, as_ref
from src.config.resolved_params import CONTRACT_TYPE_WITH_TOLLER
from src.models.tab_row import TabRow
from src.transform.channel import classify_channel
from src.transform.context import TransformContext
from src.transform.launch import compute_birom

logger = logging.getLogger("finplan")

#: Код группы для строки, у которой аналитическая группа не определена. Пустая строка, а не `NULL`:
#: та же причина, что и у пустой ссылки — «нет значения» должно быть обычным значением ключа.
#:
#: Такие строки **допустимы и не роняют захват**: отсутствие аналитической группы — свойство исходных
#: данных (номенклатура без номенклатурной группы, строки B9b без документа-источника), а не дефект,
#: внесённый захватом. Но и молчать о них нельзя: соединить их с выходом на этапе 3 будет нечем,
#: поэтому их количество логируется и попадает в метаданные отдельным источником `''`.
UNKNOWN_GROUP_CODE = ""


def _contract_type_d(row: TabRow) -> bool:
    """`ВидДоговораД` — тот же предикат, что в агрегации отчёта (`aggregate.py`)."""
    return row.contract_type_ref is not None and bytes(row.contract_type_ref) == CONTRACT_TYPE_WITH_TOLLER


def _name(mapping: dict[bytes, str], ref: bytes | None) -> str:
    return mapping.get(bytes(ref), "") if ref else ""


def to_capture_row(
    row: TabRow,
    ctx: TransformContext,
    groups: dict[bytes, AnalyticGroup],
    grain: Grain,
) -> CaptureRow:
    """Одна строка `#таб` → строка захвата нужной гранулярности (до свёртки)."""
    channel = classify_channel(row, ctx)
    use_flag = compute_birom(row, channel, ctx) == 1
    group = groups.get(bytes(row.analytic_group_ref)) if row.analytic_group_ref else None

    common = CaptureRow(
        period=row.period,
        channel=channel,
        analytic_group_code=group.code if group else UNKNOWN_GROUP_CODE,
        analytic_group_name=(
            group.name if group else _name(ctx.analytic_group_names, row.analytic_group_ref)
        ),
        source_code=row.source,
        contract_type_d=_contract_type_d(row),
        use_flag=use_flag,
        qty_pcs=row.qty_pcs,
        mass_g=row.qty,
    )
    if grain == "summary":
        return common
    return replace(
        common,
        request_ref=as_ref(row.request_ref),
        request_name=_name(ctx.request_names, row.request_ref),
        plan_ref=as_ref(row.plan_ref),
        plan_name=_name(ctx.plan_names, row.plan_ref),
        cw_ref=as_ref(row.cw_field3_ref),
        cw_name=_name(ctx.cw_names, row.cw_field3_ref),
        nomenclature_ref=as_ref(row.nomenclature_ref),
        plan_type_name=_name(ctx.plan_vidplana_names, row.plan_ref),
    )


def fold(
    rows: list[TabRow],
    ctx: TransformContext,
    groups: dict[bytes, AnalyticGroup],
    grain: Grain,
) -> list[CaptureRow]:
    """Свернуть `#таб` в строки захвата.

    В `summary` попадают только строки, идущие в отчёт (`use_flag`), — контракт §3: суточный слой и
    есть источник отчёта. В `detail` остаются обе группы: строки `use_flag = 0` нужны для разбора
    «почему не запущено», ради которого недельный слой и существует.
    """
    acc: dict[tuple[object, ...], CaptureRow] = {}
    skipped_nonpositive = 0
    skipped_sources: dict[str, int] = {}
    for row in rows:
        # Состав захвата — СЕМЬ источников (контракт §4.3). `#таб` шире: он несёт ещё `ЗаяФакт` (в
        # расчётных показателях отчёта не участвует) и `Коррект` (исключён вместе с задокументированной
        # дельтой +16,1 %). Отбрасываются они здесь, явно и со счётчиком в логе, а не «не доезжают»:
        # молчаливое расхождение состава — ровно то, что должен ловить INV-3, а не создавать.
        if row.source not in CAPTURE_SOURCES:
            skipped_sources[row.source] = skipped_sources.get(row.source, 0) + 1
            continue
        # Тот же фильтр, что и в агрегации отчёта (`.sel`: таб2.КоличествоШт > 0).
        if row.qty_pcs is None or row.qty_pcs <= 0:
            skipped_nonpositive += 1
            continue
        capture_row = to_capture_row(row, ctx, groups, grain)
        if grain == "summary" and not capture_row.use_flag:
            continue
        key = capture_row.key(grain)
        existing = acc.get(key)
        if existing is None:
            acc[key] = capture_row
        else:
            acc[key] = replace(
                existing,
                qty_pcs=existing.qty_pcs + capture_row.qty_pcs,
                mass_g=existing.mass_g + capture_row.mass_g,
            )
    result = list(acc.values())
    logger.info(
        "Свёртка захвата (%s): строк=%d из #таб=%d (отброшено КоличествоШт<=0: %d; "
        "источников вне состава семи: %s)",
        grain,
        len(result),
        len(rows),
        skipped_nonpositive,
        ", ".join(f"{k}={v}" for k, v in sorted(skipped_sources.items())) or "нет",
    )
    return result


def sort_canonically(rows: list[CaptureRow], grain: Grain) -> list[CaptureRow]:
    """Канонический порядок строк — основа отпечатка и формата публикации.

    Порядок из БД не гарантирован, поэтому без сортировки отпечаток одного и того же захвата менялся бы
    от прогона к прогону, и идемпотентность публикации перестала бы работать.
    """
    return sorted(rows, key=lambda r: _sort_key(r, grain))


def _sort_key(row: CaptureRow, grain: Grain) -> tuple[object, ...]:
    """Ключ сортировки без `None`: разнотипные значения в кортеже не сравниваются."""
    return tuple(_comparable(v) for v in row.key(grain))


def _comparable(value: object) -> tuple[int, str]:
    """`None` — всегда первым, остальное — по строковому представлению.

    Нужен тотальный порядок: в ключе соседствуют `date | None`, `bytes | None`, `str` и `bool`, и
    прямое сравнение падает на первой же паре разных типов.
    """
    if value is None:
        return (0, "")
    if isinstance(value, bytes):
        return (1, value.hex())
    return (1, str(value))


def totals(rows: list[CaptureRow]) -> tuple[Decimal, Decimal]:
    """Суммы мер по всем строкам — для контрольных сумм и быстрых сверок."""
    return (
        sum((r.qty_pcs for r in rows), Decimal(0)),
        sum((r.mass_g for r in rows), Decimal(0)),
    )


def by_source(rows: list[CaptureRow]) -> dict[str, list[CaptureRow]]:
    """Строки по источникам — для контрольных сумм по каждому из семи."""
    grouped: dict[str, list[CaptureRow]] = defaultdict(list)
    for row in rows:
        grouped[row.source_code].append(row)
    return dict(grouped)
