"""CLI-точка входа — spec.md US4 (параметризация прогона), quickstart.md.

batch/ETL-природа (принцип VI конституции): один прогон = одна команда, без HTTP-эндпоинта.
Параметризация периода/GUID — через аргументы командной строки, секреты — только через `.env`/CI.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime

import click
import pyodbc

from src.config.logging import configure_logging
from src.config.resolved_params import (
    METAL_GOLD,
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_STATE_CLOSED,
    PLAN_TYPE_EXCLUDED_RECUT,
    STATUS_APPROVED,
)
from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.extract.balances import extract_plan_balances, extract_request_balances
from src.extract.contractor_warehouse import count_unresolved
from src.extract.corrections import apply_corrections, extract_corrections
from src.extract.hierarchies import (
    extract_contractor_channel_membership,
    extract_retail_departments,
    extract_shish_warehouses,
)
from src.extract.nomenclature import extract_nomenclature
from src.extract.plans import PlansFilter, extract_plans
from src.extract.requests import RequestsFilter, extract_requests
from src.extract.reservations import apply_reservations, extract_reservation_keys
from src.extract.turnovers import extract_plan_turnovers
from src.models.plan import PlanLine
from src.models.reconciliation_report import ReconciliationSection
from src.models.request import RequestLine
from src.models.run_metadata import PeriodParams, RunMetadata
from src.reconcile.compare import compare_section
from src.reconcile.report import build_report

logger = logging.getLogger("finplan")


def _reconcile_plans(
    conn: pyodbc.Connection, plans_filter: PlansFilter, extracted: list[PlanLine]
) -> ReconciliationSection:
    aggregate_query = """
    SELECT COUNT(*) AS cnt, SUM(pt.КоличествоШт) AS qty_pcs, SUM(pt.Количество) AS qty
    FROM bigsoft5_bi_storage.dbo.[Документы.План] AS p
    JOIN bigsoft5_bi_storage.dbo.[Документы.План.Товары] AS pt ON pt.Ссылка = p.Ссылка
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS ном ON ном.Ссылка = pt.Номенклатура
    WHERE p.Проведен = 0x01 AND p.Организация IN (?, ?) AND p.ВидПлана <> ? AND p.Дата >= ?
      AND p.Номер > 10000 AND ном.ОсновнойМеталл = ? AND p.СостояниеПлана = ?
    """
    row = fetch_all(
        conn,
        aggregate_query,
        (
            *plans_filter.organization_refs,
            PLAN_TYPE_EXCLUDED_RECUT,
            plans_filter.date1,
            METAL_GOLD,
            PLAN_STATE_CLOSED,
        ),
    )[0]
    return compare_section(
        section="plans",
        filter_description=f"Организация IN {plans_filter.organization_refs!r}, Дата>={plans_filter.date1}",
        row_count_extracted=len(extracted),
        row_count_source=row.cnt,
        qty_pcs_extracted=sum(p.qty_pcs for p in extracted),
        qty_pcs_source=float(row.qty_pcs or 0),
        qty_extracted=sum(p.qty for p in extracted),
        qty_source=float(row.qty or 0),
    )


def _reconcile_requests(
    conn: pyodbc.Connection, requests_filter: RequestsFilter, extracted: list[RequestLine]
) -> ReconciliationSection:
    """Сверка раздела requests — принудительно not_covered из-за нерезолвленного статуса
    «несогласована» (см. src/config/pending_params.py, найдено на /speckit-verify).

    ИЗВЕСТНОЕ ОГРАНИЧЕНИЕ (найдено на /speckit-review): источник ниже — сырые `Заявка.Товары`, БЕЗ
    корректировок (`extract/corrections.py`). `extracted` же содержит скорректированные значения
    (`apply_corrections`). Для заявок с корректировкой это даст расхождение qty. Сейчас это замаскировано
    принудительным `not_covered` (статус «несогласована» не резолвлен) — как только он резолвится и
    маскировка снимется, этот источник тоже придётся скорректировать (независимо продублировать логику
    `#Коррект` в SQL, а не переиспользовать `apply_corrections`, чтобы сверка оставалась независимой
    проверкой, а не тавтологией). Не чинить втихую вместе с резолвом статуса — заводить отдельно.
    """
    aggregate_query = """
    SELECT COUNT(*) AS cnt, SUM(rt.КоличествоШт) AS qty_pcs, SUM(rt.Количество) AS qty
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка] AS r
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] AS rt ON rt.Ссылка = r.Ссылка
    WHERE r.Проведен = 0x01 AND r.Статус = ? AND r.Дата >= ?
    """
    row = fetch_all(conn, aggregate_query, (STATUS_APPROVED, requests_filter.date1))[0]
    return compare_section(
        section="requests",
        filter_description=f"Статус=Утвержден (несогласована не резолвлена), Дата>={requests_filter.date1}",
        row_count_extracted=len(extracted),
        row_count_source=row.cnt,
        qty_pcs_extracted=sum(r.qty_pcs for r in extracted),
        qty_pcs_source=float(row.qty_pcs or 0),
        qty_extracted=sum(r.qty for r in extracted),
        qty_source=float(row.qty or 0),
    )


@click.group()
def cli() -> None:
    """ФинПлан — batch/ETL выгрузка и сверка данных для отчёта по запуску."""


@cli.command("extract-and-reconcile")
@click.option("--date0", type=click.DateTime(formats=["%Y-%m-%d"]), default="2024-01-01")
@click.option("--date1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date3", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--shipping-end1", "shipping_end1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--shipping-end2", "shipping_end2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
def extract_and_reconcile(
    date0: datetime,
    date1: datetime,
    date2: datetime,
    date3: datetime,
    shipping_end1: datetime,
    shipping_end2: datetime,
) -> None:
    """Выполнить выгрузку планов+заявок за период и обязательную сверку с источником (US1-US3)."""
    configure_logging()
    period = PeriodParams(
        date0=date0.date(),
        date1=date1.date(),
        date2=date2.date(),
        date3=date3.date(),
        today=date.today(),
        shipping_end1=shipping_end1.date(),
        shipping_end2=shipping_end2.date(),
    )
    run_metadata = RunMetadata(period_params=period)
    logger.info("Прогон %s начат (период: %s)", run_metadata.run_id, period)

    mssql_settings = load_mssql_settings()
    retry_settings = load_retry_settings()
    plans_filter = PlansFilter(
        organization_refs=(ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT), date1=period.date1
    )
    requests_filter = RequestsFilter(date1=period.date1)

    with get_connection(mssql_settings, retry_settings) as conn:
        plans = extract_plans(conn, plans_filter)
        requests = extract_requests(conn, requests_filter)
        corrections = extract_corrections(conn, date0=period.date0, date1=period.date1)
        requests = apply_corrections(requests, corrections)
        reservation_keys = extract_reservation_keys(conn)
        requests = apply_reservations(requests, reservation_keys)
        request_balances = extract_request_balances(conn)
        plan_balances = extract_plan_balances(conn)
        contractor_channels = extract_contractor_channel_membership(conn)
        retail_departments = extract_retail_departments(conn)
        shish_warehouses = extract_shish_warehouses(conn)
        plan_turnovers = extract_plan_turnovers(conn, period.date1, period.date3)

        nomenclature_refs = {p.nomenclature_ref for p in plans} | {r.nomenclature_ref for r in requests}
        nomenclature = extract_nomenclature(conn, nomenclature_refs)

        plans_section = _reconcile_plans(conn, plans_filter, plans)
        requests_section = _reconcile_requests(conn, requests_filter, requests)

    unresolved_plan_warehouse = sum(1 for p in plans if p.warehouse_ref is None)
    unresolved_request_cw = count_unresolved([r.contractor_warehouse for r in requests])

    report = build_report(run_metadata, [plans_section, requests_section])

    click.echo(
        json.dumps(
            {
                "run_id": run_metadata.run_id,
                "plans_extracted": len(plans),
                "requests_extracted": len(requests),
                "request_balances": len(request_balances),
                "plan_balances": len(plan_balances),
                "contractor_channel_membership": len(contractor_channels),
                "retail_departments": len(retail_departments),
                "shish_warehouses": len(shish_warehouses),
                "plan_turnovers": len(plan_turnovers),
                "nomenclature": len(nomenclature),
                "unresolved_warehouse_plans": unresolved_plan_warehouse,
                "unresolved_contractor_warehouse_requests": unresolved_request_cw,
                "reconciliation_overall_status": report.overall_status,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@cli.command("build-report")
@click.option("--date0", type=click.DateTime(formats=["%Y-%m-%d"]), default="2018-10-01")
@click.option("--date1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date3", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--today", "today_", type=click.DateTime(formats=["%Y-%m-%d"]), default=None)
@click.option("--shipping-end1", "shipping_end1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--shipping-end2", "shipping_end2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--output-dir", "output_dir", default=None, help="Каталог .xlsx (иначе REPORT_OUTPUT_DIR)")
@click.option("--golden", "golden_path", default="specs/002-otchet-po-zapusku/golden-master/golden_baseline.json",
              help="Путь к golden-базовой линии для сверки (US3)")
def build_report_cmd(
    date0: datetime, date1: datetime, date2: datetime, date3: datetime, today_: datetime | None,
    shipping_end1: datetime, shipping_end2: datetime, output_dir: str | None, golden_path: str,
) -> None:
    """Этап 2: собрать #таб → канал/Биром/агрегация → Excel-отчёт (Биром=1) → сверка с golden."""
    from src.config.settings import load_report_output_dir
    from src.excel.writer import write_report_xlsx
    from src.reconcile.launch_reconcile import reconcile_launch
    from src.transform.aggregate import aggregate
    from src.transform.context import load_context
    from src.transform.report import build_report as build_report_rows
    from src.transform.sources import build_tab

    configure_logging()
    period = PeriodParams(
        date0=date0.date(), date1=date1.date(), date2=date2.date(), date3=date3.date(),
        today=(today_.date() if today_ else date.today()),
        shipping_end1=shipping_end1.date(), shipping_end2=shipping_end2.date(),
    )
    run_metadata = RunMetadata(period_params=period)
    logger.info("build-report %s начат (период %s)", run_metadata.run_id, period)

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        tab = build_tab(conn, period)
        ctx = load_context(conn, tab)
    agg = aggregate(tab, ctx)
    report_rows = build_report_rows(agg, ctx)

    out_dir = load_report_output_dir(output_dir)
    xlsx_path = write_report_xlsx(report_rows, out_dir, run_metadata.run_id, period.date1)
    recon = reconcile_launch(agg, golden_path)

    click.echo(
        json.dumps(
            {
                "run_id": run_metadata.run_id,
                "tab_rows": len(tab),
                "launch_rows": len(report_rows),
                "excel": xlsx_path,
                "reconciliation": recon.as_dict(),
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    cli()
