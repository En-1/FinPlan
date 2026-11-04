"""B7 Коррект — корректировки заявок как отдельный источник #таб (ВыборкаЭталон.sel, стр. 736-788).

Подзапрос `qual` — заявки, квалифицирующие область корректировок (Статус=@Статус, Дата>@Дата0,
Проведен, ДатаУтверждения>=@Дата1, и есть позиция от @ОП/@ОП2). Затем ВСЕ корректировки этих заявок
(фильтр поставщика — на заявке, не на строке корректировки — как в .sel). Фильтр @Свойство
(ИспользоватьДляАвторазмещения) УБРАН по решению владельца (params.md; как в #Коррект B3) — корректировки
без учёта флага. Строки — по зерну ЗАЯВКИ (окно 131; до него — по документу корректировки).

Биром для 'Коррект' всегда 1 (первая ветвь: не 'Остатки' и не '%Зая%') → источник сверяем напрямую.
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
from src.models.tab_row import TabRow

logger = logging.getLogger("finplan")

_SQL = """
SELECT
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(SUM(kt.КоличествоШт) AS numeric(38,3)) AS qty_pcs,
    CAST(SUM(kt.Количество)   AS numeric(38,3)) AS qty_mass,
    kt.Заявка AS request_ref,
    kt.Номенклатура AS nomenclature_ref,
    kd.КонтрагентСклад AS cw_ref
FROM bigsoft5_bi_storage.dbo.[Документы.КорректировкаЗаявки.Товары] kt
JOIN bigsoft5_bi_storage.dbo.[Документы.КорректировкаЗаявки] kd ON kd.Ссылка = kt.Ссылка
JOIN (
    SELECT DISTINCT зт.Ссылка AS request_ref
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] зт
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] з ON з.Ссылка = зт.Ссылка
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n2 ON n2.Ссылка = зт.Номенклатура
    WHERE з.Статус = ? AND з.Дата > ? AND з.Проведен = 0x01
      AND n2.ОсновнойПоставщик IN (?, ?) AND з.ДатаУтверждения >= ?
      AND зт.AdmDeleted IS NULL{cut_qual}
) qual ON qual.request_ref = kt.Заявка
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = kt.Номенклатура
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
-- Фильтр @Свойство убран по решению владельца (params.md; как в #Коррект B3) —
-- корректировки без учёта флага «ИспользоватьДляАвторазмещения».
WHERE kd.Проведен = 0x01 AND kt.СерияНоменклатуры = ? AND kd.Дата >= ?
  AND kt.AdmDeleted IS NULL{cut_main}
-- Зерно — kt.Заявка, как в эталоне (.sel:2-6,36-39; окно 131, дефект №1 замера 116): GROUP BY и
-- request_ref — по заявке. Суммы мер не меняются (замер 116: 30 212 шт / 92 544,45 г в обоих зернах),
-- одноимённые строки разных документов корректировки схлопываются (−770 строк, +6,2 %).
GROUP BY kt.Заявка, kt.Номенклатура, kd.КонтрагентСклад, ng.АналитическаяГруппа
"""

_EMPTY_SERIES = b"\x00" * 16


def fetch_corrections(
    conn: pyodbc.Connection, period: PeriodParams, as_of: datetime | None = None
) -> list[TabRow]:
    sql = _SQL.format(
        cut_qual=as_of_clause(as_of, "зт", "з"),
        cut_main=as_of_clause(as_of, "kt", "kd"),
    )
    params = (
        STATUS_APPROVED, period.date0, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY, period.date1,
        _EMPTY_SERIES, period.date1,
    )
    rows = fetch_all(conn, sql, params)
    result = [
        TabRow(
            source="Коррект",
            qty_pcs=Decimal(r.qty_pcs),
            qty=Decimal(r.qty_mass) if r.qty_mass is not None else Decimal(0),
            reserve=None,
            contract_type_ref=None,
            analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref,
            period=None,  # "Мес" в .sel — не дата
            request_ref=r.request_ref,
            plan_ref=None,
            warehouse_sender_ref=None,
            auto_placement=None,
            auto_reservation=None,
            cw_channel_ref=r.cw_ref,
            cw_field3_ref=r.cw_ref,
            actuality_date=None,
        )
        for r in rows
    ]
    logger.info("B7 Коррект: строк #таб=%d", len(result))
    return result
