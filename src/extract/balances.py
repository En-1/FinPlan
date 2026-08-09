"""Остатки из `.Итоги@3999` — spec.md US1/US2, data-model.md → Остатки (`.Итоги@3999`).

ВАЖНО (найдено на живой сверке T042, describe_table на РегистрыНакопления.Остатки*.Итоги, уточнено
владельцем 2026-07-23): реальная схема НЕ соответствует первоначальному предположению data-model.md —

- Ни в `ОстаткиЗаявок.Итоги`, ни в `ОстаткиПланов.Итоги` НЕТ колонки `КонтрагентСклад` — состав ключа
  другой (Заявка/План/Номенклатура/КлючиАналитики).
- `ОстаткиПланов.Итоги` хранит только один количественный ресурс (`КоличествоШт` — штуки; веса/
  «Количество» там нет).
- `ОстаткиЗаявок.Итоги` хранит ЧЕТЫРЕ отдельных именованных ресурса регистра накопления
  (`КоличествоШтЗаказ`/`КоличествоШтКорректировка`/`КоличествоШтСобрано`/`КоличествоШтОтправлено`).
  **Уточнено владельцем**: единой формулы «нетто-остаток» НЕ существует — исходный отчёт 1С
  (виртуальная таблица `.Остатки`) сам переносит все 4 ресурса как отдельные колонки в вывод, без
  вычисления одного числа. Значит выгрузка сырых ресурсов «как есть» — это и есть правильное,
  законченное поведение (не промежуточный шаг, ожидающий формулы).
- Оригинальный запрос владельца также фильтрует `ОстаткиЗаявок` по `Заявка.Статус` и
  `Номенклатура.ОсновнойПоставщик` (тот же фильтр, что и в `extract/requests.py`) и вычисляет среднюю
  массу (`СрМ = SUM(Количество)/SUM(КоличествоШт)` из `Заявка.Товары`, либо `Номенклатура.СредняяМасса`
  как запасной вариант). Это производный отчётный показатель (не «остаток» сам по себе) — его расчёт
  относится к трансформации отчёта (этап 2), здесь не реализуется.

**Исправлено 2026-08-07 (гейт verifier):** оба запроса читали снимки `.Итоги` **без**
`AdmDeleted IS NULL`, хотя колонка у них есть и в блоках B6/B9b фильтр стоит. Мягко удалённые строки
двоили данные (замер: 53 790 строк всего против 50 838 живых, ~5,5 %) — это нарушало FR-027/SC-011.
Фильтр добавлен; числа команды `extract-and-reconcile` по этим разделам после исправления ниже.
Отсечка к снимкам по-прежнему не применяется (обнулила бы их).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime

import pyodbc

from src.config.resolved_params import STATUS_APPROVED, SUPPLIER_KOSTROMA_CHAIN_FACTORY, SUPPLIER_TOPAZ_KOYUZ
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause

logger = logging.getLogger("finplan")

SENTINEL_PERIOD = date(3999, 11, 1)


@dataclass(frozen=True)
class PlanBalanceRow:
    plan_ref: bytes
    nomenclature_ref: bytes
    qty_pcs: float
    qty_pcs_to_receive: float
    sentinel_period: date = SENTINEL_PERIOD


@dataclass(frozen=True)
class RequestBalanceRow:
    """4 сырых ресурса регистра ОстаткиЗаявок — перенесены как есть, как в исходном отчёте 1С
    (владелец подтвердил: нет единой формулы «остатка», см. docstring модуля)."""

    request_ref: bytes
    nomenclature_ref: bytes
    qty_pcs_ordered: float
    qty_pcs_correction: float
    qty_pcs_assembled: float
    qty_pcs_shipped: float
    sentinel_period: date = SENTINEL_PERIOD


PLAN_BALANCES_QUERY = """
SELECT
    План           AS plan_ref,
    Номенклатура    AS nomenclature_ref,
    КоличествоШт     AS qty_pcs,
    КоличествоШтКПоступлению AS qty_pcs_to_receive
FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиПланов.Итоги]
WHERE Период = ? AND AdmDeleted IS NULL
"""

REQUEST_BALANCES_QUERY = """
SELECT
    ост.Заявка                    AS request_ref,
    ост.Номенклатура                AS nomenclature_ref,
    ост.КоличествоШтЗаказ            AS qty_pcs_ordered,
    ост.КоличествоШтКорректировка    AS qty_pcs_correction,
    ост.КоличествоШтСобрано          AS qty_pcs_assembled,
    ост.КоличествоШтОтправлено       AS qty_pcs_shipped
FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок.Итоги] AS ост
JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] AS з ON з.Ссылка = ост.Заявка
JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS ном ON ном.Ссылка = ост.Номенклатура
WHERE
    ост.Период = ?
    AND ост.AdmDeleted IS NULL
    AND з.Статус = ?
    AND (ном.ОсновнойПоставщик = ? OR ном.ОсновнойПоставщик = ?){cut}
"""


def extract_plan_balances(conn: pyodbc.Connection) -> list[PlanBalanceRow]:
    rows = fetch_all(conn, PLAN_BALANCES_QUERY, (SENTINEL_PERIOD,))
    result = [
        PlanBalanceRow(
            plan_ref=row.plan_ref,
            nomenclature_ref=row.nomenclature_ref,
            qty_pcs=float(row.qty_pcs),
            qty_pcs_to_receive=float(row.qty_pcs_to_receive),
        )
        for row in rows
    ]
    logger.info("Выгружено строк остатков планов (%s): %d", SENTINEL_PERIOD, len(result))
    return result


def extract_request_balances(
    conn: pyodbc.Connection, as_of: datetime | None = None
) -> list[RequestBalanceRow]:
    params = (SENTINEL_PERIOD, STATUS_APPROVED, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY)
    rows = fetch_all(conn, REQUEST_BALANCES_QUERY.format(cut=as_of_clause(as_of, "з")), params)
    result = [
        RequestBalanceRow(
            request_ref=row.request_ref,
            nomenclature_ref=row.nomenclature_ref,
            qty_pcs_ordered=float(row.qty_pcs_ordered),
            qty_pcs_correction=float(row.qty_pcs_correction),
            qty_pcs_assembled=float(row.qty_pcs_assembled),
            qty_pcs_shipped=float(row.qty_pcs_shipped),
        )
        for row in rows
    ]
    logger.info("Выгружено строк остатков заявок (%s): %d", SENTINEL_PERIOD, len(result))
    return result
