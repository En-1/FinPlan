"""B6 Остатки заявок — строки #таб (ВыборкаЭталон.sel, стр. 599-732).

Нетто (Поле1) на грануляции Заявка+Номенклатура+КлючиАналитики:
  Поле1 = Заказ − Корректировка − Собрано − Отправлено − резерв.КоличествоШтОстаток
          − (Σразмещение.КоличествоШт − Σразмещение.КоличествоШтСобрано)
В BI виртуальные `.Остатки` → `.Итоги@3999`; базовый `РазмещениеВПланы` → `.Обороты`. Ключ джойнов —
Заявка+Номенклатура+КлючиАналитики (в BI все .Итоги/.Обороты несут КлючиАналитики; ИДХарактеристики/
ПартияГарнитурНомер из `.sel` — производные того же ключа). Резерв: СерияНоменклатуры=@СерияНом, >0.

СрМ = ЕСЛИ Σ(Заявка.Товары.КоличествоШт)>0 ТО Σ(Количество)/Σ(КоличествоШт) ИНАЧЕ Номенклатура.СредняяМасса.
WHERE Поле1>0 И (ДатаАктуальности > ТД+7дн ИЛИ КС.Наим ПОДОБНО %передел%/%упак%).
Тип строки: ОстаткиНепр если НеПроизводится/¬Освоено/ВДоработке, иначе Остатки.

Все .Итоги/.Обороты/.Товары — `AdmDeleted IS NULL`.

ИЗВЕСТНЫЙ ОСТАТОК (research §10): нетто по BI-`.Итоги` завышен ~2× vs golden (ОстаткиНепр 1268 vs 557).
Причина — семантика BI-регистра `ОстаткиЗаявок.Итоги`: его ресурсы (Заказ/Собрано/…), похоже,
кумулятивны, тогда как 1С-виртуальная `.Остатки` даёт текущий остаток. Как B9a/Монт — data-source
ограничение BI, не бага кода; сверка (US3) показывает дельту явно. Требует уточнения семантики .Итоги
у владельца BI перед финальной приёмкой B6.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import cast

import pyodbc

from src.config.resolved_params import (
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

_SQL = """
WITH kamap AS (
    -- КлючиАналитики -> (ИДХарактеристики, ПартияГарнитурНомер): ОстаткиЗаявок.Итоги несёт только
    -- КлючиАналитики, а резерв-.Итоги джойнится по ИДХ+ПГН (как .sel). Резолв из Заявка.Товары.
    SELECT КлючиАналитики AS ka, MIN(ИДХарактеристики) AS idh, MIN(ПартияГарнитурНомер) AS pgn
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары]
    WHERE AdmDeleted IS NULL
    GROUP BY КлючиАналитики
),
rez AS (
    SELECT Заявка AS req, Номенклатура AS nom, ИДХарактеристики AS idh, ПартияГарнитурНомер AS pgn,
           SUM(КоличествоШт) AS kolost
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада.Итоги]
    WHERE Период = ? AND СерияНоменклатуры = ? AND КоличествоШт > 0 AND AdmDeleted IS NULL
    GROUP BY Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер
),
rzm AS (
    SELECT ob.Заявка AS req, ob.Номенклатура AS nom, km.idh AS idh, km.pgn AS pgn,
           SUM(ob.КоличествоШт) AS kol, SUM(ob.КоличествоШтСобрано) AS sob
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты] ob
    JOIN kamap km ON km.ka = ob.КлючиАналитики
    WHERE ob.AdmDeleted IS NULL
    GROUP BY ob.Заявка, ob.Номенклатура, km.idh, km.pgn
),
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
    LEFT JOIN rzm ON rzm.req = o.Заявка AND rzm.nom = o.Номенклатура AND rzm.idh = km.idh AND rzm.pgn = km.pgn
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
    params = (
        _SENTINEL, _EMPTY_SERIES,          # rez CTE
        STATUS_APPROVED, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY,  # netto joins
        _SENTINEL,                         # netto o.Период
        period.today,                      # ДатаАктуальности > ТД+7
    )
    rows = fetch_all(conn, _SQL, params)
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
    logger.info("B6 Остатки: строк #таб=%d", len(result))
    return result
