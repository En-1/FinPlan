"""B6 Остатки заявок — строки #таб (ВыборкаЭталон.sel, стр. 599-732).

Нетто (Поле1) на грануляции Заявка+Номенклатура+КлючиАналитики:
  Поле1 = Заказ − Корректировка − Собрано − Отправлено − резерв − (размещение − собрано_размещения)

Размещение (Размещение.КоличествоШт) — по флагу `PLAN_BALANCES_FROM_DOCS`:
  - True (по умолчанию): из ПЛАН-ДОКУМЕНТОВ `Документы.План.Товары` (Проведён, Дата > @ДОО1,
    СостояниеПлана <> «Закрыт»), `КоличествоШт − КоличествоШтБрак`. Причина — производный регистр
    `РазмещениеВПланы.Обороты` в BI ОТСТАЁТ (свежий план не доезжает); план-документы актуальны
    (сверка: заявка 0178820630 → 238 = 1С, регистр давал 223).
  - False: из `РазмещениеВПланы.Обороты.КоличествоШт` (прежнее поведение).
  «Собрано» размещения в обоих случаях — из `РазмещениеВПланы.Обороты.КоличествоШтСобрано`
  (у свежего плана оно 0, поэтому лаг регистра здесь не мешает). Джойн размещения с остатками —
  по Заявка+Номенклатура+КлючиАналитики.

Резерв: `РезервированиеТоваровСоСклада.Итоги` (СерияНоменклатуры=@СерияНом, >0). В BI регистры резерва
и остатков заявок не пересекаются по заявкам → вычет резерва фактически 0 (ограничение источника, не баг).

СрМ = ЕСЛИ Σ(Заявка.Товары.КоличествоШт)>0 ТО Σ(Количество)/Σ(КоличествоШт) ИНАЧЕ Номенклатура.СредняяМасса.
WHERE Поле1>0 И (ДатаАктуальности > ТД+7дн ИЛИ КС.Наим ПОДОБНО %передел%/%упак%).
Тип строки: ОстаткиНепр если НеПроизводится/¬Освоено/ВДоработке, иначе Остатки.

Все .Итоги/.Обороты/.Товары — `AdmDeleted IS NULL`.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import cast

import pyodbc

from src.config.resolved_params import (
    PLAN_BALANCES_FROM_DOCS,
    PLAN_STATE_CLOSED,
    STATUS_APPROVED,
    SUPPLIER_KOSTROMA_CHAIN_FACTORY,
    SUPPLIER_TOPAZ_KOYUZ,
)
from src.db.connection import fetch_all
from src.models.run_metadata import PeriodParams
from src.models.tab_row import SourceKind, TabRow

logger = logging.getLogger("finplan")

_SENTINEL = "3999-11-01"
_EMPTY_SERIES = b"\x00" * 16

# размещение.КоличествоШт из ПЛАН-ДОКУМЕНТОВ (актуально) + «собрано» из регистра. Ключ — Заявка+Ном+КА.
_RZM_DOCS = """rzm AS (
    SELECT p.req AS req, p.nom AS nom, p.ka AS ka, p.kol AS kol, COALESCE(s.sob, 0) AS sob
    FROM (
        SELECT pt.Заявка AS req, pt.Номенклатура AS nom, pt.КлючиАналитики AS ka,
               SUM(pt.КоличествоШт - pt.КоличествоШтБрак) AS kol
        FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt
        JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = pt.Ссылка
             AND pl.Проведен = 0x01 AND pl.Дата > ? AND pl.СостояниеПлана <> ?
        WHERE pt.AdmDeleted IS NULL
        GROUP BY pt.Заявка, pt.Номенклатура, pt.КлючиАналитики
    ) p
    LEFT JOIN (
        SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka, SUM(КоличествоШтСобрано) AS sob
        FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
        WHERE AdmDeleted IS NULL
        GROUP BY Заявка, Номенклатура, КлючиАналитики
    ) s ON s.req = p.req AND s.nom = p.nom AND s.ka = p.ka
)"""

# размещение из регистра РазмещениеВПланы.Обороты (прежнее поведение). Ключ — Заявка+Ном+КА.
_RZM_REG = """rzm AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШт) AS kol, SUM(КоличествоШтСобрано) AS sob
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
    WHERE AdmDeleted IS NULL
    GROUP BY Заявка, Номенклатура, КлючиАналитики
)"""

_SQL_TEMPLATE = """
WITH rez AS (
    SELECT Заявка AS req, Номенклатура AS nom, ИДХарактеристики AS idh, ПартияГарнитурНомер AS pgn,
           SUM(КоличествоШт) AS kolost
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада.Итоги]
    WHERE Период = ? AND СерияНоменклатуры = ? AND КоличествоШт > 0 AND AdmDeleted IS NULL
    GROUP BY Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер
),
kamap AS (
    SELECT КлючиАналитики AS ka, MIN(ИДХарактеристики) AS idh, MIN(ПартияГарнитурНомер) AS pgn
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] WHERE AdmDeleted IS NULL GROUP BY КлючиАналитики
),
{rzm_cte},
zt AS (
    SELECT Ссылка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШт) AS zqty, SUM(Количество) AS zmass
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары]
    WHERE AdmDeleted IS NULL
    GROUP BY Ссылка, Номенклатура, КлючиАналитики
),
netto AS (
    SELECT
        o.Заявка AS req, o.Номенклатура AS nom, o.КлючиАналитики AS ka,
        o.КоличествоШтЗаказ - o.КоличествоШтКорректировка - o.КоличествоШтСобрано - o.КоличествоШтОтправлено
          - COALESCE(rez.kolost, 0) - (COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0)) AS pole1,
        CASE WHEN COALESCE(zt.zqty, 0) > 0
             THEN CAST(zt.zmass / zt.zqty AS numeric(10,3))
             ELSE n.СредняяМасса END AS srm,
        n.НеПроизводится AS not_produced, n.Освоено AS mastered, n.ВДоработке AS in_refine,
        n.НоменклатурнаяГруппа AS nom_group
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок.Итоги] o
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z0 ON z0.Ссылка = o.Заявка AND z0.Статус = ?
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n ON n.Ссылка = o.Номенклатура
         AND n.ОсновнойПоставщик IN (?, ?)
    LEFT JOIN kamap km ON km.ka = o.КлючиАналитики
    LEFT JOIN rez ON rez.req = o.Заявка AND rez.nom = o.Номенклатура AND rez.idh = km.idh AND rez.pgn = km.pgn
    LEFT JOIN rzm ON rzm.req = o.Заявка AND rzm.nom = o.Номенклатура AND rzm.ka = o.КлючиАналитики
    LEFT JOIN zt ON zt.req = o.Заявка AND zt.nom = o.Номенклатура AND zt.ka = o.КлючиАналитики
    WHERE o.Период = ? AND o.AdmDeleted IS NULL
)
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(netto.pole1 AS numeric(38,3)) AS qty_pcs,
    CAST(netto.pole1 * netto.srm AS numeric(38,3)) AS qty_mass,
    CASE WHEN netto.not_produced = 0x01 OR netto.mastered = 0x00 OR netto.in_refine = 0x01
         THEN N'ОстаткиНепр' ELSE N'Остатки' END AS source,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    netto.req AS request_ref,
    z.СкладОтправитель AS warehouse_sender_ref,
    netto.nom AS nomenclature_ref,
    z.КонтрагентСклад AS cw_ref,
    z.ДатаАктуальности AS actuality_date
FROM netto
JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = netto.req
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = netto.nom_group
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Склады] ws ON ws.Ссылка = z.КонтрагентСклад
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] kc ON kc.Ссылка = z.КонтрагентСклад
WHERE netto.pole1 > 0
  AND ( z.ДатаАктуальности > DATEADD(day, 7, ?)
        OR COALESCE(ws.Наименование, kc.Наименование) LIKE N'%передел%'
        OR COALESCE(ws.Наименование, kc.Наименование) LIKE N'%упак%' )
"""


def fetch_balances(conn: pyodbc.Connection, period: PeriodParams) -> list[TabRow]:
    sql = _SQL_TEMPLATE.format(rzm_cte=_RZM_DOCS if PLAN_BALANCES_FROM_DOCS else _RZM_REG)
    params: tuple[object, ...]
    if PLAN_BALANCES_FROM_DOCS:
        params = (
            _SENTINEL, _EMPTY_SERIES,                       # rez CTE (Период, СерияНоменклатуры)
            period.shipping_end1, PLAN_STATE_CLOSED,        # rzm-docs (Дата > @ДОО1, СостояниеПлана <> Закрыт)
            STATUS_APPROVED, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY,  # netto joins
            _SENTINEL,                                      # netto o.Период
            period.today,                                   # ДатаАктуальности > ТД+7
        )
    else:
        params = (
            _SENTINEL, _EMPTY_SERIES,                       # rez CTE
            STATUS_APPROVED, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY,  # netto joins
            _SENTINEL,                                      # netto o.Период
            period.today,                                   # ДатаАктуальности > ТД+7
        )
    rows = fetch_all(conn, sql, params)
    result = [
        TabRow(
            source=cast(SourceKind, r.source),
            qty_pcs=Decimal(r.qty_pcs), qty=Decimal(r.qty_mass) if r.qty_mass is not None else Decimal(0),
            reserve=None, contract_type_ref=r.contract_type_ref, analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref, period=None, request_ref=r.request_ref, plan_ref=None,
            warehouse_sender_ref=r.warehouse_sender_ref, auto_placement=r.auto_placement,
            auto_reservation=r.auto_reservation, cw_channel_ref=r.cw_ref, cw_field3_ref=r.cw_ref,
            actuality_date=r.actuality_date,
        )
        for r in rows
    ]
    logger.info("B6 Остатки: строк #таб=%d (размещение из %s)",
                len(result), "план-документов" if PLAN_BALANCES_FROM_DOCS else "регистра")
    return result
