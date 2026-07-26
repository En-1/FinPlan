"""B9a/B9b ОстатокПланов (ВыборкаЭталон.sel, стр. 793-872).

B9a: по обороту размещений `РазмещениеВПланы.Обороты` — qty = Σ(КоличествоШт − КоличествоШтСобрано),
     масса = qty × Номенклатура.СредняяМасса. Период = #ФаактДатаПлан.Поле1 (LEFT JOIN, без COALESCE).
B9b (переделка): по `ОстаткиПланов.Итоги@3999` — qty = КоличествоШтКПоступлению, масса × СредняяМасса.
     Только план ВидПлана14, АналГр=Цепи; орг2 ограничен АналГр=Серебро цепи (взаимоисключение с Цепи).

Line-level (агрегация — #таб3). Все таблицы регистров/итогов — `AdmDeleted IS NULL`.
Источник 'ОстатокПланов' → Биром=1 всегда → сверяется напрямую.
"""

from __future__ import annotations

import logging
from decimal import Decimal

import pyodbc

from src.config.resolved_params import (
    ANALYTIC_GROUP_CHAINS,
    ANALYTIC_GROUP_SILVER_CHAINS,
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_TYPE_WAREHOUSE_14,
    PROP_PLAN_DATE_MARK,
)
from src.db.connection import fetch_all
from src.models.run_metadata import PeriodParams
from src.models.tab_row import TabRow

logger = logging.getLogger("finplan")

_SENTINEL = "3999-11-01"

_B9A = """
WITH fdp AS (
    SELECT dr.ДокументОснование AS plan_ref,
           CAST(DATEADD(month, DATEDIFF(month, 0, tp.ЗначениеОснования_T), 0) AS date) AS period_field
    FROM bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов_ДополнительныеРеквизиты] tp
    JOIN bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов] dr ON dr.Ссылка = tp.Ссылка
    JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl0 ON pl0.Ссылка = dr.ДокументОснование
         AND pl0.Дата > DATEADD(month, -2, ?) AND pl0.Проведен = 0x01
    WHERE tp.СвойствоОснования = ? AND tp.AdmDeleted IS NULL
)
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(ob.КоличествоШт - ob.КоличествоШтСобрано AS numeric(38,3)) AS qty_pcs,
    CAST((ob.КоличествоШт - ob.КоличествоШтСобрано) * nom.СредняяМасса AS numeric(38,3)) AS qty_mass,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    ob.Заявка AS request_ref,
    ob.План AS plan_ref,
    z.КонтрагентСклад AS cw_ref,
    z.ДатаАктуальности AS actuality_date,
    ob.Номенклатура AS nomenclature_ref,
    fdp.period_field AS period
FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты] ob
JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = ob.План
JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = ob.Номенклатура
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = ob.Заявка
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
LEFT JOIN fdp ON fdp.plan_ref = ob.План
-- BI-РЕКОНСТРУКЦИЯ (research §10): .sel бьёт по базовому регистру РазмещениеВПланы (баланс со списанием
-- размещений закрытых планов); в BI есть только .Обороты (валовой приход без расхода). Ограничиваем
-- размещение план+номенклатурой, у которой ещё есть непогашенный остаток в ОстаткиПланов.Итоги —
-- это ближайшая корректная трансляция (сводит к 131 810 vs golden 130 578, зазор ~0.9% — BI-ограничение).
JOIN (
    SELECT DISTINCT План, Номенклатура
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиПланов.Итоги]
    WHERE Период = '3999-11-01' AND AdmDeleted IS NULL
) opn ON opn.План = ob.План AND opn.Номенклатура = ob.Номенклатура
WHERE pl.ДатаОкончанияОтгрузки >= DATEADD(day, -1, ?)
  AND pl.Номер > 10000 AND pl.Организация IN (?, ?) AND pl.ВидПлана <> ?
  AND ob.AdmDeleted IS NULL
"""

_B9B = """
SELECT
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(op.КоличествоШтКПоступлению AS numeric(38,3)) AS qty_pcs,
    CAST(op.КоличествоШтКПоступлению * nom.СредняяМасса AS numeric(38,3)) AS qty_mass,
    op.Номенклатура AS nomenclature_ref,
    CAST(DATEADD(month, DATEDIFF(month, 0, pl.ДатаОкончанияОтгрузки), 0) AS date) AS period
FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиПланов.Итоги] op
JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = op.План
JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = op.Номенклатура
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
WHERE op.Период = ? AND pl.ДатаОкончанияОтгрузки >= ? AND pl.Номер > 10000
  AND pl.ВидПлана = ? AND ng.АналитическаяГруппа = ?
  AND ( pl.Организация = ? OR (pl.Организация = ? AND ng.АналитическаяГруппа = ?) )
  AND op.AdmDeleted IS NULL
"""


def fetch_plan_balances(conn: pyodbc.Connection, period: PeriodParams) -> list[TabRow]:
    result: list[TabRow] = []

    b9a = fetch_all(conn, _B9A, (
        period.date1, PROP_PLAN_DATE_MARK,
        period.today, ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT, PLAN_TYPE_WAREHOUSE_14,
    ))
    for r in b9a:
        result.append(TabRow(
            source="ОстатокПланов",
            qty_pcs=Decimal(r.qty_pcs), qty=Decimal(r.qty_mass) if r.qty_mass is not None else Decimal(0),
            reserve=None, contract_type_ref=r.contract_type_ref, analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref, period=r.period, request_ref=r.request_ref, plan_ref=r.plan_ref,
            warehouse_sender_ref=None, auto_placement=r.auto_placement, auto_reservation=r.auto_reservation,
            cw_channel_ref=r.cw_ref, cw_field3_ref=r.cw_ref, actuality_date=r.actuality_date,
        ))

    b9b = fetch_all(conn, _B9B, (
        _SENTINEL, period.today, PLAN_TYPE_WAREHOUSE_14, ANALYTIC_GROUP_CHAINS,
        ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT, ANALYTIC_GROUP_SILVER_CHAINS,
    ))
    for r in b9b:
        result.append(TabRow(
            source="ОстатокПланов",
            qty_pcs=Decimal(r.qty_pcs), qty=Decimal(r.qty_mass) if r.qty_mass is not None else Decimal(0),
            reserve=None, contract_type_ref=None, analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref, period=r.period, request_ref=None, plan_ref=None,
            warehouse_sender_ref=None, auto_placement=None, auto_reservation=None,
            cw_channel_ref=None, cw_field3_ref=None, actuality_date=None,
        ))

    logger.info("B9a/B9b ОстатокПланов: строк #таб=%d (B9a=%d, B9b=%d)", len(result), len(b9a), len(b9b))
    return result
