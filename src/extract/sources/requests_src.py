"""B3 ЗаяУтв / B4 ЗаяФакт / B5 ЗаяНеСогл — строки #таб из заявок (ВыборкаЭталон.sel, стр. 314-568).

B3 ЗаяУтв: нетто = ЕСЛИ Авторезервирование ТО Σ(проведённый резерв) ИНАЧЕ MAX(0, заявка − коррект).
  Резерв — CTE `rez` (ТОЛЬКО проведённые: INNER JOIN к шапке rh.Проведен=0x01; пре-агрегация по
  документу-резерву — не считаем непроведённые/удалённые и не размножаем заявку построчно); #Коррект
  (БЕЗ фильтра @Свойство — убран по решению владельца, params.md) — LEFT JOIN; КС1 = КС резервирования;
  Период = бакет ДатаУтверждения.
B4 ЗаяФакт: заявка «как есть», Период = бакет Дата, КС1 = КС заявки. Line-level.
B5 ЗаяНеСогл: как B4, но Статус <> @Статус (дополнение к «Утверждён» — спец-GUID не нужен, research §8),
  Период = «Мес» (→ None). Line-level.

Все таблицы .Товары — `AdmDeleted IS NULL`.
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
from src.models.run_metadata import PeriodParams
from src.models.tab_row import SourceKind, TabRow

logger = logging.getLogger("finplan")

_EMPTY_SERIES = b"\x00" * 16

# Бакет периода: DATEADD(month, 1, CASE WHEN d>=Дата3 THEN Дата3 WHEN d>=Дата2 THEN Дата2 ELSE Дата1 END).
_BUCKET = (
    "CAST(DATEADD(month, 1, CASE WHEN {d} >= ? THEN ? WHEN {d} >= ? THEN ? ELSE ? END) AS date)"
)

# ---------- B3 ЗаяУтв ----------
_B3 = """
WITH kor AS (
    SELECT kt.Заявка AS req, kt.Номенклатура AS nom,
           SUM(kt.КоличествоШт) AS kqty, SUM(kt.Количество) AS kmass
    FROM bigsoft5_bi_storage.dbo.[Документы.КорректировкаЗаявки.Товары] kt
    JOIN bigsoft5_bi_storage.dbo.[Документы.КорректировкаЗаявки] kd ON kd.Ссылка = kt.Ссылка
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = kt.Заявка
         AND z.Статус = ? AND z.Дата > ? AND z.ДатаУтверждения >= ?
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n ON n.Ссылка = kt.Номенклатура
         AND n.ОсновнойПоставщик IN (?, ?)
    -- Фильтр по @Свойству («ИспользоватьДляАвторазмещения») УБРАН по решению владельца (params.md):
    -- корректировки вычитаются БЕЗ учёта флага. С фильтром терялись корректировки у КС с флагом=ИСТИНА
    -- (напр. заявка ЗС00366061: ЗаяУтв 871 вместо 135 — корректировка 736 не вычиталась).
    WHERE kd.Проведен = 0x01 AND kt.СерияНоменклатуры = ? AND kd.Дата >= ?
      AND kt.AdmDeleted IS NULL{cut_kor}
    GROUP BY kt.Заявка, kt.Номенклатура
),
zaya AS (
    SELECT zt.Ссылка AS req, zt.Номенклатура AS nom,
           SUM(zt.КоличествоШт) AS zqty, SUM(zt.Количество) AS zmass
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] zt
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = zt.Ссылка
         AND z.Статус = ? AND z.Дата > ? AND z.Проведен = 0x01 AND z.ДатаУтверждения >= ?
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n ON n.Ссылка = zt.Номенклатура
         AND n.ОсновнойПоставщик IN (?, ?)
    WHERE zt.AdmDeleted IS NULL{cut_zaya}
    GROUP BY zt.Ссылка, zt.Номенклатура
),
rez AS (
    -- Только ПРОВЕДЁННЫЕ резервирования (INNER JOIN к шапке), пре-агрегация по документу-резерву —
    -- чтобы НЕ считать непроведённые/удалённые и НЕ размножать заявку построчно (ВыборкаЭталон.sel rez).
    SELECT rt.Заявка AS req, rt.Номенклатура AS nom, rt.Ссылка AS res_doc,
           rh.КонтрагентСклад AS cw,
           SUM(rt.КоличествоШт) AS rqty, SUM(rt.Количество) AS rmass
    FROM bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада.Товары] rt
    JOIN bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада] rh
         ON rh.Ссылка = rt.Ссылка AND rh.Проведен = 0x01 AND rh.Дата > ?
    WHERE rt.AdmDeleted IS NULL{cut_rez}
    GROUP BY rt.Заявка, rt.Номенклатура, rt.Ссылка, rh.КонтрагентСклад
)
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(SUM(CASE WHEN z.Авторезервирование = 0x01 THEN rez.rqty
                  ELSE CASE WHEN zaya.zqty > COALESCE(kor.kqty, 0) THEN zaya.zqty - COALESCE(kor.kqty, 0) ELSE 0 END
             END) AS numeric(38,3)) AS qty_pcs,
    CAST(SUM(CASE WHEN z.Авторезервирование = 0x01 THEN rez.rmass
                  ELSE CASE WHEN zaya.zmass > COALESCE(kor.kmass, 0) THEN zaya.zmass - COALESCE(kor.kmass, 0) ELSE 0 END
             END) AS numeric(38,3)) AS qty_mass,
    CAST(SUM(rez.rmass) AS numeric(38,3)) AS reserve,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    zaya.req AS request_ref,
    z.СкладОтправитель AS warehouse_sender_ref,
    zaya.nom AS nomenclature_ref,
    z.КонтрагентСклад AS cw_channel_ref,
    rez.cw AS cw_field3_ref,
    z.ДатаАктуальности AS actuality_date,
    {period} AS period
FROM zaya
JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = zaya.req{cut_out}
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = zaya.nom
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
LEFT JOIN rez ON rez.req = zaya.req AND rez.nom = zaya.nom
LEFT JOIN kor ON kor.req = zaya.req AND kor.nom = zaya.nom
GROUP BY dc.ВидДоговора, ng.АналитическаяГруппа, z.Авторазмещение, z.Авторезервирование,
         zaya.req, z.СкладОтправитель, zaya.nom, z.КонтрагентСклад, rez.cw,
         z.ДатаАктуальности, z.ДатаУтверждения, zaya.zqty, zaya.zmass, kor.kqty, kor.kmass
""".replace("{period}", _BUCKET.format(d="z.ДатаУтверждения"))

# ---------- B4 ЗаяФакт / B5 ЗаяНеСогл (line-level) ----------
_B4B5 = """
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(zt.КоличествоШт AS numeric(38,3)) AS qty_pcs,
    CAST(zt.Количество AS numeric(38,3)) AS qty_mass,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    zt.Ссылка AS request_ref,
    z.СкладОтправитель AS warehouse_sender_ref,
    zt.Номенклатура AS nomenclature_ref,
    z.КонтрагентСклад AS cw_ref,
    z.ДатаАктуальности AS actuality_date
    {period_col}
FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] zt
JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = zt.Ссылка
JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = zt.Номенклатура
     AND nom.ОсновнойПоставщик IN (?, ?)
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
WHERE z.Проведен = 0x01 AND zt.AdmDeleted IS NULL AND {status} AND z.Дата >= ?{cut}
"""


def _bucket_params(period: PeriodParams) -> tuple[object, ...]:
    return (period.date3, period.date3, period.date2, period.date2, period.date1)


def fetch_zaya_utv(
    conn: pyodbc.Connection, period: PeriodParams, as_of: datetime | None = None
) -> list[TabRow]:
    sql = _B3.format(
        cut_kor=as_of_clause(as_of, "kt", "kd", "z"),
        cut_zaya=as_of_clause(as_of, "zt", "z"),
        cut_rez=as_of_clause(as_of, "rt", "rh"),
        cut_out=as_of_clause(as_of, "z"),
    )
    params = (
        # kor CTE
        STATUS_APPROVED, period.date0, period.date1, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY,
        _EMPTY_SERIES, period.date1,
        # zaya CTE
        STATUS_APPROVED, period.date0, period.date1, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY,
        # rez CTE: rh.Дата > @Дата0
        period.date0,
        # period bucket (ДатаУтверждения) in SELECT
        *_bucket_params(period),
    )
    rows = fetch_all(conn, sql, params)
    result = [
        TabRow(
            source="ЗаяУтв",
            qty_pcs=Decimal(r.qty_pcs) if r.qty_pcs is not None else Decimal(0),
            qty=Decimal(r.qty_mass) if r.qty_mass is not None else Decimal(0),
            reserve=Decimal(r.reserve) if r.reserve is not None else None,
            contract_type_ref=r.contract_type_ref, analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref, period=r.period, request_ref=r.request_ref, plan_ref=None,
            warehouse_sender_ref=r.warehouse_sender_ref, auto_placement=r.auto_placement,
            auto_reservation=r.auto_reservation, cw_channel_ref=r.cw_channel_ref,
            cw_field3_ref=r.cw_field3_ref, actuality_date=r.actuality_date,
        )
        for r in rows
    ]
    logger.info("B3 ЗаяУтв: строк #таб=%d", len(result))
    return result


def _fetch_b4b5(conn: pyodbc.Connection, period: PeriodParams, *, source: SourceKind,
                status_clause: str, status_val: bytes, with_period: bool,
                as_of: datetime | None = None) -> list[TabRow]:
    period_col = (", " + _BUCKET.format(d="z.Дата") + " AS period") if with_period else ""
    sql = _B4B5.format(
        period_col=period_col, status=status_clause, cut=as_of_clause(as_of, "zt", "z")
    )
    # порядок ? в тексте: [бакет периода в SELECT] -> [supplier в JOIN] -> [status, date1 в WHERE]
    params: list[object] = []
    if with_period:
        params += list(_bucket_params(period))
    params += [SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY, status_val, period.date1]
    rows = fetch_all(conn, sql, tuple(params))
    result = [
        TabRow(
            source=source, qty_pcs=Decimal(r.qty_pcs), qty=Decimal(r.qty_mass), reserve=None,
            contract_type_ref=r.contract_type_ref, analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref, period=(r.period if with_period else None),
            request_ref=r.request_ref, plan_ref=None, warehouse_sender_ref=r.warehouse_sender_ref,
            auto_placement=r.auto_placement, auto_reservation=r.auto_reservation,
            cw_channel_ref=r.cw_ref, cw_field3_ref=r.cw_ref, actuality_date=r.actuality_date,
        )
        for r in rows
    ]
    logger.info("%s: строк #таб=%d", source, len(result))
    return result


def fetch_zaya_fakt(
    conn: pyodbc.Connection, period: PeriodParams, as_of: datetime | None = None
) -> list[TabRow]:
    return _fetch_b4b5(conn, period, source="ЗаяФакт", status_clause="z.Статус = ?",
                       status_val=STATUS_APPROVED, with_period=True, as_of=as_of)


def fetch_zaya_nesogl(
    conn: pyodbc.Connection, period: PeriodParams, as_of: datetime | None = None
) -> list[TabRow]:
    # B5: Статус <> @Статус (дополнение к «Утверждён»); Период = «Мес» → None.
    return _fetch_b4b5(conn, period, source="ЗаяНеСогл", status_clause="z.Статус <> ?",
                       status_val=STATUS_APPROVED, with_period=False, as_of=as_of)
