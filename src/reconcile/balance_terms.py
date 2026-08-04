"""Независимый расчёт членов тождества баланса для инвариантов (FR-023, FR-024a).

Каждый член считается **отдельным** запросом: остатки — из источника остатков заявок, резерв — из
движений регистра резерва, размещение — из регистра размещений, нетто — из полной формулы блока B6.
Именно независимость запросов делает тождество способным упасть: если хотя бы один член снят на другом
`as_of`, суммы разойдутся (см. `src/reconcile/invariants.py`).

Параметр `as_of_override` существует ровно для проверки FR-024: подать одному члену другой момент —
инвариант обязан упасть. В прогоне все члены получают один и тот же `as_of`.
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal

import pyodbc

from src.config.resolved_params import (
    STATUS_APPROVED,
    SUPPLIER_KOSTROMA_CHAIN_FACTORY,
    SUPPLIER_TOPAZ_KOYUZ,
)
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause
from src.reconcile.invariants import BalanceTerms

logger = logging.getLogger("finplan")

_SENTINEL = "3999-11-01"
_EMPTY_SERIES = b"\x00" * 16

# Население блока B6: ключи снимка остатков, прошедшие фильтры заявки и номенклатуры.
_POP = """pop AS (
    SELECT o.Заявка AS req, o.Номенклатура AS nom, o.КлючиАналитики AS ka,
           o.КоличествоШтЗаказ AS zakaz, o.КоличествоШтКорректировка AS korr,
           o.КоличествоШтСобрано AS sobr, o.КоличествоШтОтправлено AS otpr
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок.Итоги] o
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z0 ON z0.Ссылка = o.Заявка AND z0.Статус = ?{cut_z0}
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n ON n.Ссылка = o.Номенклатура
         AND n.ОсновнойПоставщик IN (?, ?)
    WHERE o.Период = ? AND o.AdmDeleted IS NULL
)"""

_OST_SUM = """
WITH {pop}
SELECT CAST(SUM(zakaz) AS numeric(38,3)) AS zakaz, CAST(SUM(korr) AS numeric(38,3)) AS korr,
       CAST(SUM(sobr) AS numeric(38,3)) AS sobr, CAST(SUM(otpr) AS numeric(38,3)) AS otpr
FROM pop
"""

_REZ_SUM = """
WITH {pop},
kamap AS (
    SELECT КлючиАналитики AS ka, MIN(ИДХарактеристики) AS idh, MIN(ПартияГарнитурНомер) AS pgn
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары]
    WHERE AdmDeleted IS NULL{cut_kamap}
    GROUP BY КлючиАналитики
),
rez AS (
    SELECT Заявка AS req, Номенклатура AS nom, ИДХарактеристики AS idh, ПартияГарнитурНомер AS pgn,
           SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) AS kolost
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада]
    WHERE Активность = 0x01 AND СерияНоменклатуры = ? AND AdmDeleted IS NULL{cut_rez}
    GROUP BY Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер
    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0
)
SELECT CAST(COALESCE(SUM(rez.kolost), 0) AS numeric(38,3)) AS reserve
FROM pop
LEFT JOIN kamap km ON km.ka = pop.ka
JOIN rez ON rez.req = pop.req AND rez.nom = pop.nom AND rez.idh = km.idh AND rez.pgn = km.pgn
"""

_RZM_SUM = """
WITH {pop},
rzm AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШт) AS kol, SUM(КоличествоШтСобрано) AS sob
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
    WHERE AdmDeleted IS NULL{cut_rzm}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
)
SELECT CAST(COALESCE(SUM(rzm.kol - rzm.sob), 0) AS numeric(38,3)) AS placement
FROM pop
JOIN rzm ON rzm.req = pop.req AND rzm.nom = pop.nom AND rzm.ka = pop.ka
"""


# Нетто — НЕЗАВИСИМЫЙ запрос по полной формуле блока B6 (не арифметика над членами выше):
# иначе тождество выполнялось бы алгебраически всегда и не поймало бы смешанный срез.
_NETTO_SUM = """
WITH {pop},
kamap AS (
    SELECT КлючиАналитики AS ka, MIN(ИДХарактеристики) AS idh, MIN(ПартияГарнитурНомер) AS pgn
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары]
    WHERE AdmDeleted IS NULL{cut_kamap}
    GROUP BY КлючиАналитики
),
rez AS (
    SELECT Заявка AS req, Номенклатура AS nom, ИДХарактеристики AS idh, ПартияГарнитурНомер AS pgn,
           SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) AS kolost
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада]
    WHERE Активность = 0x01 AND СерияНоменклатуры = ? AND AdmDeleted IS NULL{cut_rez}
    GROUP BY Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер
    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0
),
rzm AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШт) AS kol, SUM(КоличествоШтСобрано) AS sob
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
    WHERE AdmDeleted IS NULL{cut_rzm}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
)
SELECT CAST(SUM(pop.zakaz - pop.korr - pop.sobr - pop.otpr
                - COALESCE(rez.kolost, 0)
                - (COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0))) AS numeric(38,3)) AS netto
FROM pop
LEFT JOIN kamap km ON km.ka = pop.ka
LEFT JOIN rez ON rez.req = pop.req AND rez.nom = pop.nom AND rez.idh = km.idh AND rez.pgn = km.pgn
LEFT JOIN rzm ON rzm.req = pop.req AND rzm.nom = pop.nom AND rzm.ka = pop.ka
"""


# Построчные члены тождества на ключе Заявка × Номенклатура × КлючиАналитики (FR-024a).
# Нужны потому, что блокирующий assert работает на агрегате: взаимно компенсирующиеся построчные
# ошибки на нём не видны, а молча терять эту информацию нельзя (принцип V).
_ROW_TERMS = """
WITH {pop},
kamap AS (
    SELECT КлючиАналитики AS ka, MIN(ИДХарактеристики) AS idh, MIN(ПартияГарнитурНомер) AS pgn
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары]
    WHERE AdmDeleted IS NULL{cut_kamap}
    GROUP BY КлючиАналитики
),
rez AS (
    SELECT Заявка AS req, Номенклатура AS nom, ИДХарактеристики AS idh, ПартияГарнитурНомер AS pgn,
           SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) AS kolost
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада]
    WHERE Активность = 0x01 AND СерияНоменклатуры = ? AND AdmDeleted IS NULL{cut_rez}
    GROUP BY Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер
    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0
),
rzm AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШт) AS kol, SUM(КоличествоШтСобрано) AS sob
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
    WHERE AdmDeleted IS NULL{cut_rzm}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
)
SELECT
    CONVERT(varchar(34), pop.req, 1) + '/' + CONVERT(varchar(34), pop.nom, 1) AS rowkey,
    CAST(pop.zakaz AS numeric(38,3)) AS zakaz, CAST(pop.korr AS numeric(38,3)) AS korr,
    CAST(pop.sobr AS numeric(38,3)) AS sobr, CAST(pop.otpr AS numeric(38,3)) AS otpr,
    CAST(COALESCE(rez.kolost, 0) AS numeric(38,3)) AS reserve,
    CAST(COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0) AS numeric(38,3)) AS placement,
    CAST(pop.zakaz - pop.korr - pop.sobr - pop.otpr
         - COALESCE(rez.kolost, 0)
         - (COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0)) AS numeric(38,3)) AS netto
FROM pop
LEFT JOIN kamap km ON km.ka = pop.ka
LEFT JOIN rez ON rez.req = pop.req AND rez.nom = pop.nom AND rez.idh = km.idh AND rez.pgn = km.pgn
LEFT JOIN rzm ON rzm.req = pop.req AND rzm.nom = pop.nom AND rzm.ka = pop.ka
"""


def fetch_row_terms(
    conn: pyodbc.Connection, as_of: datetime | None
) -> list[BalanceTerms]:
    """Построчные члены тождества для диагностики (FR-024a). Прогон не роняют."""
    rows = fetch_all(
        conn,
        _ROW_TERMS.format(
            pop=_POP.format(cut_z0=as_of_clause(as_of, "z0")),
            cut_kamap=as_of_clause(as_of, ""),
            cut_rez=as_of_clause(as_of, ""),
            cut_rzm=as_of_clause(as_of, ""),
        ),
        (*_pop_params(), _EMPTY_SERIES),
    )
    return [
        BalanceTerms(
            block="B6",
            ordered=Decimal(r.zakaz or 0), corrected=Decimal(r.korr or 0),
            assembled=Decimal(r.sobr or 0), shipped=Decimal(r.otpr or 0),
            reserve=Decimal(r.reserve or 0), placement=Decimal(r.placement or 0),
            netto=Decimal(r.netto or 0), key=r.rowkey,
        )
        for r in rows
    ]


def _pop_params(period_today_unused: None = None) -> tuple[object, ...]:
    return (STATUS_APPROVED, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY, _SENTINEL)


def fetch_balance_terms(
    conn: pyodbc.Connection,
    as_of: datetime | None,
    *,
    as_of_override: dict[str, datetime | None] | None = None,
) -> BalanceTerms:
    """Снять члены тождества баланса блока B6 независимыми запросами на один `as_of`."""
    over = as_of_override or {}
    as_of_ost = over.get("ost", as_of)
    as_of_rez = over.get("reserve", as_of)
    as_of_rzm = over.get("placement", as_of)
    as_of_netto = over.get("netto", as_of)

    ost = fetch_all(
        conn,
        _OST_SUM.format(pop=_POP.format(cut_z0=as_of_clause(as_of_ost, "z0"))),
        _pop_params(),
    )[0]
    rez = fetch_all(
        conn,
        _REZ_SUM.format(
            pop=_POP.format(cut_z0=as_of_clause(as_of_ost, "z0")),
            cut_kamap=as_of_clause(as_of_ost, ""),
            cut_rez=as_of_clause(as_of_rez, ""),
        ),
        (*_pop_params(), _EMPTY_SERIES),
    )[0]
    rzm = fetch_all(
        conn,
        _RZM_SUM.format(
            pop=_POP.format(cut_z0=as_of_clause(as_of_ost, "z0")),
            cut_rzm=as_of_clause(as_of_rzm, ""),
        ),
        _pop_params(),
    )[0]

    netto_row = fetch_all(
        conn,
        _NETTO_SUM.format(
            pop=_POP.format(cut_z0=as_of_clause(as_of_netto, "z0")),
            cut_kamap=as_of_clause(as_of_netto, ""),
            cut_rez=as_of_clause(as_of_netto, ""),
            cut_rzm=as_of_clause(as_of_netto, ""),
        ),
        (*_pop_params(), _EMPTY_SERIES),
    )[0]

    ordered = Decimal(ost.zakaz or 0)
    corrected = Decimal(ost.korr or 0)
    assembled = Decimal(ost.sobr or 0)
    shipped = Decimal(ost.otpr or 0)
    reserve = Decimal(rez.reserve or 0)
    placement = Decimal(rzm.placement or 0)
    netto = Decimal(netto_row.netto or 0)

    terms = BalanceTerms(
        block="B6",
        ordered=ordered, corrected=corrected, assembled=assembled, shipped=shipped,
        netto=netto, reserve=reserve, placement=placement,
    )
    logger.info(
        "Члены тождества B6: заказ=%s корр=%s собрано=%s отправлено=%s резерв=%s размещение=%s нетто=%s",
        ordered, corrected, assembled, shipped, reserve, placement, netto,
    )
    return terms
