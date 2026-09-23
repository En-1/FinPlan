"""Контекст трансформации — лукапы для канала/Биром/агрегации/отчёта (US2/US4).

Собирает ссылки из строк `#таб` и батч-выгружает атрибуты (переиспользуя Foundational-модули):
`#КСAttr`, `#ИерФлаг`, `#ШиШ`, `#Ном` (для «Ручник»), имена складов-отправителей, а также имена
для итогового отчёта (аналитические группы, виды планов, наименования КС).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import pyodbc

from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause
from src.extract.contractor_warehouse_attrs import KsAttr, extract_contractor_warehouse_attrs
from src.extract.hierarchies import extract_contractor_channel_membership
from src.extract.nomenclature import (
    NomenclatureAttrs,
    NomenclatureFineness,
    extract_nomenclature_attrs,
    extract_nomenclature_fineness,
)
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


def _fmt_date(d: datetime) -> str:
    """1С-представление даты: дд.ММ.гггг Ч:мм:сс (час без ведущего нуля)."""
    return f"{d.day:02d}.{d.month:02d}.{d.year} {d.hour}:{d.minute:02d}:{d.second:02d}"


def _group_num(n: Any) -> str:
    """Номер плана с разрядкой пробелами (как в 1С): 4215251 → «4 215 251»."""
    return f"{int(n):,}".replace(",", " ")


def _doc_reprs(
    conn: pyodbc.Connection, table: str, refs: set[bytes], builder: Callable[[Any, datetime], str]
) -> dict[bytes, str]:
    """Ref → 1С-представление документа («Тип Номер от Дата») для набора ссылок (батчами)."""
    clean = [r for r in refs if r]
    result: dict[bytes, str] = {}
    for i in range(0, len(clean), _BATCH):
        chunk = clean[i : i + _BATCH]
        ph = ", ".join("?" for _ in chunk)
        q = (
            "SELECT Ссылка AS ref, Номер AS num, Дата AS dt "
            f"FROM bigsoft5_bi_storage.dbo.[{table}] WHERE Ссылка IN ({ph})"
        )
        for row in fetch_all(conn, q, tuple(chunk)):
            if row.dt is not None:
                result[bytes(row.ref)] = builder(row.num, row.dt)
    return result


@dataclass(frozen=True)
class TransformContext:
    ks_attr: dict[bytes, KsAttr]                 # КС (канал/КС1) → атрибуты #КСAttr
    channel_flags: dict[bytes, ChannelFlags]     # узел-контрагент → флаги #ИерФлаг
    shish: dict[bytes, bytes]                     # склад → головной контрагент ШиШ
    nom_attrs: dict[bytes, NomenclatureAttrs]     # номенклатура → #Ном (для «Ручник»)
    warehouse_names: dict[bytes, str]             # склад-отправитель → наименование (для Биром)
    #: Окно 110 (Э1-Б): проба номенклатуры (`Содержание`) — вход формулы `mass_fine_g`.
    nom_fineness: dict[bytes, NomenclatureFineness] = field(default_factory=dict)
    analytic_group_names: dict[bytes, str] = field(default_factory=dict)  # для отчёта
    plan_vidplana_names: dict[bytes, str] = field(default_factory=dict)   # план → имя ВидПлана
    cw_names: dict[bytes, str] = field(default_factory=dict)              # КС1 → наименование (отчёт)
    request_names: dict[bytes, str] = field(default_factory=dict)         # заявка/корр.заявки → представление
    plan_names: dict[bytes, str] = field(default_factory=dict)            # план → представление
    #: План → `ДатаОкончанияОтгрузки`. Третий уровень правила `period` (контракт §4.1): нужен строкам
    #: **без заявки вообще** — у `ФактБрак` и у `ОстатокПланов` из `ОстаткиПланов.Итоги`, где заявки нет
    #: по построению. Правило взято из самого эталона: он так считает период в B1/B9b.
    plan_shipping_end: dict[bytes, date] = field(default_factory=dict)

    def flags(self, node: bytes | None) -> ChannelFlags:
        if node is None:
            return ChannelFlags()
        return self.channel_flags.get(bytes(node), ChannelFlags())



def plan_attrs_sql(placeholders: str) -> str:
    """Атрибутивный лукап плана: наименование вида плана. **Без отсечки** (конституция 1.4.0)."""
    return (
        "SELECT pl.Ссылка AS ref, vp.Наименование AS name "
        "FROM bigsoft5_bi_storage.dbo.[Документы.План] pl "
        "LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.КлассификаторВидовПланов] vp "
        "ON vp.Ссылка = pl.ВидПлана "
        f"WHERE pl.Ссылка IN ({placeholders})"
    )


def plan_shipping_end_sql(placeholders: str, as_of: datetime | None) -> str:
    """Дата окончания отгрузки плана — источник `period`, поэтому **с отсечкой** по `as_of`.

    Чистый сборщик, а не строка внутри цикла: различие «отсечён / не отсечён» видно только в тексте SQL,
    и проверять его надо по выходу функции, а не поиском подстроки в исходнике (образец в проекте —
    `extract/sources/plan_balances_src.build_b9a_sql`).
    """
    return (
        "SELECT pl.Ссылка AS ref, pl.ДатаОкончанияОтгрузки AS shipping_end "
        "FROM bigsoft5_bi_storage.dbo.[Документы.План] pl "
        f"WHERE pl.Ссылка IN ({placeholders})" + as_of_clause(as_of, "pl")
    )


def load_context(
    conn: pyodbc.Connection, rows: list[TabRow], as_of: datetime | None = None
) -> TransformContext:
    """Контекст трансформации: атрибутивные лукапы плюс дата окончания отгрузки плана.

    `as_of` применяется **только** к шапке `Документы.План` для `plan_shipping_end`, и это не
    непоследовательность. Остальные лукапы — атрибутивные обращения к справочникам, и они сознательно
    НЕ отсекаются (конституция 1.4.0: «атрибутивные join'ы не отсекаются и выполняются только как
    `LEFT`»): их значения включаются текущими и учитываются в полосе неопределённости.

    `ДатаОкончанияОтгрузки` — другой случай: из неё выводится `period`, то есть **измерение самой строки
    захвата**, а не подпись к ней. Без отсечки правка даты после `as_of` меняла бы `period` уже
    зафиксированной версии, а с ним отпечаток и ключ идемпотентности: повторный захват того же момента
    получил бы `409` навсегда. Ту же шапку отсекает и `extract/sources/fact_plan.py` (найдено на
    code-review).
    """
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
    nom_fineness = extract_nomenclature_fineness(conn, nom_refs)

    # ВидПлана-наименование и дата окончания отгрузки читаются РАЗНЫМИ запросами, хотя обе величины лежат
    # в `Документы.План`. Причина — разное отношение к отсечке, а не небрежность:
    #
    # * `vp.Наименование` — атрибутивный лукап, и он **не отсекается** (конституция 1.4.0: атрибутивные
    #   join'ы выполняются без отсечки и только как `LEFT`; значения включаются текущими и учитываются в
    #   полосе неопределённости);
    # * `ДатаОкончанияОтгрузки` — источник `period`, то есть **измерения строки захвата**, и отсекается,
    #   иначе правка даты после `as_of` меняла бы период уже зафиксированной версии.
    #
    # Одним запросом это не сделать: `WHERE … AND pl.AdmInserted < …` отсекает строку целиком, поэтому у
    # плана, созданного после `as_of`, пропало бы и наименование вида плана — а с ним признак «Ручник» в
    # `detail`. Лишний round-trip дешевле молчаливой потери измерения (найдено на code-review).
    plan_vidplana_names: dict[bytes, str] = {}
    plan_shipping_end: dict[bytes, date] = {}
    clean_plans = [r for r in plan_refs if r]
    for i in range(0, len(clean_plans), _BATCH):
        chunk = clean_plans[i : i + _BATCH]
        ph = ", ".join("?" for _ in chunk)
        for row in fetch_all(conn, plan_attrs_sql(ph), tuple(chunk)):
            if row.name is not None:
                plan_vidplana_names[bytes(row.ref)] = row.name
        for row in fetch_all(conn, plan_shipping_end_sql(ph, as_of), tuple(chunk)):
            shipping_end = row.shipping_end
            if shipping_end is not None:
                # Отдаём как есть, включая «нулевую» дату 1С: отсеивает её правило периода
                # (`grains.real_month_start`), одной проверкой для всех уровней. Фильтровать ещё и здесь
                # значило бы держать одно правило в двух местах.
                plan_shipping_end[bytes(row.ref)] = (
                    shipping_end.date() if isinstance(shipping_end, datetime) else shipping_end
                )

    # Имена КС1 для отчёта (склад ИЛИ контрагент)
    cw_names = {ref: a.name for ref, a in ks_attr.items() if a.name}

    # Представления документов Заявка/План для отчёта (вместо GUID). У источника Коррект колонка
    # «Заявка» содержит ссылку на КорректировкаЗаявки (ВыборкаЭталон.sel B7) — остаток резолвим отдельно.
    request_refs = {r.request_ref for r in rows if r.request_ref}
    request_names = _doc_reprs(
        conn, "Документы.Заявка", request_refs,
        lambda num, dt: f"Заявка {str(num).strip()} от {_fmt_date(dt)}",
    )
    correction_refs = {r for r in request_refs if bytes(r) not in request_names}
    request_names.update(_doc_reprs(
        conn, "Документы.КорректировкаЗаявки", correction_refs,
        lambda num, dt: f"Корректировка заявки {str(num).strip()} от {_fmt_date(dt)}",
    ))
    plan_names = _doc_reprs(
        conn, "Документы.План", plan_refs,
        lambda num, dt: f"План по заявкам {_group_num(num)} от {_fmt_date(dt)}",
    )

    logger.info(
        "Контекст: КС=%d, флагов=%d, ШиШ=%d, ном=%d, складов=%d, аналгрупп=%d, планов=%d, проб=%d",
        len(ks_attr), len(channel_flags), len(shish), len(nom_attrs),
        len(warehouse_names), len(analytic_group_names), len(plan_vidplana_names), len(nom_fineness),
    )
    return TransformContext(
        ks_attr=ks_attr, channel_flags=channel_flags, shish=shish, nom_attrs=nom_attrs,
        warehouse_names=warehouse_names, analytic_group_names=analytic_group_names,
        plan_vidplana_names=plan_vidplana_names, cw_names=cw_names,
        request_names=request_names, plan_names=plan_names,
        plan_shipping_end=plan_shipping_end, nom_fineness=nom_fineness,
    )
