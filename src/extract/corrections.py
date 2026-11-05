"""Блок #Коррект — корректировки заявок (spec.md US2, FR-002).

T-SQL-перевод BSL-запроса, переданного владельцем 2026-07-21 (params.md → «@Свойство ... убрать фильтр
из блока #Коррект»): фильтр по доп.свойству `ИспользоватьДляАвторазмещения` убран, т.к. свойство не
выгружено в BI-хранилище. Для заявок с корректировкой итоговое количество берётся из корректировки
(актуальное состояние), а не из исходной строки заявки — см. spec.md, Edge Cases.

Окно 133, Г1: отбор симметрирован с расчётом B7 (`sources/corrections_src.py`) дословно — добавлены
`кт.СерияНоменклатуры = <пустой GUID>`, `зт.AdmDeleted IS NULL` (qual) и `кт.AdmDeleted IS NULL`
(main). Значения мер не менялись: серийные/мягко удалённые корректировки в население не входят.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime

import pyodbc

from src.config.resolved_params import (
    STATUS_APPROVED,
    SUPPLIER_KOSTROMA_CHAIN_FACTORY,
    SUPPLIER_TOPAZ_KOYUZ,
)
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause
from src.models.request import RequestLine

logger = logging.getLogger("finplan")

# Соответствует БСЛ-запросу владельца: подзапрос "подз" фильтрует, КАКИЕ заявки (по статусу/поставщику
# основной номенклатуры/дате утверждения) попадают в область корректировок; финальные суммы считаются
# по самой корректировке (Документы.КорректировкаЗаявки.Товары), не по исходной заявке.
CORRECTIONS_QUERY = """
WITH ЗаявкиОсновныхПоставщиков AS (
    SELECT DISTINCT зт.Ссылка AS request_ref
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] AS зт
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] AS з ON з.Ссылка = зт.Ссылка
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS ном ON ном.Ссылка = зт.Номенклатура
    WHERE
        з.Статус = ?
        AND з.Дата > ?
        AND з.Проведен = 0x01
        AND (ном.ОсновнойПоставщик = ? OR ном.ОсновнойПоставщик = ?)
        AND з.ДатаУтверждения >= ? AND зт.AdmDeleted IS NULL{cut_qual}
)
SELECT
    кт.Заявка         AS request_ref,
    кт.Номенклатура    AS nomenclature_ref,
    SUM(кт.КоличествоШт) AS qty_pcs,
    SUM(кт.Количество)   AS qty
FROM bigsoft5_bi_storage.dbo.[Документы.КорректировкаЗаявки.Товары] AS кт
JOIN bigsoft5_bi_storage.dbo.[Документы.КорректировкаЗаявки] AS к ON к.Ссылка = кт.Ссылка
JOIN ЗаявкиОсновныхПоставщиков AS подз ON подз.request_ref = кт.Заявка
WHERE
    к.Проведен = 0x01
    AND кт.СерияНоменклатуры = ?
    AND к.Дата >= ? AND кт.AdmDeleted IS NULL{cut_main}
GROUP BY кт.Заявка, кт.Номенклатура
"""

#: Пустой GUID серии номенклатуры. Фильтр серии перенесён из расчёта B7 дословно
#: (`sources/corrections_src.py:55`): считаются корректировки БЕЗ серии (пустой GUID); вместе с
#: `зт.AdmDeleted IS NULL` (qual) и `кт.AdmDeleted IS NULL` (main) выгрузка отбирает то же
#: население, что расчёт — иначе сверка этапа 1 расходилась бы с ним из-за разного отбора (окно 133, Г1).
#: Публичная (не `_`): её же использует источник сверки заявок в `cli.py`, чтобы значение фильтра
#: серии у сверки и выгрузки не могло разойтись.
EMPTY_SERIES = b"\x00" * 16


@dataclass(frozen=True)
class CorrectionTotal:
    request_ref: bytes
    nomenclature_ref: bytes
    qty_pcs: float
    qty: float


def extract_corrections(
    conn: pyodbc.Connection, date0: date, date1: date, as_of: datetime | None = None
) -> list[CorrectionTotal]:
    params = (
        STATUS_APPROVED,
        date0,
        SUPPLIER_TOPAZ_KOYUZ,
        SUPPLIER_KOSTROMA_CHAIN_FACTORY,
        date1,
        EMPTY_SERIES,
        date1,
    )
    sql = CORRECTIONS_QUERY.format(
        cut_qual=as_of_clause(as_of, "зт", "з"), cut_main=as_of_clause(as_of, "кт", "к")
    )
    rows = fetch_all(conn, sql, params)
    return [
        CorrectionTotal(
            request_ref=row.request_ref,
            nomenclature_ref=row.nomenclature_ref,
            qty_pcs=float(row.qty_pcs),
            qty=float(row.qty),
        )
        for row in rows
    ]


def apply_corrections(
    requests: list[RequestLine], corrections: list[CorrectionTotal]
) -> list[RequestLine]:
    """Заменить qty/qty_pcs скорректированным значением там, где есть корректировка (не сложить)."""
    by_key = {(c.request_ref, c.nomenclature_ref): c for c in corrections}
    result: list[RequestLine] = []
    for req in requests:
        key = (req.request_ref, req.nomenclature_ref)
        correction = by_key.get(key)
        if correction is None:
            result.append(req)
            continue
        result.append(
            RequestLine(
                request_ref=req.request_ref,
                request_date=req.request_date,
                status=req.status,
                nomenclature_ref=req.nomenclature_ref,
                qty_pcs=correction.qty_pcs,
                qty=correction.qty,
                has_correction=True,
                has_reservation=req.has_reservation,
                contractor_warehouse=req.contractor_warehouse,
            )
        )
    logger.info("Применено корректировок к заявкам: %d", len(by_key))
    return result
