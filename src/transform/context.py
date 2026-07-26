"""Контекст трансформации — лукапы для канала/Биром/агрегации/отчёта (US2/US4).

Собирает ссылки из строк `#таб` и батч-выгружает атрибуты (переиспользуя Foundational-модули):
`#КСAttr`, `#ИерФлаг`, `#ШиШ`, `#Ном` (для «Ручник»), имена складов-отправителей, а также имена
для итогового отчёта (аналитические группы, виды планов, наименования КС).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import pyodbc

from src.db.connection import fetch_all
from src.extract.contractor_warehouse_attrs import KsAttr, extract_contractor_warehouse_attrs
from src.extract.hierarchies import extract_contractor_channel_membership
from src.extract.nomenclature import NomenclatureAttrs, extract_nomenclature_attrs
from src.extract.shish import ChannelFlags, build_channel_flags, extract_shish
from src.models.tab_row import TabRow

logger = logging.getLogger("finplan")

_BATCH = 1000


def _names(conn: pyodbc.Connection, table: str, refs: set[bytes]) -> dict[bytes, str]:
    """Ref → Наименование для набора ссылок (батчами)."""
    clean = [r for r in refs if r]
    result: dict[bytes, str] = {}
    for i in range(0, len(clean), _BATCH):
        chunk = clean[i : i + _BATCH]
        ph = ", ".join("?" for _ in chunk)
        q = f"SELECT Ссылка AS ref, Наименование AS name FROM bigsoft5_bi_storage.dbo.[{table}] WHERE Ссылка IN ({ph})"
        for row in fetch_all(conn, q, tuple(chunk)):
            if row.name is not None:
                result[bytes(row.ref)] = row.name
    return result


@dataclass(frozen=True)
class TransformContext:
    ks_attr: dict[bytes, KsAttr]                 # КС (канал/КС1) → атрибуты #КСAttr
    channel_flags: dict[bytes, ChannelFlags]     # узел-контрагент → флаги #ИерФлаг
    shish: dict[bytes, bytes]                     # склад → головной контрагент ШиШ
    nom_attrs: dict[bytes, NomenclatureAttrs]     # номенклатура → #Ном (для «Ручник»)
    warehouse_names: dict[bytes, str]             # склад-отправитель → наименование (для Биром)
    analytic_group_names: dict[bytes, str] = field(default_factory=dict)  # для отчёта
    plan_vidplana_names: dict[bytes, str] = field(default_factory=dict)   # план → имя ВидПлана
    cw_names: dict[bytes, str] = field(default_factory=dict)              # КС1 → наименование (отчёт)

    def flags(self, node: bytes | None) -> ChannelFlags:
        if node is None:
            return ChannelFlags()
        return self.channel_flags.get(bytes(node), ChannelFlags())


def load_context(conn: pyodbc.Connection, rows: list[TabRow]) -> TransformContext:
    cw_refs = {r.cw_channel_ref for r in rows if r.cw_channel_ref} | {r.cw_field3_ref for r in rows if r.cw_field3_ref}
    nom_refs = {r.nomenclature_ref for r in rows if r.nomenclature_ref}
    sender_refs = {r.warehouse_sender_ref for r in rows if r.warehouse_sender_ref}
    ag_refs = {r.analytic_group_ref for r in rows if r.analytic_group_ref}
    plan_refs = {r.plan_ref for r in rows if r.plan_ref}

    ks_attr = extract_contractor_warehouse_attrs(conn, cw_refs)
    channel_flags = build_channel_flags(extract_contractor_channel_membership(conn))
    shish = extract_shish(conn, channel_flags)
    nom_attrs = extract_nomenclature_attrs(conn, nom_refs)
    warehouse_names = _names(conn, "Справочники.Склады", sender_refs)
    analytic_group_names = _names(conn, "Справочники.АналитическиеГруппы", ag_refs)

    # ВидПлана-наименование по плану: план → ВидПлана → наименование
    plan_vidplana_names: dict[bytes, str] = {}
    clean_plans = [r for r in plan_refs if r]
    for i in range(0, len(clean_plans), _BATCH):
        chunk = clean_plans[i : i + _BATCH]
        ph = ", ".join("?" for _ in chunk)
        q = (
            "SELECT pl.Ссылка AS ref, vp.Наименование AS name "
            "FROM bigsoft5_bi_storage.dbo.[Документы.План] pl "
            "LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.КлассификаторВидовПланов] vp ON vp.Ссылка = pl.ВидПлана "
            f"WHERE pl.Ссылка IN ({ph})"
        )
        for row in fetch_all(conn, q, tuple(chunk)):
            if row.name is not None:
                plan_vidplana_names[bytes(row.ref)] = row.name

    # Имена КС1 для отчёта (склад ИЛИ контрагент)
    cw_names = {ref: a.name for ref, a in ks_attr.items() if a.name}

    logger.info(
        "Контекст: КС=%d, флагов=%d, ШиШ=%d, ном=%d, складов=%d, аналгрупп=%d, планов=%d",
        len(ks_attr), len(channel_flags), len(shish), len(nom_attrs),
        len(warehouse_names), len(analytic_group_names), len(plan_vidplana_names),
    )
    return TransformContext(
        ks_attr=ks_attr, channel_flags=channel_flags, shish=shish, nom_attrs=nom_attrs,
        warehouse_names=warehouse_names, analytic_group_names=analytic_group_names,
        plan_vidplana_names=plan_vidplana_names, cw_names=cw_names,
    )
