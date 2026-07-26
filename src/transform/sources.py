"""Сборка `#таб` — единый набор строк из 9 источников B1–B9 (раздел 3 ВыборкаЭталон.sel).

Каждый source-модуль (`src/extract/sources/*`) отдаёт строки грануляции `#таб` (`TabRow`).
Здесь — конкатенация в единый набор + метаданные покрытия (для сверки US3).

Покрытие (research §6/§8/§10):
  - B5 ЗаяНеСогл — производится (`Статус<>@Статус`); ранее ошибочно `not_covered`.
  - `#ФаактДатаПлан` — заполняется (данные в BI есть); Период планов частично из доп.реквизита.
  - Перезаказ (10 строк .sel) — не переносится (задокументированный пробел).
  - B6 Остатки, B9a ОстатокПланов — известные BI-семантические остатки (см. research §10).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pyodbc

from src.extract.sources.balances_src import fetch_balances
from src.extract.sources.corrections_src import fetch_corrections
from src.extract.sources.fact_plan import fetch_fact_brak, fetch_fact_plan
from src.extract.sources.plan_balances_src import fetch_plan_balances
from src.extract.sources.requests_src import fetch_zaya_fakt, fetch_zaya_nesogl, fetch_zaya_utv
from src.models.run_metadata import PeriodParams
from src.models.tab_row import TabRow

logger = logging.getLogger("finplan")


@dataclass(frozen=True)
class CoverageNote:
    """Известное отклонение покрытия для отчёта о сверке (FR-015/FR-020)."""

    key: str
    comment: str


COVERAGE_NOTES: tuple[CoverageNote, ...] = (
    CoverageNote("Перезаказ", "Блок 'Перезаказ' (.sel) не перенесён — задокументированный пробел (~10 строк)."),
    CoverageNote("Монт", "Колонка 'Монт' (УЕ) не считается — регистр УеПоНоменклатуре не синхронизирован."),
    CoverageNote("src_Остатки", "BI-семантика ОстаткиЗаявок.Итоги (кумулятив vs текущий остаток) — нетто завышен, см. research §10."),
    CoverageNote("src_ОстатокПланов", "BI-реконструкция РазмещениеВПланы (нет базового регистра) — зазор ~1%, см. research §10."),
)


def build_tab(conn: pyodbc.Connection, period: PeriodParams) -> list[TabRow]:
    """Собрать `#таб` из всех источников B1–B9."""
    rows: list[TabRow] = []
    rows += fetch_fact_plan(conn, period)      # B1
    rows += fetch_fact_brak(conn, period)      # B2
    rows += fetch_zaya_utv(conn, period)       # B3
    rows += fetch_zaya_fakt(conn, period)      # B4
    rows += fetch_zaya_nesogl(conn, period)    # B5
    rows += fetch_balances(conn, period)       # B6 (Остатки/ОстаткиНепр)
    rows += fetch_corrections(conn, period)    # B7
    rows += fetch_plan_balances(conn, period)  # B9a/B9b
    logger.info("Собран #таб: всего строк=%d", len(rows))
    return rows
