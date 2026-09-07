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
from datetime import datetime

import pyodbc

from src.extract.sources.balances_src import fetch_balances
from src.extract.sources.corrections_src import fetch_corrections
from src.extract.sources.fact_plan import fetch_fact_brak, fetch_fact_plan
from src.extract.sources.plan_balances_src import fetch_plan_balances
from src.extract.sources.requests_src import fetch_zaya_fakt, fetch_zaya_nesogl, fetch_zaya_utv
from src.models.run_metadata import PeriodParams
from src.models.tab_row import TabRow
from src.reconcile.mass_oracle import assert_mass

logger = logging.getLogger("finplan")


@dataclass(frozen=True)
class CoverageNote:
    """Известное отклонение покрытия для отчёта о сверке (FR-015/FR-020)."""

    key: str
    comment: str


COVERAGE_NOTES: tuple[CoverageNote, ...] = (
    CoverageNote("Перезаказ", "Блок 'Перезаказ' (.sel) не перенесён — задокументированный пробел (~10 строк)."),
    CoverageNote("Монт", "Колонка 'Монт' (УЕ) не считается — регистр УеПоНоменклатуре не синхронизирован."),
    CoverageNote(
        "src_Остатки",
        "Источник — снимок ОстаткиЗаявок.Итоги на as_of прогона (осознанный выбор: переход на движения "
        "заблокирован гейтом REQ-3 — они исторически неполны и дали бы 2,07×; specs/003-*/research.md §4). "
        "Резерв с фичи 003 вычитается из движений регистра (ранее — из мёртвой .Итоги 2023 г., т.е. как ноль).",
    ),
    CoverageNote(
        "src_ОстатокПланов",
        "Источник — эталонный регистр РазмещениеВПланы.Обороты (как в ВыборкаЭталон.sel стр. 793-838). "
        "Неэталонный gate по ОстаткиПланов.Итоги удалён в фиче 003 (specs/003-*/research.md §5); "
        "смешанный срез plc/sob устранён — блок читается на одном as_of.",
    ),
    CoverageNote(
        "B8_СОстСУ",
        "Блок B8 «СОстСУ» не перенесён: @ВидУстан/@СкладОтпр не резолвлены. Верхняя граница вклада "
        "измерена (до 1 686 259 шт по одному виду установки) — specs/003-*/research.md §7.",
    ),
)


def build_tab(
    conn: pyodbc.Connection,
    period: PeriodParams,
    as_of: datetime | None = None,
    *,
    placement_from_docs: bool = False,
    request_source: str = "itogi",
) -> list[TabRow]:
    """Собрать `#таб` из всех источников B1–B9 на единый момент `as_of` (принцип IX).

    **Побочный эффект назван явно: функция не только собирает, но и РОНЯЕТ прогон**, если масса
    блока B1 не подтверждается независимым измерением 1С (`reconcile.mass_oracle.assert_mass`, код
    возврата 13). Это цена одной точки подключения: позвать оракул из двух команд CLI значило бы
    завести два места, где его можно забыть, а собранные строки существуют только здесь. Цена
    измерена — один дополнительный запрос к BI (~40 с) в каждом прогоне `build-report`, `capture` и
    `capture-verify`.
    """
    rows: list[TabRow] = []
    rows += fetch_fact_plan(conn, period, as_of)      # B1
    rows += fetch_fact_brak(conn, period, as_of)      # B2
    rows += fetch_zaya_utv(conn, period, as_of)       # B3
    rows += fetch_zaya_fakt(conn, period, as_of)      # B4
    rows += fetch_zaya_nesogl(conn, period, as_of)    # B5
    rows += fetch_balances(                           # B6 (Остатки/ОстаткиНепр)
        conn, period, as_of,
        placement_from_docs=placement_from_docs, request_source=request_source,
    )
    rows += fetch_corrections(conn, period, as_of)    # B7
    plan_balances = fetch_plan_balances(              # B9a/B9b
        conn, period, as_of, placement_from_docs=placement_from_docs,
    )
    rows += plan_balances.rows
    # Перепись блоков едет отдельно от строк намеренно: пустой блок строк не даёт вовсе, и без
    # переписи «блок дал ноль» неотличимо от «блока нет» (окно 102).
    logger.info(
        "Перепись блоков ОстатокПланов: %s",
        ", ".join(f"{c.block}={c.rows}" + (" (пусто)" if c.empty else "") for c in plan_balances.census),
    )
    logger.info("Собран #таб: всего строк=%d (as_of=%s)", len(rows), as_of)
    # Оракул массы — ОДНА точка подключения на все команды (окно 105, предмет 1). Стоит здесь, а не
    # рядом с `assert_granularity_all_copies` в `cli.py`, по единственной причине: там его пришлось бы
    # позвать дважды (`build-report` и `capture`), то есть завести два места, где его можно забыть.
    # Проверять нужно уже СОБРАННЫЕ строки, а до `build_tab` их не существует.
    assert_mass(conn, rows, period, as_of)
    return rows
