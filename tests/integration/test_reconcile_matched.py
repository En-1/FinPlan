"""Integration-тест: сверка планов на тестовом периоде (tasks.md T031).

Требует реальной БД — см. tests/conftest.py. После T040 (2026-07-23) `ОсновнойМеталл`/`СостояниеПлана`
резолвлены — раздел "plans" больше не зависит от незакрытых параметров и должен сходиться с источником
при тех же фильтрах (`overall_status == "matched"`), а не `not_covered`.
"""

from __future__ import annotations

from datetime import date

from src.config.resolved_params import (
    METAL_GOLD,
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_STATE_CLOSED,
    PLAN_TYPE_EXCLUDED_RECUT,
)
from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.extract.plans import PlansFilter, extract_plans
from src.models.run_metadata import PeriodParams, RunMetadata
from src.reconcile.compare import compare_section
from src.reconcile.report import build_report

TEST_PERIOD = PeriodParams(
    date0=date(2024, 1, 1),
    date1=date(2026, 5, 1),
    date2=date(2026, 6, 1),
    date3=date(2026, 7, 1),
    today=date(2026, 7, 21),
    shipping_end1=date(2026, 4, 20),
    shipping_end2=date(2026, 9, 1),
)


def test_plans_reconciliation_matches_source_after_t040() -> None:
    mssql_settings = load_mssql_settings()
    retry_settings = load_retry_settings()
    plans_filter = PlansFilter(
        organization_refs=(ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT), date1=TEST_PERIOD.date1
    )

    with get_connection(mssql_settings, retry_settings) as conn:
        extracted = extract_plans(conn, plans_filter)

        # Тот же набор фильтров, что и в extract_plans.PLANS_QUERY — независимая сверка (не тот же SQL-текст).
        # `pt.AdmDeleted IS NULL` добавлен окном 133 (№4): выгрузка больше не отдаёт мягко удалённые
        # строки — зеркало обязано видеть то же население, иначе сверка ловит дельту от нового фильтра.
        aggregate_query = """
        SELECT COUNT(*) AS cnt, SUM(pt.КоличествоШт) AS qty_pcs, SUM(pt.Количество) AS qty
        FROM bigsoft5_bi_storage.dbo.[Документы.План] AS p
        JOIN bigsoft5_bi_storage.dbo.[Документы.План.Товары] AS pt ON pt.Ссылка = p.Ссылка
        JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS ном ON ном.Ссылка = pt.Номенклатура
        WHERE p.Проведен = 0x01 AND p.Организация IN (?, ?) AND p.ВидПлана <> ? AND p.Дата >= ?
          AND p.Номер > 10000 AND ном.ОсновнойМеталл = ? AND p.СостояниеПлана = ? AND pt.AdmDeleted IS NULL
        """
        source_row = fetch_all(
            conn,
            aggregate_query,
            (
                ORG_ZOLOTO_I_STIL,
                ORG_SILVERLIGHT,
                PLAN_TYPE_EXCLUDED_RECUT,
                plans_filter.date1,
                METAL_GOLD,
                PLAN_STATE_CLOSED,
            ),
        )[0]

    section = compare_section(
        section="plans",
        filter_description="Организация IN (ЗиС, СЛ), Дата>=2026-05-01, Металл=Золото, Состояние=Закрыт",
        row_count_extracted=len(extracted),
        row_count_source=source_row.cnt,
        qty_pcs_extracted=sum(p.qty_pcs for p in extracted),
        qty_pcs_source=float(source_row.qty_pcs or 0),
        qty_extracted=sum(p.qty for p in extracted),
        qty_source=float(source_row.qty or 0),
    )
    report = build_report(RunMetadata(period_params=TEST_PERIOD), [section])

    assert report.overall_status == "passed"
    assert report.sections[0].status == "matched"
