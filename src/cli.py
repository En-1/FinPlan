"""CLI-точка входа — spec.md US4 (параметризация прогона), quickstart.md.

batch/ETL-природа (принцип VI конституции): один прогон = одна команда, без HTTP-эндпоинта.
Параметризация периода/GUID — через аргументы командной строки, секреты — только через `.env`/CI.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import cast

import click
import pyodbc

from src.config.logging import configure_logging
from src.config.resolved_params import (
    METAL_GOLD,
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_BALANCES_FROM_DOCS,
    PLAN_STATE_CLOSED,
    PLAN_TYPE_EXCLUDED_RECUT,
    STATUS_APPROVED,
)
from src.config.source_registry import TABLE_REQUEST_BALANCES_TOTALS
from src.config.settings import (
    AsOfThresholds,
    load_as_of_policy,
    load_as_of_thresholds,
    load_mssql_settings,
    load_request_balances_source,
    load_retry_settings,
)
from src.db.connection import fetch_all, get_connection
from src.db.cutoff import as_of_clause
from src.db.freshness import decide_as_of, propagation_check, recheck, snapshot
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
from src.models.errors import FinplanRunError
from src.models.freshness import (
    AsOfDecision,
    AsOfPolicy,
    InvariantViolation,
    SourceFreshness,
)
from src.models.plan import PlanLine
from src.models.reconciliation_report import ReconciliationSection
from src.models.request import RequestLine
from src.models.run_metadata import PeriodParams, RunMetadata
from src.reconcile.compare import compare_section
from src.reconcile.report import build_report

logger = logging.getLogger("finplan")


def _reconcile_plans(
    conn: pyodbc.Connection,
    plans_filter: PlansFilter,
    extracted: list[PlanLine],
    as_of: datetime | None = None,
) -> ReconciliationSection:
    """Сверка раздела plans. Источник сверки MUST читаться на том же `as_of`, что и выгрузка,
    иначе сравниваются разные срезы и расхождение появляется из воздуха (принцип IX)."""
    aggregate_query = """
    SELECT COUNT(*) AS cnt, SUM(pt.КоличествоШт) AS qty_pcs, SUM(pt.Количество) AS qty
    FROM bigsoft5_bi_storage.dbo.[Документы.План] AS p
    JOIN bigsoft5_bi_storage.dbo.[Документы.План.Товары] AS pt ON pt.Ссылка = p.Ссылка
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS ном ON ном.Ссылка = pt.Номенклатура
    WHERE p.Проведен = 0x01 AND p.Организация IN (?, ?) AND p.ВидПлана <> ? AND p.Дата >= ?
      AND p.Номер > 10000 AND ном.ОсновнойМеталл = ? AND p.СостояниеПлана = ?{cut}
    """
    row = fetch_all(
        conn,
        aggregate_query.format(cut=as_of_clause(as_of, "p", "pt")),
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
    conn: pyodbc.Connection,
    requests_filter: RequestsFilter,
    extracted: list[RequestLine],
    as_of: datetime | None = None,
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
    WHERE r.Проведен = 0x01 AND r.Статус = ? AND r.Дата >= ?{cut}
    """
    row = fetch_all(
        conn,
        aggregate_query.format(cut=as_of_clause(as_of, "r", "rt")),
        (STATUS_APPROVED, requests_filter.date1),
    )[0]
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


def _as_of_options(f: Callable[..., None]) -> Callable[..., None]:
    """Общие опции момента данных (фича 003): политика, явный as_of, пороги устаревания."""
    f = click.option("--policy", "policy", type=click.Choice(["strict", "latest"]), default=None,
                     help="Политика согласованности: strict (по умолчанию) | latest (диагностика)")(f)
    f = click.option("--as-of", "as_of_opt", type=click.DateTime(
        formats=["%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"]), default=None,
        help="Явный момент данных (для воспроизводимого повторного прогона)")(f)
    f = click.option("--as-of-error-hours", "error_hours", type=float, default=None,
                     help="Порог отказа по давности as_of, ч (по умолчанию 24)")(f)
    f = click.option("--as-of-warn-hours", "warn_hours", type=float, default=None,
                     help="Порог предупреждения по давности as_of, ч (по умолчанию 12)")(f)
    f = click.option("--placement-source", "placement_source",
                     type=click.Choice(["register", "docs"]), default=None,
                     help="Источник размещения: register (эталон, по умолчанию в strict) | docs "
                          "(только диагностика — смешивает моменты, см. specs/003-*/research.md §6)")(f)
    f = click.option("--request-balances-source", "request_source",
                     type=click.Choice(["itogi", "moves", "itogi_plus_delta"]), default=None,
                     help="Источник остатков заявок (по умолчанию itogi — см. specs/003-*/research.md §4)")(f)
    return f


def _resolve_as_of(
    conn: pyodbc.Connection,
    *,
    policy_opt: str | None,
    as_of_opt: datetime | None,
    error_hours: float | None,
    warn_hours: float | None,
    period_end: date | None,
) -> tuple[AsOfDecision, tuple[SourceFreshness, ...], AsOfThresholds]:
    """Снять свежесть, вычислить as_of и проверить его пригодность (FR-001…FR-005, FR-018, FR-019)."""
    policy = cast(AsOfPolicy, load_as_of_policy(policy_opt))
    thresholds = load_as_of_thresholds(error_hours, warn_hours)
    freshness_start = snapshot(conn)
    decision = decide_as_of(
        freshness_start, policy, thresholds, cli_as_of=as_of_opt, period_end=period_end
    )
    for w in decision.warnings:
        logger.warning("as_of: %s", w)
    return decision, freshness_start, thresholds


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
@_as_of_options
def extract_and_reconcile(
    date0: datetime,
    date1: datetime,
    date2: datetime,
    date3: datetime,
    shipping_end1: datetime,
    shipping_end2: datetime,
    policy: str | None,
    as_of_opt: datetime | None,
    error_hours: float | None,
    warn_hours: float | None,
    request_source: str | None,
    placement_source: str | None,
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
    mssql_settings = load_mssql_settings()
    retry_settings = load_retry_settings()
    plans_filter = PlansFilter(
        organization_refs=(ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT), date1=period.date1
    )
    requests_filter = RequestsFilter(date1=period.date1)

    with get_connection(mssql_settings, retry_settings) as conn:
        decision, _, _ = _resolve_as_of(
            conn, policy_opt=policy, as_of_opt=as_of_opt,
            error_hours=error_hours, warn_hours=warn_hours, period_end=None,
        )
        as_of = decision.as_of
        run_metadata = RunMetadata(period_params=period, as_of_decision=decision)
        logger.info(
            "Прогон %s начат (период: %s, as_of=%s, политика=%s)",
            run_metadata.run_id, period, as_of, decision.policy,
        )
        plans = extract_plans(conn, plans_filter, as_of)
        requests = extract_requests(conn, requests_filter, as_of)
        corrections = extract_corrections(conn, date0=period.date0, date1=period.date1, as_of=as_of)
        requests = apply_corrections(requests, corrections)
        reservation_keys = extract_reservation_keys(conn, as_of)
        requests = apply_reservations(requests, reservation_keys)
        request_balances = extract_request_balances(conn, as_of)
        plan_balances = extract_plan_balances(conn)
        contractor_channels = extract_contractor_channel_membership(conn)
        retail_departments = extract_retail_departments(conn)
        shish_warehouses = extract_shish_warehouses(conn)
        plan_turnovers = extract_plan_turnovers(conn, period.date1, period.date3, as_of)

        nomenclature_refs = {p.nomenclature_ref for p in plans} | {r.nomenclature_ref for r in requests}
        nomenclature = extract_nomenclature(conn, nomenclature_refs)

        plans_section = _reconcile_plans(conn, plans_filter, plans, as_of)
        requests_section = _reconcile_requests(conn, requests_filter, requests, as_of)

    unresolved_plan_warehouse = sum(1 for p in plans if p.warehouse_ref is None)
    unresolved_request_cw = count_unresolved([r.contractor_warehouse for r in requests])

    report = build_report(run_metadata, [plans_section, requests_section])

    click.echo(
        json.dumps(
            {
                "run_id": run_metadata.run_id,
                **run_metadata.as_of_dict(),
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
@_as_of_options
def build_report_cmd(
    date0: datetime, date1: datetime, date2: datetime, date3: datetime, today_: datetime | None,
    shipping_end1: datetime, shipping_end2: datetime, output_dir: str | None, golden_path: str,
    policy: str | None, as_of_opt: datetime | None, error_hours: float | None,
    warn_hours: float | None, request_source: str | None, placement_source: str | None,
) -> None:
    """Этап 2 + фича 003: #таб на единый as_of → агрегация → Excel → сверка с golden.

    Поток: снять свежесть → вычислить as_of → проверить доезд движений → собрать отчёт с отсечкой
    `AdmInserted <= as_of` → проверить инварианты баланса → повторно снять свежесть.
    Артефакты публикуются ТОЛЬКО если все проверки пройдены (принцип V).
    """
    from src.config.settings import load_report_output_dir
    from src.excel.writer import write_report_xlsx
    from src.reconcile.balance_terms import (
        fetch_balance_terms,
        fetch_published_terms,
        fetch_row_terms,
        invariant_is_defined,
    )
    from src.reconcile.cutoff_gate import assert_cutoff_order, formulas_for
    from src.reconcile.freshness_report import render_all
    from src.reconcile.invariants import (
        assert_block_identity,
        assert_published_identity,
        check_identity,
        row_diagnostics,
    )
    from src.reconcile.invariants import PublishedTerms
    from src.reconcile.launch_reconcile import reconcile_launch
    from src.reconcile.request_balances_check import check_request_balances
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
    req_source = load_request_balances_source(request_source)

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        decision, freshness_start, thresholds = _resolve_as_of(
            conn, policy_opt=policy, as_of_opt=as_of_opt,
            error_hours=error_hours, warn_hours=warn_hours, period_end=period.date3,
        )
        as_of = decision.as_of
        # В strict размещение берётся из ЭТАЛОННОГО регистра: вариант «из план-документов» смешивает
        # моменты (research §6), а в strict он не даёт выигрыша — as_of и так = утренний батч.
        # `--placement-source docs` позволяет получить сравнимое «до/после» на ОДНОМ as_of (FR-028):
        # без такой возможности вклад смены источника нельзя отделить от прироста данных.
        placement_from_docs = (
            placement_source == "docs"
            if placement_source is not None
            else (decision.policy == "latest" and PLAN_BALANCES_FROM_DOCS)
        )
        run_metadata = RunMetadata(period_params=period, as_of_decision=decision)
        logger.info(
            "build-report %s начат (период %s, as_of=%s, политика=%s, остатки из %s, размещение из %s)",
            run_metadata.run_id, period, as_of, decision.policy, req_source,
            "план-документов" if placement_from_docs else "регистра",
        )

        # Гейт «вычитаемое не строже уменьшаемого» (FR-035) — ДО тяжёлых запросов: если момент выбран
        # так, что отсечка режет вычитаемое, считать отчёт бессмысленно, он был бы завышен системно.
        watermarks = {f.table: f.watermark for f in freshness_start}
        assert_cutoff_order(
            formulas_for(placement_from_docs=placement_from_docs, request_source=req_source),
            as_of,
            watermarks,
        )

        propagation = propagation_check(conn, as_of)
        tab = build_tab(
            conn, period, as_of,
            placement_from_docs=placement_from_docs, request_source=req_source,
        )
        ctx = load_context(conn, tab)
        # Обязательная сверка REQ-3: доказывает (или опровергает) применимость движений как источника
        # остатков заявок. Результат печатается всегда — решение должно быть видно числами (принцип V).
        # Имя таблицы — константой реестра: с литералом опечатка дала бы `vintage = None`, и
        # обязательная сверка REQ-3 тихо не выполнилась бы (найдено на гейте verifier).
        itogi_vintage = next(
            (f.vintage for f in freshness_start if f.table == TABLE_REQUEST_BALANCES_TOTALS), None
        )
        req_check = check_request_balances(conn, itogi_vintage) if itogi_vintage else None
        if itogi_vintage is None:
            logger.warning(
                "СВЕРКА REQ-3 НЕ ВЫПОЛНЕНА: свежесть снимка %s неопределима (таблица пуста). "
                "Решение об источнике остатков заявок в этом прогоне числами не подтверждено",
                TABLE_REQUEST_BALANCES_TOTALS,
            )

        # Инвариант определён только для ЭТАЛОННОЙ конфигурации источников: независимые члены считаются
        # по снимку `.Итоги` + регистру размещений. При диагностических источниках (`moves`,
        # `itogi_plus_delta`, `--placement-source docs`) продуктивный путь считает другое население, и
        # падение говорило бы о выборе источника, а не о дефекте формулы (найдено на code-review).
        invariant_defined = invariant_is_defined(
            placement_from_docs=placement_from_docs, request_source=req_source
        )
        terms = None
        produced: dict[str, PublishedTerms] = {}
        published_terms: tuple[PublishedTerms, ...] = ()
        row_violations: tuple[InvariantViolation, ...] | None = None
        invariant_skip_reason = (
            None
            if invariant_defined
            else (
                "определён только для остатков itogi и размещения из регистра; выбрано: остатки="
                f"{req_source}, размещение="
                + ("план-документы" if placement_from_docs else "регистр")
            )
        )
        if not invariant_defined:
            logger.warning(
                "ИНВАРИАНТ БАЛАНСА НЕ ВЫПОЛНЕН: он определён только для остатков из itogi и размещения "
                "из регистра, а выбраны остатки=%s, размещение=%s. Результат годен для диагностики, "
                "но НЕ проверен тождеством (принцип V: молча пропускать проверку нельзя)",
                req_source, "план-документы" if placement_from_docs else "регистр",
            )
        else:
            terms = fetch_balance_terms(
                conn, period, as_of,
                placement_from_docs=placement_from_docs, request_source=req_source,
            )
            row_violations = row_diagnostics(fetch_row_terms(conn, as_of))
            # Блокирующий assert — только в strict. В latest члены читаются на разных моментах (отсечки
            # нет), поэтому падение было бы артефактом политики, а не дефектом чисел.
            if decision.policy == "strict":
                assert_block_identity([terms])
                # Публикуемое население (FR-037.2): сверяем то, что реально ушло в #таб, с независимым
                # пересчётом. Тождество на базе блока этого не покрывает — фильтр `Поле1 > 0` меняет
                # состав строк, а пользователь читает именно опубликованные числа.
                # Сверяем и суммы, и ЧИСЛО СТРОК: мутация фильтра `Поле1 > 0` → `>= 0` меняет состав
                # публикуемых строк втрое, не меняя сумм (найдено гейтом formula-verifier).
                produced = {
                    src: PublishedTerms(
                        source=src,
                        qty_pcs=sum((r.qty_pcs for r in tab if r.source == src), Decimal(0)),
                        rows=sum(1 for r in tab if r.source == src),
                    )
                    for src in ("Остатки", "ОстаткиНепр")
                }
                published_terms = fetch_published_terms(conn, period, as_of)
                assert_published_identity(produced, published_terms)
            elif check_identity(terms) is not None:
                logger.warning(
                    "Тождество баланса не сходится, но политика latest — это ожидаемо "
                    "(члены сняты на разных моментах); блокировка не применяется"
                )
        freshness_end = recheck(conn, freshness_start)

    run_metadata = RunMetadata(
        period_params=period, run_id=run_metadata.run_id, as_of_decision=decision,
        propagation=propagation, freshness_end=freshness_end, result_valid=True,
        invariant_checked=invariant_defined and decision.policy == "strict",
        invariant_skip_reason=(
            invariant_skip_reason
            if invariant_skip_reason is not None
            else ("политика latest: члены сняты на разных моментах" if decision.policy != "strict" else None)
        ),
    )
    agg = aggregate(tab, ctx)
    report_rows = build_report_rows(agg, ctx)

    out_dir = load_report_output_dir(output_dir)
    xlsx_path = write_report_xlsx(
        report_rows, out_dir, run_metadata.run_id, period.date1, run_metadata=run_metadata
    )
    recon = reconcile_launch(agg, golden_path)

    freshness_sections = render_all(
        decision, propagation, row_violations,
        error_hours=thresholds.error_hours, warn_hours=thresholds.warn_hours, result_valid=True,
        invariant_checked=run_metadata.invariant_checked,
        invariant_skip_reason=run_metadata.invariant_skip_reason,
    )
    click.echo(freshness_sections)
    if req_check is not None:
        click.echo("")
        click.echo(req_check.render())
    click.echo(
        json.dumps(
            {
                "run_id": run_metadata.run_id,
                "tab_rows": len(tab),
                "launch_rows": len(report_rows),
                "excel": xlsx_path,
                **run_metadata.as_of_dict(),
                "request_balances_check": (
                    {
                        "snapshot_vintage": req_check.snapshot_vintage.isoformat(),
                        "keys_itogi": req_check.keys_itogi,
                        "keys_moves": req_check.keys_moves,
                        "exact": req_check.exact,
                        "mismatched": req_check.mismatched,
                        "missing_in_moves": req_check.missing_in_moves,
                        "extra_in_moves": req_check.extra_in_moves,
                        "netto_ratio": round(req_check.netto_ratio, 4),
                        "moves_are_safe_source": req_check.moves_are_safe_source,
                    }
                    if req_check is not None
                    else None
                ),
                "balance_identity": (
                    {
                        "checked": False,
                        "reason": (
                            "инвариант определён только для остатков itogi и размещения из регистра; "
                            f"выбрано: остатки={req_source}, размещение="
                            + ("план-документы" if placement_from_docs else "регистр")
                        ),
                    }
                    if terms is None
                    else {
                        "checked": True,
                        "left": str(terms.left), "right": str(terms.right),
                        "delta": str(terms.left - terms.right),
                        "netto_from_production_sql": str(terms.netto),
                        "published": {
                            src: {
                                "produced_qty_pcs": str(produced[src].qty_pcs),
                                "produced_rows": produced[src].rows,
                                "independent_qty_pcs": str(
                                    next(
                                        (p.qty_pcs for p in published_terms if p.source == src),
                                        Decimal(0),
                                    )
                                ),
                                "independent_rows": next(
                                    (p.rows for p in published_terms if p.source == src), 0
                                ),
                            }
                            for src in ("Остатки", "ОстаткиНепр")
                            if src in produced
                        }
                        if produced
                        else None,
                    }
                ),
                "reconciliation": recon.as_dict(),
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )


@cli.command("freshness")
@_as_of_options
@click.option("--date3", type=click.DateTime(formats=["%Y-%m-%d"]), default=None,
              help="Правая граница периода для проверки FR-019 (необязательно)")
def freshness_cmd(
    policy: str | None, as_of_opt: datetime | None, error_hours: float | None,
    warn_hours: float | None, request_source: str | None, placement_source: str | None,
    date3: datetime | None,
) -> None:
    """Только замер свежести: as_of, свежесть каждого источника, доезд движений (без отчёта)."""
    from src.reconcile.freshness_report import render_all

    configure_logging()
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        decision, _, thresholds = _resolve_as_of(
            conn, policy_opt=policy, as_of_opt=as_of_opt,
            error_hours=error_hours, warn_hours=warn_hours,
            period_end=date3.date() if date3 else None,
        )
        propagation = propagation_check(conn, decision.as_of)
    click.echo(
        render_all(
            decision, propagation, None,  # построчная диагностика в этой команде не снимается
            error_hours=thresholds.error_hours, warn_hours=thresholds.warn_hours, result_valid=True,
            invariant_checked=False,
            invariant_skip_reason="команда freshness отчёт не считает — тождество проверять нечему",
        )
    )


@cli.command("classify-sources")
@click.option("--strict-classes/--report-only", "strict_classes", default=True,
              help="Падать при расхождении класса с реестром (по умолчанию) или только напечатать")
def classify_sources_cmd(strict_classes: bool) -> None:
    """Измерить класс загрузки каждого фактового источника и сверить с реестром (FR-033).

    Тяжёлые запросы (полное сканирование, до ~8 с на 26 млн строк), поэтому команда отдельная и в
    прод-прогон не входит: класс меняется при смене поведения загрузчика BI, а не каждый день.
    Место в приёмке — quickstart.md.
    """
    from src.db.source_classification import assert_classification, render, verify_registry

    configure_logging()
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        checks = verify_registry(conn)
    click.echo(render(checks))
    if strict_classes:
        assert_classification(checks)


def main() -> None:
    """Точка входа с маппингом ошибок прогона в коды возврата (quickstart.md)."""
    # UTF-8 на stdout принудительно: на Windows консоль по умолчанию cp1251, и печать отчёта с «Δ»
    # роняла прогон уже ПОСЛЕ успешного расчёта (UnicodeEncodeError) — обнаружено на замере «ДО».
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        cli.main(standalone_mode=False)
    except FinplanRunError as exc:
        logger.error("%s: %s", type(exc).__name__, exc)
        click.echo(f"ОШИБКА ({type(exc).__name__}): {exc}", err=True)
        raise SystemExit(exc.exit_code) from exc
    except click.ClickException as exc:
        # standalone_mode=False отключает собственную обработку click — возвращаем её, иначе
        # опечатка в аргументе давала бы трейсбек вместо человекочитаемого сообщения.
        exc.show()
        raise SystemExit(exc.exit_code) from exc
    except click.exceptions.Abort:
        click.echo("Прервано.", err=True)
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
