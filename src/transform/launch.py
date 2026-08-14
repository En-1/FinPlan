"""Признак запуска `Биром` (ВыборкаЭталон.sel, #таб3, стр. 1087-1125). Чистая функция.

Порядок ветвей сохранён (первое совпадение выигрывает):
  1. Поле1 <> 'Остатки' И Поле1 NOT LIKE '%Зая%' → 1 (ФактПлан/ФактБрак/Коррект/ОстатокПланов/ОстаткиНепр)
  2. Авторазмещение = ИСТИНА → 0
  3. Поле2 = 'Розн'  → 0 если Авторезерв И склад-отправитель ПОДОБНО %подс%/%розн%, иначе 1
  4. Поле2 = 'Е-ком' → 0 если Авторезерв И склад-отправитель ПОДОБНО %…Силверлайт_2%/%интерн%, иначе 1
  5. КС.Наименование ПОДОБНО %Александров Г.В.% И Авторезерв → 0
  6. склад-отправитель ПОДОБНО %упак% → 1
  7. иначе → 0
"""

from __future__ import annotations

from src.models.tab_row import TabRow
from src.transform.channel import CH_ECOM, CH_RETAIL, Channel, _like
from src.transform.context import TransformContext

_TRUE = b"\x01"


def compute_birom(row: TabRow, channel: Channel, ctx: TransformContext) -> int:
    if row.source != "Остатки" and "Зая" not in row.source:
        return 1
    if row.auto_placement == _TRUE:
        return 0

    sender = ctx.warehouse_names.get(bytes(row.warehouse_sender_ref)) if row.warehouse_sender_ref else None
    auto_rez = row.auto_reservation == _TRUE

    if channel == CH_RETAIL:  # Поле2 = 'Розн'
        if auto_rez and (_like(sender, "подс") or _like(sender, "розн")):
            return 0
        return 1
    if channel == CH_ECOM:  # Поле2 = 'Е-ком'
        if auto_rez and (_like(sender, "Склад Подсортировки Розницы Силверлайт_2") or _like(sender, "интерн")):
            return 0
        return 1

    ks_name = None
    if row.cw_channel_ref:
        ks = ctx.ks_attr.get(bytes(row.cw_channel_ref))
        ks_name = ks.name if ks else None
    if _like(ks_name, "Александров Г.В.") and auto_rez:
        return 0
    if _like(sender, "упак"):
        return 1
    return 0
