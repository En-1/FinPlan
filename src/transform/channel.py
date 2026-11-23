"""Классификация канала сбыта `Поле2` и признак «Ручник» (ВыборкаЭталон.sel, #таб2, стр. 975-1024).

Чистые функции над строкой `#таб` + контекст-лукапы. Порядок ветвей CASE сохранён (первое совпадение).
1С `ПОДОБНО '%x%'` — регистронезависимо → Python `x.lower() in name.lower()`.

## Отчётные имена каналов (FR-013, решение владельца 2026-08-14)

Функция возвращает **отчётное** имя канала (`Розница`, `Остатки ОСП`, …), а не внутреннее значение
`.sel` (`Розн`, `ОСП`, …). Переименование выполняется здесь — в единственной точке производства
канала: если переименовывать позже, при записи в регистр, внутренние имена жили бы в промежуточных
структурах, логах и ключах агрегации, и одна сущность имела бы два имени.

Соответствие ветвей CASE эталону сохранено: ниже в комментариях указано исходное значение `Поле2`,
чтобы сверка с `.sel` оставалась построчной. Словарь и обратное отображение — `src/capture/channels.py`.
"""

from __future__ import annotations

from src.capture.channels import to_report
from src.config.resolved_params import (
    RETAIL_DEPT_CLOSED,
    RETAIL_DEPT_CLOSING_LEGAL_CHANGE,
    RETAIL_DEPT_NOT_ORDERING,
    RETAIL_DEPT_WORKING,
)
from src.models.tab_row import TabRow
from src.transform.context import TransformContext

# Значения НБ — строковые имена; GUID ссылки Склады.НаправлениеБизнеса резолвится справочником
# Справочники.НаправленияБизнеса в #КСAttr (окно 153: колонка стала binary-GUID 23.11, было nvarchar).
BUSINESS_RETAIL = "Розничное подразделение"  # @Розница
BUSINESS_ECOM = "Интернет площадка (МП)"      # @ЕКОМ

_RETAIL_PARENTS = {RETAIL_DEPT_CLOSED, RETAIL_DEPT_NOT_ORDERING, RETAIL_DEPT_CLOSING_LEGAL_CHANGE, RETAIL_DEPT_WORKING}

Channel = str  # одно из восьми отчётных значений — src.capture.channels.REPORT_CHANNELS

# Отчётные имена берутся из словаря, а не пишутся здесь литералами: словарь — единственная точка
# правды о соответствии, и опечатка в литерале дала бы девятый канал, который упал бы только на INV-1.
CH_RETAIL = to_report("Розн")               # Поле2 = 'Розн'
CH_ECOM = to_report("Е-ком")                # Поле2 = 'Е-ком'
CH_EXHIBITION = to_report("Выст")           # Поле2 = 'Выст'
CH_KAZAKHSTAN = to_report("Казахстан")      # Поле2 = 'Казахстан'
CH_VED = to_report("ВЭД")                   # Поле2 = 'ВЭД'
CH_NETWORKS = to_report("Сетевики+ТМ")      # Поле2 = 'Сетевики+ТМ'
CH_SURIKOV = to_report("Суриков")           # Поле2 = 'Суриков'
CH_OSP = to_report("ОСП")                   # Поле2 = 'ОСП'


def _like(name: str | None, needle: str) -> bool:
    return name is not None and needle.lower() in name.lower()


def classify_channel(row: TabRow, ctx: TransformContext) -> Channel:
    # таб.Ссылка ЕСТЬ NULL → ОСП (нет документа-источника: B9b и т.п.)
    if row.request_ref is None:
        return CH_OSP
    ks = ctx.ks_attr.get(bytes(row.cw_channel_ref)) if row.cw_channel_ref else None
    parent = ks.subdivision_parent_ref if ks else None
    nb = ks.business_direction if ks else None
    if (parent is not None and bytes(parent) in _RETAIL_PARENTS) or nb == BUSINESS_RETAIL:
        return CH_RETAIL
    if nb == BUSINESS_ECOM:
        return CH_ECOM
    subname = ks.subdivision_name if ks else None
    if _like(subname, "Выст") and not _like(subname, "Казах"):
        return CH_EXHIBITION
    if _like(subname, "Казах") or _like(ks.head_p2_name if ks else None, "Казах"):
        return CH_KAZAKHSTAN
    head = ks.head_ref if ks else None
    shish_head = ctx.shish.get(bytes(row.cw_channel_ref)) if row.cw_channel_ref else None
    ks_name = ks.name if ks else None
    if ctx.flags(head).ved or ctx.flags(shish_head).ved or _like(ks_name, "Александров Г.В."):
        return CH_VED
    if ctx.flags(head).brusov or ctx.flags(shish_head).brusov:
        return CH_NETWORKS
    if ctx.flags(head).surikov or ctx.flags(shish_head).surikov:
        return CH_SURIKOV
    return CH_OSP


def is_ruchnik(row: TabRow, ctx: TransformContext) -> int:
    """1, если группа Рарус номенклатуры содержит «ручн» (и номенклатура задана)."""
    if row.nomenclature_ref is None:
        return 0
    attrs = ctx.nom_attrs.get(bytes(row.nomenclature_ref))
    if attrs and _like(attrs.rarus_group_name, "ручн"):
        return 1
    return 0
