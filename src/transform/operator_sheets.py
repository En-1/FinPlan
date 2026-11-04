"""Лист-источник оператора — окно 110, Э1-Б.

Собирает 8-колоночный плоский выход из уже вычисленного `AggRow` (этап 2) по правилу, буквально
перенесённому из PowerQuery, которым рабочий файл оператора сегодня собирается (владелец,
2026-09-23; docs/contracts/operator-sheets-sample-powerquery-2026-09-23.txt). Полное описание —
specs/006-operator-sheets/spec.md, раздел «Правило сборки листа»; data-model.md §5.

**Правило НЕ переоткрывается здесь** — это перенос факта, а не новое проектирование (research.md R4–R6).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from src.transform.aggregate import AggRow
from src.transform.channel import CH_EXHIBITION, CH_OSP
from src.transform.context import TransformContext
from src.transform.fineness import Metal, group_name_of, metal_from_group_name

logger = logging.getLogger("finplan")

# Блоки, которые попадают в лист напрямую (без синтеза) — группы А1/А2 PowerQuery.
_DIRECT_BLOCKS = frozenset({"ЗаяНеСогл", "ЗаяУтв", "Остатки", "ОстаткиНепр", "Коррект", "ОстатокПланов"})
# Из них эти три читаются ОБОИМИ путями (без ограничения по каналу — А1 закрывает не-выставочные
# каналы, А2 — выставочные; вместе они покрывают всё население блока).
_CHANNEL_SPLIT_BLOCKS = frozenset({"Остатки", "ОстаткиНепр", "ОстатокПланов"})
# Эти читаются ТОЛЬКО у не-выставочных каналов (FR-002 «Правило сборки листа», группа А1) — у
# выставочных каналов эти блоки на листе не появляются (кроме СИНТЕЗИРОВАННОГО ЗаяУтв, см. А3).
_NON_EXHIBITION_ONLY_BLOCKS = _DIRECT_BLOCKS - _CHANNEL_SPLIT_BLOCKS

# Каналы, для которых блок `ЗаяУтв` читается НЕ напрямую, а синтезируется (FR-002.3, PowerQuery А3).
_EXHIBITION_CHANNELS = frozenset({CH_EXHIBITION, CH_OSP})

# Источники, публикуемые как есть для ВСЕХ каналов (PowerQuery А5).
_PLAIN_ALL_CHANNELS_BLOCKS = frozenset({"ФактПлан", "ФактБрак"})


@dataclass(frozen=True)
class OperatorSheetRow:
    """Строка листа-источника (8 колонок контракта, `Монтировка` не хранится — всегда пусто)."""

    channel: str       # Поле2
    group_name: str     # Группа
    block: str            # Поле1
    period: date          # FR-005: всегда настоящая дата (третий уровень правила — reporting_month)
    mass_g: Decimal        # Масса
    metal: Metal             # Металл
    mass_fine_g: Decimal      # Масса в чистоте


def is_warehouse_excluded(warehouse_name: str | None) -> bool:
    """FR-002.1: `СкладОтправитель`, содержащий подстроку «емонт» или «секц», исключается.

    `None`/неразрешённое имя склада — строка НЕ исключается (edge case spec.md: фильтр не применяется,
    а не трактуется как ошибка). Регистрозависимо буквально — PowerQuery оператора вызывает
    `Text.Contains([СкладОтправитель], "емонт")` без явного `Comparer.OrdinalIgnoreCase`, а
    `Text.Contains` в Power Query M по умолчанию — ordinal, регистрозависимое сравнение (уточнено на
    `/speckit-verify`, 2026-09-24; более ранний докстринг утверждал обратное — фактическая ошибка).
    Подстроки в самом запросе — строчными («емонт», «секц»), поэтому «Ремонт» (со строчным «емонт»
    после заглавной «Р») совпадает, а «Секция» (заглавная «С») — НЕТ, совпадает только «секция» со
    строчной.
    """
    if warehouse_name is None:
        return False
    return "емонт" in warehouse_name or "секц" in warehouse_name


def _group_name(agg: AggRow, ctx: TransformContext) -> str:
    """Тонкая обёртка над общей `fineness.group_name_of` (найдено на `/speckit-review`: тот же паттерн
    `ref → имя` был продублирован здесь и в `fineness.py::resolve_row_fine_result` буквально)."""
    return group_name_of(agg.analytic_group_ref, ctx)


def _population(agg_rows: list[AggRow], ctx: TransformContext, reporting_month: date) -> list[AggRow]:
    """FR-002: `Биром=1` + склад-отправитель не «Ремонт»/«…секц…» (FR-002.1).

    Период нормализуется ЗДЕСЬ, ДО любой группировки (`r.period or reporting_month`) — третий уровень
    правила `Период` (PowerQuery: `Table.ReplaceValue(..., null, Date.From(ТекМес), ...)`, найдено на
    живом прогоне, T014). Если подставлять его ПОСЛЕ группировки, строка без периода и строка с
    периодом, совпавшим с `reporting_month`, слились бы в РАЗНЫЕ ключи `combined`, а затем — в два
    разных `OperatorSheetRow` с ОДИНАКОВЫМ итоговым ключом (нарушение FR-003, «0 дублей»).
    """
    result = []
    for r in agg_rows:
        if r.birom != 1:
            continue
        sender_ref = bytes(r.warehouse_sender_ref) if r.warehouse_sender_ref else None
        sender_name = ctx.warehouse_names.get(sender_ref) if sender_ref else None
        if is_warehouse_excluded(sender_name):
            continue
        result.append(r if r.period is not None else replace(r, period=reporting_month))
    return result


def _sum_direct(rows: list[AggRow], ctx: TransformContext, blocks: frozenset[str], *, exhibition: bool | None) -> dict[tuple[str, str, str, date], tuple[Decimal, Decimal]]:
    """Группировка (channel, group, block, period) → (Σmass_g, Σmass_fine_g) — PowerQuery А1/А2/А5."""
    acc: dict[tuple[str, str, str, date], tuple[Decimal, Decimal]] = {}
    for r in rows:
        if r.source not in blocks:
            continue
        is_exh = r.channel in _EXHIBITION_CHANNELS
        if exhibition is not None and is_exh != exhibition:
            continue
        assert r.period is not None, "_population обязана нормализовать период до вызова этой функции"
        key = (r.channel, _group_name(r, ctx), r.source, r.period)
        qty, qty_fine = acc.get(key, (Decimal(0), Decimal(0)))
        acc[key] = (qty + r.qty, qty_fine + r.qty_fine)
    return acc


def _synthetic_zayautv_exhibition(rows: list[AggRow], ctx: TransformContext) -> dict[tuple[str, str, str, date], tuple[Decimal, Decimal]]:
    """FR-002.3 (PowerQuery А3): для каналов Выст/ОСП `ЗаяУтв` = `ФактПлан` − `ФактБрак`.

    Масса в чистоте — тот же знаковый перенос (симметричное обобщение, PowerQuery этой меры не знал:
    её здесь не было до окна 110). Блок при этом теряет собственное измерение группировки «источник»
    (PowerQuery группирует БЕЗ Поле1 перед релейблингом) — намеренно, перенесено буквально.
    """
    acc: dict[tuple[str, str, date], tuple[Decimal, Decimal]] = {}
    for r in rows:
        if r.source not in _PLAIN_ALL_CHANNELS_BLOCKS or r.channel not in _EXHIBITION_CHANNELS:
            continue
        sign = Decimal(1) if r.source == "ФактПлан" else Decimal(-1)
        assert r.period is not None, "_population обязана нормализовать период до вызова этой функции"
        key = (r.channel, _group_name(r, ctx), r.period)
        qty, qty_fine = acc.get(key, (Decimal(0), Decimal(0)))
        acc[key] = (qty + sign * r.qty, qty_fine + sign * r.qty_fine)
    return {(channel, group, "ЗаяУтв", period): v for (channel, group, period), v in acc.items()}


def _subset_zayautvd(rows: list[AggRow], ctx: TransformContext) -> dict[tuple[str, str, str, date], tuple[Decimal, Decimal]]:
    """FR-002.2 (PowerQuery А6): `ЗаяУтвД` — подмножество `ЗаяУтв` с `ВидДоговораД='Д'`, релейблено.

    Строка с `vid_dogovor_d='Д'` также попадает в обычный `ЗаяУтв` (через `_sum_direct`, без фильтра
    по виду договора) — сумма по блокам не аддитивна для этой пары (FR-002.2), это факт формата.
    """
    acc: dict[tuple[str, str, date], tuple[Decimal, Decimal]] = {}
    for r in rows:
        if r.source != "ЗаяУтв" or r.vid_dogovor_d != "Д":
            continue
        assert r.period is not None, "_population обязана нормализовать период до вызова этой функции"
        key = (r.channel, _group_name(r, ctx), r.period)
        qty, qty_fine = acc.get(key, (Decimal(0), Decimal(0)))
        acc[key] = (qty + r.qty, qty_fine + r.qty_fine)
    return {(channel, group, "ЗаяУтвД", period): v for (channel, group, period), v in acc.items()}


class OperatorSheetGranularityError(RuntimeError):
    """В2 (окно 131, замер 116 п.6): пересечение ключей листа оператора при слиянии словарей.

    Ключ строки `(channel, group_name, block, period)` обязан принадлежать ровно одному слагаемому
    правила сборки: повтор — это удвоение строки на листе (масса посчитается дважды), а не «обновление».
    До окна `dict.update` молча перезаписывал значение последним слагаемым, и размножение было
    неотличимо от корректной сборки. Класс — «нарушение гранулярности», отказ прогона, а не тихая
    замена (тот же стиль отказа, что `GranularityViolation` структурного гейта запросов).
    """


def _absorb(
    combined: dict[tuple[str, str, str, date], tuple[Decimal, Decimal]],
    incoming: dict[tuple[str, str, str, date], tuple[Decimal, Decimal]],
    origin: str,
) -> None:
    """Влить слагаемое правила сборки в общий словарь, ОТКАЗАВ при пересечении ключей (В2).

    `origin` называет слагаемое в сообщении отказа: без имени источник коллизии пришлось бы искать
    по шести вызовам вслепую.
    """
    clash = combined.keys() & incoming.keys()
    if clash:
        sample = ", ".join(str(k) for k in sorted(clash, key=repr)[:5])
        more = f" (и ещё {len(clash) - 5})" if len(clash) > 5 else ""
        raise OperatorSheetGranularityError(
            f"пересечение ключей листа оператора при слиянии слагаемого «{origin}»: {sample}{more}. "
            "Ключ (channel, group_name, block, period) обязан принадлежать одному слагаемому правила — "
            "тихая перезапись скрыла бы удвоение строки."
        )
    combined.update(incoming)


def build_operator_sheet_rows(
    agg_rows: list[AggRow], ctx: TransformContext, *, reporting_month: date,
) -> list[OperatorSheetRow]:
    """Собрать строки листа-источника из `AggRow` по правилу PowerQuery (группы А1–А6).

    Блок `СОстСУ` (B8, PowerQuery А4) не реализован — источник не извлекается проектом («дельта
    этапа 1», FR-002.4); в эталонном файле у него 0 строк (research.md R7).

    `reporting_month` — третий уровень правила `Период` (PowerQuery: `Table.ReplaceValue(..., null,
    Date.From(ТекМес), ..., {"Период"})`, найдено на живом прогоне — 2026-09-23, T014): часть блоков
    (`ОстатокПланов`, `ЗаяНеСогл`, `Коррект` — `TabRow`, докстринг `SourceKind`, NULL для B5/B7) у
    источника периода не имеет вовсе. Без подстановки FR-005 («Период — настоящая дата во всех
    строках») было бы невыполнимо на живых данных, хотя в примере файла оператора (730 строк) все
    периоды были датами — операторская подстановка это и объясняет.
    """
    population = _population(agg_rows, ctx, reporting_month)

    combined: dict[tuple[str, str, str, date], tuple[Decimal, Decimal]] = {}
    _absorb(combined, _sum_direct(population, ctx, _NON_EXHIBITION_ONLY_BLOCKS, exhibition=False),
            "А1 не-выставочные, прямые блоки")
    _absorb(combined, _sum_direct(population, ctx, _CHANNEL_SPLIT_BLOCKS, exhibition=False),
            "А1 не-выставочные, блоки с расщеплением канала")
    _absorb(combined, _sum_direct(population, ctx, _CHANNEL_SPLIT_BLOCKS, exhibition=True),
            "А2 выставочные, блоки с расщеплением канала")
    _absorb(combined, _synthetic_zayautv_exhibition(population, ctx),
            "А3 синтезированный ЗаяУтв выставочных каналов")
    _absorb(combined, _sum_direct(population, ctx, _PLAIN_ALL_CHANNELS_BLOCKS, exhibition=None),
            "А5 все каналы, как есть")
    _absorb(combined, _subset_zayautvd(population, ctx), "А6 подмножество ЗаяУтвД")

    rows = [
        OperatorSheetRow(
            channel=channel, group_name=group_name, block=block, period=period,
            mass_g=qty, metal=metal_from_group_name(group_name), mass_fine_g=qty_fine,
        )
        for (channel, group_name, block, period), (qty, qty_fine) in combined.items()
    ]
    logger.info("Лист-источник: строк=%d (из групп AggRow=%d)", len(rows), len(population))
    return rows
