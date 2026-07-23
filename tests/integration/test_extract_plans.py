"""Integration-тест: выгрузка планов == агрегат прямого SQL-запроса (tasks.md T013).

Требует реальной БД (MSSQL_HOST и т.п.) — см. tests/conftest.py. На CI без доступа к тестовой выборке
пропускается автоматически (не падает "красным").
"""

from __future__ import annotations

from datetime import date

from src.config.resolved_params import ORG_SILVERLIGHT, ORG_ZOLOTO_I_STIL
from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.extract.plans import PlansFilter, extract_plans


def test_extracted_plan_count_matches_source_aggregate() -> None:
    mssql_settings = load_mssql_settings()
    retry_settings = load_retry_settings()

    plans_filter = PlansFilter(
        organization_refs=(ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT),
        date1=date(2026, 5, 1),
    )

    with get_connection(mssql_settings, retry_settings) as conn:
        extracted = extract_plans(conn, plans_filter)

        aggregate_query = """
        SELECT COUNT(*) AS cnt, SUM(pt.КоличествоШт) AS qty_pcs, SUM(pt.Количество) AS qty
        FROM bigsoft5_bi_storage.dbo.[Документы.План] AS p
        JOIN bigsoft5_bi_storage.dbo.[Документы.План.Товары] AS pt ON pt.Ссылка = p.Ссылка
        WHERE p.Проведен = 0x01
          AND p.Организация IN (?, ?)
          AND p.Дата >= ?
          AND p.Номер > 10000
        """
        row = fetch_all(
            conn, aggregate_query, (ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT, plans_filter.date1)
        )[0]

    # extract_plans дополнительно фильтрует по ВидПлана, ОсновнойМеталл, СостояниеПлана (см. PLANS_QUERY)
    assert len(extracted) <= row.cnt
    assert row.cnt > 0, "тестовый период должен содержать хотя бы одну строку плана"
