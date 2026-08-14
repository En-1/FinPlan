"""B9a/B9b ОстатокПланов (ВыборкаЭталон.sel, стр. 793-872).

B9a: остаток размещений = размещение − собрано, масса = qty × Номенклатура.СредняяМасса.
     Период = #ФаактДатаПлан.Поле1 (LEFT JOIN, без COALESCE).
B9b: по `ОстаткиПланов.Итоги@3999` — qty = КоличествоШтКПоступлению.

## Что изменила фича 003

1. **Удалён gate `opn`.** До фичи оба варианта B9a содержали
   `JOIN (SELECT DISTINCT План, Номенклатура FROM ОстаткиПланов.Итоги WHERE Период = @3999) opn`.
   Такого соединения **нет ни в одном авторитетном источнике**: в `ВыборкаЭталон.sel` блок B9a
   (стр. 793–838) читает `РегистрНакопления.РазмещениеВПланы` и содержит единственное
   `ЛЕВОЕ СОЕДИНЕНИЕ` — с `#ФаактДатаПлан`; в `Выборка.sql` (стр. 487–505) — то же.
   `ОстаткиПланов` встречается только в B9b. Gate был изобретением реализации этапа 2 и работал как
   механизм «планы, появившиеся после утреннего батча, молча выпадают» → занижение
   (docs/data-freshness.md, «Находка»). Удалён (FR-013, research §5).

2. **Единый срез (FR-012).** В `strict` размещение берётся из **регистра** `РазмещениеВПланы.Обороты`
   — как в эталоне. Вариант «из план-документов» (`PLAN_BALANCES_FROM_DOCS`) смешивал моменты:
   `plc` (документы, «сейчас») − `sob` (регистр, «утро»), и ошибка росла вместе со свежестью `plc`.
   Он остаётся доступным только в политике `latest` (диагностика).

Line-level (агрегация — #таб3). Все таблицы — `AdmDeleted IS NULL`; отсечка `AdmInserted <= as_of`
применяется ко всем инкрементальным фактовым таблицам, но НЕ к снимку `ОстаткиПланов.Итоги`
(обнулила бы его целиком — см. `src/config/source_registry.py::SourceTable.cutoff`).
Источник 'ОстатокПланов' → Биром=1 всегда → сверяется напрямую.
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal

import pyodbc

from src.config.source_registry import TABLE_PLACEMENT_TURNOVERS
from src.config.resolved_params import (
    ANALYTIC_GROUP_CHAINS,
    ANALYTIC_GROUP_SILVER_CHAINS,
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_STATE_CLOSED,
    PLAN_TYPE_WAREHOUSE_14,
    PROP_PLAN_DATE_MARK,
)
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause, cutoff_as_of
from src.models.run_metadata import PeriodParams
from src.models.tab_row import TabRow

logger = logging.getLogger("finplan")

_SENTINEL = "3999-11-01"


# Общая CTE периода (#ФаактДатаПлан) — одинакова для обоих вариантов B9a.
_FDP = """fdp AS (
    SELECT dr.ДокументОснование AS plan_ref,
           CAST(DATEADD(month, DATEDIFF(month, 0, tp.ЗначениеОснования_T), 0) AS date) AS period_field
    FROM bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов_ДополнительныеРеквизиты] tp
    JOIN bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов] dr ON dr.Ссылка = tp.Ссылка
    JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl0 ON pl0.Ссылка = dr.ДокументОснование
         AND pl0.Дата > DATEADD(month, -2, ?) AND pl0.Проведен = 0x01
    WHERE tp.СвойствоОснования = ? AND tp.AdmDeleted IS NULL{cut_fdp}
)"""

# B9a — размещение из ПЛАН-ДОКУМЕНТОВ (КолШт − Брак), собрано из регистра. Только для latest.
_B9A_DOCS = """
WITH """ + _FDP + """,
plc AS (
    SELECT pt.Заявка AS req, pt.Номенклатура AS nom, pt.КлючиАналитики AS ka, pt.Ссылка AS plan_ref,
           SUM(pt.КоличествоШт - pt.КоличествоШтБрак) AS kol
    FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt
    JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = pt.Ссылка
         AND pl.Проведен = 0x01 AND pl.Дата > ? AND pl.СостояниеПлана <> ?
         AND pl.ДатаОкончанияОтгрузки >= DATEADD(day, -1, ?) AND pl.Номер > 10000
         AND pl.Организация IN (?, ?) AND pl.ВидПлана <> ?
    WHERE pt.AdmDeleted IS NULL{cut_plc}
    GROUP BY pt.Заявка, pt.Номенклатура, pt.КлючиАналитики, pt.Ссылка
),
sob AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka, План AS plan_ref,
           SUM(КоличествоШтСобрано) AS sob
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
    WHERE AdmDeleted IS NULL{cut_sob}
    GROUP BY Заявка, Номенклатура, КлючиАналитики, План
)
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(plc.kol - COALESCE(sob.sob, 0) AS numeric(38,3)) AS qty_pcs,
    CAST((plc.kol - COALESCE(sob.sob, 0)) * nom.СредняяМасса AS numeric(38,3)) AS qty_mass,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    plc.req AS request_ref,
    plc.plan_ref AS plan_ref,
    z.КонтрагентСклад AS cw_ref,
    z.ДатаАктуальности AS actuality_date,
    plc.nom AS nomenclature_ref,
    fdp.period_field AS period
FROM plc
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = plc.nom
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = plc.req{cut_z}
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
LEFT JOIN fdp ON fdp.plan_ref = plc.plan_ref
LEFT JOIN sob ON sob.req = plc.req AND sob.nom = plc.nom AND sob.ka = plc.ka AND sob.plan_ref = plc.plan_ref
"""

# B9a — размещение из регистра РазмещениеВПланы.Обороты (ЭТАЛОННОЕ поведение, strict).
_B9A_REG = """
WITH """ + _FDP + """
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
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = ob.Номенклатура
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = ob.Заявка{cut_z}
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
LEFT JOIN fdp ON fdp.plan_ref = ob.План
WHERE pl.ДатаОкончанияОтгрузки >= DATEADD(day, -1, ?)
  AND pl.Номер > 10000 AND pl.Организация IN (?, ?) AND pl.ВидПлана <> ?
  AND ob.AdmDeleted IS NULL{cut_reg}
"""

# B9b — снимок ОстаткиПланов.Итоги@3999. Отсечка к снимку НЕ применяется (обнулила бы его).
_B9B = """
SELECT
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(op.КоличествоШтКПоступлению AS numeric(38,3)) AS qty_pcs,
    CAST(op.КоличествоШтКПоступлению * nom.СредняяМасса AS numeric(38,3)) AS qty_mass,
    op.Номенклатура AS nomenclature_ref,
    CAST(DATEADD(month, DATEDIFF(month, 0, pl.ДатаОкончанияОтгрузки), 0) AS date) AS period
FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиПланов.Итоги] op
JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = op.План
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = op.Номенклатура
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
WHERE op.Период = ? AND pl.ДатаОкончанияОтгрузки >= ? AND pl.Номер > 10000
  AND pl.ВидПлана = ? AND ng.АналитическаяГруппа = ?
  AND ( pl.Организация = ? OR (pl.Организация = ? AND ng.АналитическаяГруппа = ?) )
  AND op.AdmDeleted IS NULL{cut_b9b}
"""


def build_b9a_sql(as_of: datetime | None, *, from_docs: bool) -> str:
    """Собрать SQL блока B9a под выбранный источник размещения и отсечку (вынесено для тестов)."""
    # `РазмещениеВПланы.Обороты` — upsert-агрегат, отсечка к нему не применяется (решает реестр).
    # Шапка плана (`pl`) — обычный документ, её отсечка остаётся.
    placement_cut = cutoff_as_of(TABLE_PLACEMENT_TURNOVERS, as_of)
    if from_docs:
        return _B9A_DOCS.format(
            cut_fdp=as_of_clause(as_of, "tp", "dr", "pl0"),
            cut_plc=as_of_clause(as_of, "pt", "pl"),
            cut_sob=as_of_clause(placement_cut, ""),
            cut_z=as_of_clause(as_of, "z"),
        )
    return _B9A_REG.format(
        cut_fdp=as_of_clause(as_of, "tp", "dr", "pl0"),
        cut_reg=as_of_clause(placement_cut, "ob") + as_of_clause(as_of, "pl"),
        cut_z=as_of_clause(as_of, "z"),
    )


def fetch_plan_balances(
    conn: pyodbc.Connection,
    period: PeriodParams,
    as_of: datetime | None = None,
    *,
    placement_from_docs: bool = False,
) -> list[TabRow]:
    result: list[TabRow] = []

    b9a_sql = build_b9a_sql(as_of, from_docs=placement_from_docs)
    if placement_from_docs:
        b9a_params: tuple[object, ...] = (
            period.date1, PROP_PLAN_DATE_MARK,                 # fdp
            period.shipping_end1, PLAN_STATE_CLOSED,           # plc: Дата>@ДОО1, СостояниеПлана<>Закрыт
            period.today,                                      # plc: ДатаОкончанияОтгрузки>=ТД-1
            ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT, PLAN_TYPE_WAREHOUSE_14,  # plc: Организация, ВидПлана<>14
        )
    else:
        b9a_params = (
            period.date1, PROP_PLAN_DATE_MARK,                 # fdp
            period.today, ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT, PLAN_TYPE_WAREHOUSE_14,  # WHERE
        )

    b9a = fetch_all(conn, b9a_sql, b9a_params)
    for r in b9a:
        result.append(TabRow(
            source="ОстатокПланов",
            qty_pcs=Decimal(r.qty_pcs), qty=Decimal(r.qty_mass) if r.qty_mass is not None else Decimal(0),
            reserve=None, contract_type_ref=r.contract_type_ref, analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref, period=r.period, request_ref=r.request_ref, plan_ref=r.plan_ref,
            warehouse_sender_ref=None, auto_placement=r.auto_placement, auto_reservation=r.auto_reservation,
            cw_channel_ref=r.cw_ref, cw_field3_ref=r.cw_ref, actuality_date=r.actuality_date,
        ))

    b9b = fetch_all(conn, _B9B.format(cut_b9b=as_of_clause(as_of, "pl")), (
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

    logger.info("B9a/B9b ОстатокПланов: строк #таб=%d (B9a=%d, B9b=%d, размещение из %s)",
                len(result), len(b9a), len(b9b),
                "план-документов" if placement_from_docs else "регистра")
    return result
