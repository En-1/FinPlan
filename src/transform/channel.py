"""Классификация канала сбыта `Поле2` и признак «Ручник» (ВыборкаЭталон.sel, #таб2, стр. 975-1024).

Чистые функции над строкой `#таб` + контекст-лукапы. Порядок ветвей CASE сохранён (первое совпадение).
1С `ПОДОБНО '%x%'` — регистронезависимо → Python `x.lower() in name.lower()`.
"""

from __future__ import annotations

from src.config.resolved_params import (
    RETAIL_DEPT_CLOSED,
    RETAIL_DEPT_CLOSING_LEGAL_CHANGE,
    RETAIL_DEPT_NOT_ORDERING,
    RETAIL_DEPT_WORKING,
)
from src.models.tab_row import TabRow
from src.transform.context import TransformContext

# Склады.НаправлениеБизнеса — строковые значения (не GUID), params.md.
BUSINESS_RETAIL = "Розничное подразделение"  # @Розница
BUSINESS_ECOM = "Интернет площадка (МП)"      # @ЕКОМ

_RETAIL_PARENTS = {RETAIL_DEPT_CLOSED, RETAIL_DEPT_NOT_ORDERING, RETAIL_DEPT_CLOSING_LEGAL_CHANGE, RETAIL_DEPT_WORKING}

Channel = str  # 'Розн'|'Е-ком'|'Выст'|'Казахстан'|'ВЭД'|'Сетевики+ТМ'|'Суриков'|'ОСП'


def _like(name: str | None, needle: str) -> bool:
    return name is not None and needle.lower() in name.lower()


def classify_channel(row: TabRow, ctx: TransformContext) -> Channel:
    # таб.Ссылка ЕСТЬ NULL → ОСП (нет документа-источника: B9b и т.п.)
    if row.request_ref is None:
        return "ОСП"
    ks = ctx.ks_attr.get(bytes(row.cw_channel_ref)) if row.cw_channel_ref else None
    parent = ks.subdivision_parent_ref if ks else None
    nb = ks.business_direction if ks else None
    if (parent is not None and bytes(parent) in _RETAIL_PARENTS) or nb == BUSINESS_RETAIL:
        return "Розн"
    if nb == BUSINESS_ECOM:
        return "Е-ком"
    subname = ks.subdivision_name if ks else None
    if _like(subname, "Выст") and not _like(subname, "Казах"):
        return "Выст"
    if _like(subname, "Казах") or _like(ks.head_p2_name if ks else None, "Казах"):
        return "Казахстан"
    head = ks.head_ref if ks else None
    shish_head = ctx.shish.get(bytes(row.cw_channel_ref)) if row.cw_channel_ref else None
    ks_name = ks.name if ks else None
    if ctx.flags(head).ved or ctx.flags(shish_head).ved or _like(ks_name, "Александров Г.В."):
        return "ВЭД"
    if ctx.flags(head).brusov or ctx.flags(shish_head).brusov:
        return "Сетевики+ТМ"
    if ctx.flags(head).surikov or ctx.flags(shish_head).surikov:
        return "Суриков"
    return "ОСП"


def is_ruchnik(row: TabRow, ctx: TransformContext) -> int:
    """1, если группа Рарус номенклатуры содержит «ручн» (и номенклатура задана)."""
    if row.nomenclature_ref is None:
        return 0
    attrs = ctx.nom_attrs.get(bytes(row.nomenclature_ref))
    if attrs and _like(attrs.rarus_group_name, "ручн"):
        return 1
    return 0
