"""`#ШиШ` (Выборка.sql, раздел 2) + флаги иерархии каналов (`#ИерФлаг`).

`#ШиШ`: склады группы «ШиШ» → организация → контрагент по ИНН → головной контрагент. Фильтры (Выборка):
ИНН непустой и != '0000000000'; контрагент по ИНН входит в оптовую иерархию (`#ИерФлаг.Опт=1`); имя
родителя контрагента не LIKE '%закр%'.

`#ИерФлаг`: набор флагов принадлежности узла-контрагента корням каналов (ВЭД/Брусов/Суриков/Опт),
построенный из `extract/hierarchies.extract_contractor_channel_membership` (этап 1) — используется и
здесь (фильтр Опт), и в классификации канала (`src/transform/channel.py`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pyodbc

from src.config.resolved_params import WAREHOUSE_SHOP_IN_SHOP
from src.db.connection import fetch_all
from src.extract.hierarchies import ContractorChannelMembership

logger = logging.getLogger("finplan")


@dataclass(frozen=True)
class ChannelFlags:
    """`#ИерФлаг` для одного узла-контрагента: принадлежность корням каналов."""

    ved: bool = False       # ВЭД
    brusov: bool = False    # Брусов (Сетевики)
    surikov: bool = False   # Суриков (Филиалы ОПТ)
    opt: bool = False       # Опт (оптовая торговля)


_ROOT_LABEL_TO_FLAG = {
    "вэд": "ved",
    "сетевики": "brusov",
    "филиалы_опт": "surikov",
    "опт": "opt",
}


def build_channel_flags(
    membership: list[ContractorChannelMembership],
) -> dict[bytes, ChannelFlags]:
    """Свернуть строки принадлежности (Node, root_label) в `#ИерФлаг` (Node → флаги)."""
    acc: dict[bytes, dict[str, bool]] = {}
    for m in membership:
        node = bytes(m.contractor_ref)
        flag = _ROOT_LABEL_TO_FLAG.get(m.root_label)
        if flag is None:
            continue
        acc.setdefault(node, {})[flag] = True
    return {node: ChannelFlags(**flags) for node, flags in acc.items()}


# #ШиШ: склад(Родитель=@ШиШ) → Организация → Контрагент по ИНН → ГоловнойКонтрагент, с фильтрами.
# Фильтр «в оптовой иерархии» и «родитель не закрыт» реализуем в Python по #ИерФлаг/именам, чтобы не
# дублировать рекурсию в SQL (иерархия уже выгружена этапом 1). Здесь SQL отдаёт склад+ИНН+контрагент.
_SHISH_QUERY = """
SELECT DISTINCT
    skl.Ссылка            AS warehouse_ref,
    org.ИНН               AS org_inn,
    k.Ссылка              AS contractor_ref,
    k.ГоловнойКонтрагент   AS head_contractor_ref,
    kp.Наименование        AS parent_name
FROM bigsoft5_bi_storage.dbo.[Справочники.Склады] AS skl
JOIN bigsoft5_bi_storage.dbo.[Справочники.Организации] AS org ON org.Ссылка = skl.Организация
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] AS k ON k.ИНН = org.ИНН
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] AS kp ON kp.Ссылка = k.Родитель
WHERE skl.Родитель = ?
  AND org.ИНН IS NOT NULL AND org.ИНН <> '0000000000'
"""


@dataclass(frozen=True)
class ShishRow:
    warehouse_ref: bytes
    head_contractor_ref: bytes | None


def extract_shish(
    conn: pyodbc.Connection, channel_flags: dict[bytes, ChannelFlags]
) -> dict[bytes, bytes]:
    """`#ШиШ`: склад → головной контрагент. Ключ — warehouse_ref, значение — head_contractor_ref.

    Применяет фильтры Выборка.sql в Python: контрагент по ИНН должен быть в оптовой иерархии
    (`#ИерФлаг.Опт`), имя родителя не должно содержать «закр».
    """
    rows = fetch_all(conn, _SHISH_QUERY, (WAREHOUSE_SHOP_IN_SHOP,))
    result: dict[bytes, bytes] = {}
    for row in rows:
        if row.contractor_ref is None:
            continue
        flags = channel_flags.get(bytes(row.contractor_ref))
        if flags is None or not flags.opt:
            continue
        if row.parent_name and "закр" in row.parent_name.lower():
            continue
        if row.head_contractor_ref is not None:
            head = bytes(row.head_contractor_ref)
            existing = result.get(bytes(row.warehouse_ref))
            # №3 (окно 131, замер 116 п.2): при >1 контрагенте одного ИНН победитель зависел от
            # порядка строк БД — «перезапись последним». Детерминированное правило — MIN по ссылке
            # головного контрагента: результат не зависит от порядка строк и воспроизводим
            # (принцип III). Замер 116: ИНН с >1 различным головным — 0, правило закрывает
            # латентный случай и чисел сегодня не меняет.
            if existing is None or head < existing:
                result[bytes(row.warehouse_ref)] = head
    logger.info("Выгружено складов #ШиШ (после фильтров): %d", len(result))
    return result
