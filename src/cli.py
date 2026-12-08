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
from typing import Any, cast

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
    RESERVE_MATCH_MODES,
    STATUS_APPROVED,
    STATUS_NOT_APPROVED,
    SUPPLIER_KOSTROMA_CHAIN_FACTORY,
    SUPPLIER_TOPAZ_KOYUZ,
)
from src.config.source_registry import TABLE_REQUEST_BALANCES_TOTALS
from src.capture.model import Grain
from src.capture.service import CaptureRejected
from src.config.settings import (
    AsOfThresholds,
    load_as_of_policy,
    load_as_of_thresholds,
    load_mssql_settings,
    load_register_settings,
    load_request_balances_source,
    load_reserve_match,
    load_retry_settings,
)
from src.db.connection import fetch_all, get_connection
from src.db.cutoff import as_of_clause
from src.db.freshness import decide_as_of, propagation_check, recheck, snapshot
from src.extract.balances import extract_plan_balances, extract_request_balances
from src.extract.contractor_warehouse import count_unresolved
from src.extract.corrections import EMPTY_SERIES, apply_corrections, extract_corrections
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


def _log_null_sum_zeroed(section: str, row: Any) -> None:
    """А2 (окно 133, реестр «Сверка этапа 1»/П8): тихая замена NULL SUM источника на 0 получает
    счётчик (прецедент 121-А3 `zero_mass_rows`).

    Обоснование самой замены: агрегат источника сверки — SUM, на пустом множестве SQL даёт NULL;
    выгрузка на том же населении пуста тоже, поэтому честное сравнение — 0 против 0. Счётчик делает
    замену видимой: мера не исчезает из наблюдаемости молча (замер 116: 0 таких строк на моменте,
    значение мер окно не меняет).
    """
    replaced = int(row.qty_pcs is None) + int(row.qty is None)
    if replaced:
        logger.warning(
            "Сверка этапа 1 (%s): SUM источника NULL, заменено на 0 мер: %d", section, replaced
        )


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
      AND p.Номер > 10000 AND ном.ОсновнойМеталл = ? AND p.СостояниеПлана = ? AND pt.AdmDeleted IS NULL{cut}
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
    _log_null_sum_zeroed("plans", row)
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
    date0: date,
    as_of: datetime | None = None,
) -> ReconciliationSection:
    """Сверка раздела requests — тот же фильтр статусов, что выгрузка: IN (Утвержден,
    Не согласован) (резолв владельца 06.11, окно 136, волна 2; см. src/extract/requests.py).

    Окно 133, Г2 — прежнее известное ограничение (/speckit-review) закрыто: источник сверки видит
    то же население, что потребление расчёта, — корректировка ЗАМЕНЯЕТ количество строки заявки
    (specs/001 spec.md:134), а не суммируется и не игнорируется. Логика `#Коррект` продублирована
    в SQL НАМЕРЕННО, а не переиспользованием `apply_corrections`: сверка остаётся независимой
    проверкой, а не тавтологией. CTE `кор` повторяет отбор `extract/corrections.py` (окно 133, Г1:
    серия = пустой GUID, `зт.AdmDeleted IS NULL`/`кт.AdmDeleted IS NULL`; review 136, круг 1 —
    подз approved-only `з.Статус = ?`, ось корректировок B7), `COALESCE` — та же замена по выгрузке.
    """
    aggregate_query = """
    WITH кор AS (
        SELECT кт.Заявка AS request_ref, кт.Номенклатура AS nomenclature_ref,
               SUM(кт.КоличествоШт) AS qty_pcs, SUM(кт.Количество) AS qty
        FROM bigsoft5_bi_storage.dbo.[Документы.КорректировкаЗаявки.Товары] AS кт
        JOIN bigsoft5_bi_storage.dbo.[Документы.КорректировкаЗаявки] AS к ON к.Ссылка = кт.Ссылка
        JOIN (
            SELECT DISTINCT зт.Ссылка AS request_ref
            FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] AS зт
            JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] AS з ON з.Ссылка = зт.Ссылка
            JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS ном ON ном.Ссылка = зт.Номенклатура
            WHERE з.Статус = ? AND з.Дата > ? AND з.Проведен = 0x01
              AND (ном.ОсновнойПоставщик = ? OR ном.ОсновнойПоставщик = ?)
              AND з.ДатаУтверждения >= ? AND зт.AdmDeleted IS NULL{cut_qual}
        ) AS подз ON подз.request_ref = кт.Заявка
        WHERE к.Проведен = 0x01 AND кт.СерияНоменклатуры = ? AND к.Дата >= ?
          AND кт.AdmDeleted IS NULL{cut_main}
        GROUP BY кт.Заявка, кт.Номенклатура
    )
    SELECT COUNT(*) AS cnt,
           SUM(COALESCE(кор.qty_pcs, rt.КоличествоШт)) AS qty_pcs,
           SUM(COALESCE(кор.qty, rt.Количество)) AS qty
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка] AS r
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] AS rt ON rt.Ссылка = r.Ссылка
    LEFT JOIN кор ON кор.request_ref = r.Ссылка AND кор.nomenclature_ref = rt.Номенклатура
    WHERE r.Проведен = 0x01 AND r.Статус IN (?, ?) AND r.Дата >= ? AND rt.AdmDeleted IS NULL{cut}
    """
    row = fetch_all(
        conn,
        aggregate_query.format(
            cut_qual=as_of_clause(as_of, "зт", "з"),
            cut_main=as_of_clause(as_of, "кт", "к"),
            cut=as_of_clause(as_of, "r", "rt"),
        ),
        (
            STATUS_APPROVED,
            date0,
            SUPPLIER_TOPAZ_KOYUZ,
            SUPPLIER_KOSTROMA_CHAIN_FACTORY,
            requests_filter.date1,
            EMPTY_SERIES,
            requests_filter.date1,
            STATUS_APPROVED,
            STATUS_NOT_APPROVED,
            requests_filter.date1,
        ),
    )[0]
    _log_null_sum_zeroed("requests", row)
    return compare_section(
        section="requests",
        filter_description=(
            f"Статус=Утвержден + Не согласован (резолв 06.11), Дата>={requests_filter.date1}, "
            "корректировки заменяют количество (#Коррект)"
        ),
        row_count_extracted=len(extracted),
        row_count_source=row.cnt,
        qty_pcs_extracted=sum(r.qty_pcs for r in extracted),
        qty_pcs_source=float(row.qty_pcs or 0),
        qty_extracted=sum(r.qty for r in extracted),
        qty_source=float(row.qty or 0),
    )


def _as_of_options(f: Callable[..., None]) -> Callable[..., None]:
    """Общие опции момента данных (фича 003): политика, явный as_of, пороги устаревания.

    Про подсказку у `--as-of` (окно 105, `REQ-4`): прежняя формулировка обещала «воспроизводимый
    повторный прогон», и это было **неверно** — тот же `as_of` повторяет **состав** строк, а не их
    значения. У `Документы.План.Товары` значения переписываются без изменения любого `Adm*` (ось
    касания пуста у всех 44 389 823 строк, замер 2026-09-07), поэтому повторный прогон на том же
    моменте может дать другие числа. Воспроизводит прогон **захват** (`capture-verify`), а не эта
    опция; обещать обратное в подсказке CLI — самое дорогое место для такой ошибки, потому что
    читают её вместо документации.
    """
    f = click.option("--policy", "policy", type=click.Choice(["strict", "latest"]), default=None,
                     help="Политика согласованности: strict (по умолчанию) | latest (диагностика)")(f)
    f = click.option("--as-of", "as_of_opt", type=click.DateTime(
        formats=["%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"]), default=None,
        help="Явный момент данных: повторяет СОСТАВ строк, но не их значения — "
             "Документы.План.Товары переписывается без изменения Adm* (воспроизводит прогон захват, "
             "а не эта опция)")(f)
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


def _resolve_placement_source(placement_source: str | None, policy: str) -> bool:
    """Брать ли размещение из план-документов. Общий резолвинг для `build-report` и замера A/B.

    Вынесен после повторного `/speckit-review`: `reserve-match-ab` резолвил проще
    (`placement_source == "docs"`), и при `--policy latest` без явного флага замер считал бы Δ на
    ДРУГОМ населении, чем отчёт. FR-010 требует «обе ветки в одном прогоне» — значит и остальной
    контекст обязан совпадать.

    В strict источник — эталонный регистр: вариант «из план-документов» смешивает моменты
    (specs/003-*/research.md §6), а в strict выигрыша не даёт.
    """
    if placement_source is not None:
        return placement_source == "docs"
    return policy == "latest" and PLAN_BALANCES_FROM_DOCS


def _period_params(
    date0: datetime,
    date1: datetime,
    date2: datetime,
    date3: datetime,
    shipping_end1: datetime,
    shipping_end2: datetime,
    conn: pyodbc.Connection,
    today_: datetime | None = None,
) -> PeriodParams:
    """Единая сборка `PeriodParams`; `today` без флага — СЕРВЕРНЫЙ момент BI, не машины прогона.

    Правило — `specs/003-*/research.md:349`: ось времени прогона задаёт сервер BI (расписания CI идут
    в UTC, сервер живёт в UTC+3, машина прогона — в любой зоне); `date.today()` клиента на границе
    суток расходился бы с `as_of`, и метки периода уезжали классом дефекта окна 112. Явный `--today`
    сохраняет приоритет (окно 120, блок №5).
    """
    from src.db.freshness import server_now  # noqa: PLC0415 — по месту, как остальные импорты команд

    return PeriodParams(
        date0=date0.date(),
        date1=date1.date(),
        date2=date2.date(),
        date3=date3.date(),
        today=today_.date() if today_ is not None else server_now(conn).date(),
        shipping_end1=shipping_end1.date(),
        shipping_end2=shipping_end2.date(),
    )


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
    mssql_settings = load_mssql_settings()
    retry_settings = load_retry_settings()

    with get_connection(mssql_settings, retry_settings) as conn:
        period = _period_params(date0, date1, date2, date3, shipping_end1, shipping_end2, conn)
        plans_filter = PlansFilter(
            organization_refs=(ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT), date1=period.date1
        )
        requests_filter = RequestsFilter(date1=period.date1)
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
        requests_section = _reconcile_requests(conn, requests_filter, requests, period.date0, as_of)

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
@click.option("--reserve-match", "reserve_match",
              type=click.Choice(list(RESERVE_MATCH_MODES)), default=None,
              help="Сопоставление резерва в B6: ka (по умолчанию — ключ строки) | bridge "
                   "(ТОЛЬКО диагностика: воспроизводит известный дефект MIN ради замера «до/после» "
                   "на одном as_of; публикация отчёта в этом режиме запрещена — "
                   "см. specs/005-sopostavlenie-rezerva-b6/research.md)")
@_as_of_options
def build_report_cmd(
    date0: datetime, date1: datetime, date2: datetime, date3: datetime, today_: datetime | None,
    shipping_end1: datetime, shipping_end2: datetime, output_dir: str | None, golden_path: str,
    reserve_match: str | None,
    policy: str | None, as_of_opt: datetime | None, error_hours: float | None,
    warn_hours: float | None, request_source: str | None, placement_source: str | None,
) -> None:
    """Этап 2 + фича 003: #таб на единый as_of → агрегация → Excel → сверка с golden.

    Поток: снять свежесть → вычислить as_of → проверить доезд движений → собрать отчёт с отсечкой
    `AdmInserted <= as_of` → проверить инварианты баланса → повторно снять свежесть.
    Артефакты публикуются ТОЛЬКО если все проверки пройдены (принцип V).
    """
    from src.config.settings import load_report_output_dir
    from src.excel.operator_sheets_writer import write_operator_sheet_xlsx
    from src.excel.writer import write_report_xlsx
    from src.reconcile.balance_terms import (
        fetch_balance_terms,
        fetch_published_terms,
        fetch_row_terms,
        invariant_is_defined,
    )
    from src.reconcile.cutoff_gate import assert_cutoff_order, formulas_for
    from src.reconcile.freshness_report import render_all
    from src.reconcile.granularity_gate import assert_granularity_all_copies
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
    from src.transform.fineness import compute_fineness_observability
    from src.transform.operator_sheets import build_operator_sheet_rows
    from src.transform.report import build_report as build_report_rows
    from src.transform.sources import build_tab

    configure_logging()
    req_source = load_request_balances_source(request_source)
    # Ограждение диагностического режима (фича 005, FR-013): `bridge` воспроизводит ИЗВЕСТНЫЙ дефект
    # сопоставления резерва. Публиковать такой отчёт нельзя — иначе режим для замера «до/после»
    # незаметно превратится в путь выпуска. Отказ ДО подключения к БД: считать нечего.
    rez_match = load_reserve_match(reserve_match)
    if rez_match == "bridge":
        raise click.UsageError(
            "--reserve-match=bridge воспроизводит известный дефект сопоставления резерва и "
            "предназначен ТОЛЬКО для диагностического замера «до/после» на одном as_of. "
            "Публиковать отчёт в этом режиме запрещено (specs/005-*/spec.md, FR-013). "
            "Для замера используйте команду `finplan reserve-match-ab`."
        )

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        period = _period_params(
            date0, date1, date2, date3, shipping_end1, shipping_end2, conn, today_
        )
        decision, freshness_start, thresholds = _resolve_as_of(
            conn, policy_opt=policy, as_of_opt=as_of_opt,
            error_hours=error_hours, warn_hours=warn_hours, period_end=period.date3,
        )
        as_of = decision.as_of
        # В strict размещение берётся из ЭТАЛОННОГО регистра: вариант «из план-документов» смешивает
        # моменты (research §6), а в strict он не даёт выигрыша — as_of и так = утренний батч.
        # `--placement-source docs` позволяет получить сравнимое «до/после» на ОДНОМ as_of (FR-028):
        # без такой возможности вклад смены источника нельзя отделить от прироста данных.
        placement_from_docs = _resolve_placement_source(placement_source, decision.policy)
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

        # Структурный гейт гранулярности (фича 005, FR-006) — ДО тяжёлых запросов и до любых чисел.
        # Проверяет ТЕКСТ обеих копий логики сопоставления: ключ свёртки == ключ соединения, отсечка
        # на ключе свёртки, отсутствие произвольного представителя, объявленные предикаты на месте.
        # Сумм не считает — поэтому симметричная ошибка, которая сокращается в тождестве баланса,
        # здесь не сокращается (см. specs/005-*/contracts/granularity-gate.md).
        # Параметры прогона передаются насквозь: проверяться обязан ТОТ САМЫЙ текст, который
        # исполнится, а не его приближение с другой отсечкой и другим источником.
        assert_granularity_all_copies(
            as_of, placement_from_docs=placement_from_docs, request_source=req_source
        )

        propagation = propagation_check(conn, as_of)
        tab = build_tab(
            conn, period, as_of,
            placement_from_docs=placement_from_docs, request_source=req_source,
        )
        # `as_of` передаётся и здесь: иначе лукап даты окончания отгрузки работал бы отсечённым в
        # захвате и неотсечённым в отчёте, и при поломке инварианта «все `plan_ref` уже отсечены» отчёт
        # с захватом молча разошлись бы по виду плана (найдено на code-review).
        ctx = load_context(conn, tab, as_of)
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
            placement_from_docs=placement_from_docs, request_source=req_source,
            reserve_match=rez_match,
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

    # Окно 110 (Э1-Б): лист-источник + mass_fine_g — из ТОГО ЖЕ `agg`/`ctx`/`tab` этого прогона
    # (принцип IX: тот же as_of, не отдельный запрос). Отчёт этапа 2 (выше) не трогается — FR-014.
    operator_sheet_rows = build_operator_sheet_rows(agg, ctx, reporting_month=period.date3)
    operator_sheet_path = write_operator_sheet_xlsx(operator_sheet_rows, out_dir, run_metadata.run_id)
    fineness_obs = compute_fineness_observability(tab, ctx)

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
                "operator_sheet": {
                    "excel": operator_sheet_path,
                    "rows": len(operator_sheet_rows),
                    # FR-010: наблюдаемость fallback — строки/масса по подстановке ОТДЕЛЬНО от измеренных.
                    "fineness_fallback_rows": fineness_obs.fallback_rows,
                    "fineness_fallback_mass_g": str(fineness_obs.fallback_mass_g),
                    "fineness_measured_rows": fineness_obs.measured_rows,
                    "fineness_measured_mass_g": str(fineness_obs.measured_mass_g),
                },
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


@cli.command("reserve-match-ab")
@click.option("--date0", type=click.DateTime(formats=["%Y-%m-%d"]), default="2018-10-01")
@click.option("--date1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date3", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--today", "today_", type=click.DateTime(formats=["%Y-%m-%d"]), default=None)
@click.option("--shipping-end1", "shipping_end1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--shipping-end2", "shipping_end2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@_as_of_options
def reserve_match_ab_cmd(
    date0: datetime, date1: datetime, date2: datetime, date3: datetime, today_: datetime | None,
    shipping_end1: datetime, shipping_end2: datetime,
    policy: str | None, as_of_opt: datetime | None, error_hours: float | None,
    warn_hours: float | None, request_source: str | None, placement_source: str | None,
) -> None:
    """Замер «до/после» сопоставления резерва B6 — ОБА значения в ОДНОМ прогоне (фича 005, FR-010).

    Зачем отдельная команда, а не два прогона `build-report` в разные дни: BI переписывает значения
    фактовых строк **без изменения любого `Adm*`** («граница гарантии», конституция 1.3.0; измерено
    на `Документы.План.Товары`, замер 2026-09-07), поэтому сравнение через день измерило бы дрейф
    данных, а не эффект правки, и один и тот же `as_of` его от дрейфа не спасёт. Здесь обе ветки
    считаются на ОДНОМ `as_of`, внутри одного соединения.

    Ветка `bridge` воспроизводит известный дефект и НЕ публикует ничего: команда печатает JSON и не
    пишет ни Excel, ни БД.
    """
    from src.extract.sources.balances_src import fetch_balances

    configure_logging()
    req_source = load_request_balances_source(request_source)

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        period = _period_params(
            date0, date1, date2, date3, shipping_end1, shipping_end2, conn, today_
        )
        decision, _freshness, _thresholds = _resolve_as_of(
            conn, policy_opt=policy, as_of_opt=as_of_opt,
            error_hours=error_hours, warn_hours=warn_hours, period_end=period.date3,
        )
        as_of = decision.as_of
        # Тот же резолвинг, что в `build-report`: иначе при `--policy latest` замер считал бы Δ на
        # другом населении, чем отчёт, и «до/после» перестало бы отвечать на заданный вопрос.
        placement_from_docs = _resolve_placement_source(placement_source, decision.policy)
        logger.info("reserve-match-ab: замер на as_of=%s (обе ветки в одном прогоне)", as_of)

        def _totals(mode: str) -> dict[str, dict[str, str]]:
            rows = fetch_balances(
                conn, period, as_of, placement_from_docs=placement_from_docs,
                request_source=req_source, reserve_match=mode,
            )
            out: dict[str, dict[str, Decimal | int]] = {}
            for r in rows:
                acc = out.setdefault(r.source, {"qty_pcs": Decimal(0), "qty_mass": Decimal(0), "rows": 0})
                acc["qty_pcs"] += r.qty_pcs
                acc["qty_mass"] += r.qty
                acc["rows"] = int(acc["rows"]) + 1
            return {k: {n: str(v) for n, v in acc.items()} for k, acc in out.items()}

        before = _totals("bridge")   # «до» — воспроизведение дефекта
        after = _totals("ka")        # «после» — исправленное сопоставление

    sources = sorted(set(before) | set(after))
    delta = {
        s: {
            "qty_pcs": str(
                Decimal(after.get(s, {}).get("qty_pcs", "0"))
                - Decimal(before.get(s, {}).get("qty_pcs", "0"))
            ),
            "qty_mass": str(
                Decimal(after.get(s, {}).get("qty_mass", "0"))
                - Decimal(before.get(s, {}).get("qty_mass", "0"))
            ),
            "rows": int(after.get(s, {}).get("rows", 0)) - int(before.get(s, {}).get("rows", 0)),
        }
        for s in sources
    }
    click.echo(
        json.dumps(
            {
                "as_of": as_of.isoformat() if as_of else None,
                "policy": decision.policy,
                "request_source": req_source,
                "placement": "docs" if placement_from_docs else "register",
                "published": {"before_bridge": before, "after_ka": after, "delta": delta},
                "note": (
                    "Обе ветки посчитаны в одном прогоне на одном as_of. `before_bridge` "
                    "воспроизводит известный дефект сопоставления и публикации не подлежит."
                ),
            },
            ensure_ascii=False, indent=2, default=str,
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


def _capture_options(f: Callable[..., None]) -> Callable[..., None]:
    """Опции захвата: гранулярность, параметры пробы стабильности, каталог версий."""
    f = click.option("--grain", type=click.Choice(["summary", "detail", "balances"]), default="summary",
                     help="Гранулярность захвата: summary (ежедневно) | detail (еженедельно)")(f)
    f = click.option("--capture-dir", "capture_dir", default=None,
                     help="Каталог версий захвата (иначе FINPLAN_CAPTURE_DIR)")(f)
    f = click.option("--probe-interval", "probe_interval", type=float, default=None,
                     help="Интервал между пробами стабильности, с (по умолчанию 60)")(f)
    f = click.option("--probe-attempts", "probe_attempts", type=int, default=None,
                     help="Число проб стабильности (по умолчанию 10)")(f)
    f = click.option("--probe-deadline", "probe_deadline", type=float, default=None,
                     help="Предел ожидания завершения батча, мин (по умолчанию 45)")(f)
    f = click.option("--readiness", "readiness_path", default=None,
                     help="Готовый вердикт readiness (файл-бандл поезда): пробы/скан свежести НЕ "
                          "выполняются, as_of фиксирован бандлом; устаревший бандл — осознанный "
                          "повтор старого среза, не «почти свежий» прогон")(f)
    return f


@cli.command("capture")
@click.option("--date0", type=click.DateTime(formats=["%Y-%m-%d"]), default="2018-10-01")
@click.option("--date1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date3", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--today", "today_", type=click.DateTime(formats=["%Y-%m-%d"]), default=None)
@click.option("--shipping-end1", "shipping_end1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--shipping-end2", "shipping_end2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--publish", is_flag=True, default=False,
              help="После локального сохранения опубликовать версию через сервис fin-plan "
                   "(нужны FINPLAN_SERVICE_*)")
@_capture_options
def capture_cmd(
    date0: datetime, date1: datetime, date2: datetime, date3: datetime, today_: datetime | None,
    shipping_end1: datetime, shipping_end2: datetime, grain: str, capture_dir: str | None,
    probe_interval: float | None, probe_attempts: int | None, probe_deadline: float | None,
    publish: bool, readiness_path: str | None,
) -> None:
    """Этап 2.5: захват входных данных отчёта в версию регистра выборки.

    Поток: три проверки завершённости синхронизации BI → единый `as_of` → чтение восьми источников с
    отсечкой по оси создания → свёртка в заданную гранулярность → проверка кодов групп и инвариантов
    → атомарное сохранение версии.

    Коды возврата: 0 — версия принята · 17 — готовность BI не подтверждена (версия не создана,
    предыдущая цела) · 18 — состав захвата недопустим · 11/12 — свежесть/давность (фича 003).
    С `--readiness <бандл>` готовность принимается из файла поезда без повторных проб: `as_of`
    фиксирован бандлом (М2, specs/009-*/contracts/cli-readiness-bundle.md).
    """
    from src.capture.analytic_groups import load_register_groups
    from src.capture.publisher import CapturePublisher
    from src.capture.service import (
        build_capture,
        capture_passport,
        publish_local,
        resolve_readiness,
    )
    from src.capture.store import LocalCaptureStore
    from src.capture.validate import CaptureValidationError, rejection_summary
    from src.config.settings import (
        load_capture_dir,
        load_capture_probe_settings,
        load_publisher_settings,
    )
    from src.reconcile.cutoff_gate import assert_cutoff_order, formulas_for
    from src.reconcile.granularity_gate import assert_granularity_all_copies
    from src.transform.sources import build_tab

    configure_logging()
    probe_settings = load_capture_probe_settings(probe_interval, probe_attempts, probe_deadline)
    thresholds = load_as_of_thresholds(None, None)
    store = LocalCaptureStore(load_capture_dir(capture_dir))
    req_source = load_request_balances_source(None)

    # Настройки публикации читаются ДО чтения BI — тем же правилом, что и справочник групп ниже: без
    # `FINPLAN_SERVICE_*` прогон обязан упасть сразу, а не после нескольких минут ожидания батча и
    # сборки захвата, когда публиковать уже нечем (найдено на code-review).
    publisher_settings = load_publisher_settings() if publish else None

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        period = _period_params(
            date0, date1, date2, date3, shipping_end1, shipping_end2, conn, today_
        )
        readiness, decision, freshness = resolve_readiness(
            conn, probe_settings, thresholds, readiness_path, period_end=period.date3
        )
        if readiness.overall == "failed":
            previous = store.latest(cast(Grain, grain))
            logger.error(
                "Захват не выполнен. Действующая версия: %s",
                f"as_of={previous.as_of}" if previous else "отсутствует",
            )
            raise CaptureRejected(readiness)

        logger.info(
            "capture начат: grain=%s, as_of=%s (%s), период %s",
            grain, decision.as_of, decision.source, period,
        )

        # Гейт «вычитаемое не отсечено строже уменьшаемого» (FR-035, конституция IX) — ДО тяжёлых
        # запросов и на ТОМ ЖЕ месте, что в `build-report`. После этапа 2.5 отчёт строится из захвата,
        # поэтому без этого вызова гейт, введённый ради дефекта «+1 371 шт по B6», перестал бы стоять на
        # действующем пути данных: версия вышла бы систематически завышенной — и объявленной неизменяемой
        # (найдено на code-review).
        watermarks = {f.table: f.watermark for f in freshness}
        assert_cutoff_order(
            formulas_for(placement_from_docs=False, request_source=req_source),
            decision.as_of,
            watermarks,
        )

        # Структурный гейт гранулярности — на ТОМ ЖЕ месте, что в `build-report` (фича 005, FR-005):
        # захват фиксирует те же числа B6, и если бы гейт стоял только в отчёте, версия могла бы стать
        # неизменяемой с неверным сопоставлением резерва — ровно тот сценарий, ради которого гейт
        # отсечки уже продублирован здесь.
        assert_granularity_all_copies(
            decision.as_of, placement_from_docs=False, request_source=req_source
        )

        # Справочник групп читается ДО чтения BI: без `FINPLAN_REGISTER_*` прогон обязан упасть сразу,
        # а не после нескольких минут чтения источников (найдено на code-review).
        with get_connection(load_register_settings(), load_retry_settings()) as register_conn:
            register_groups = load_register_groups(register_conn)

        tab = build_tab(
            conn, period, decision.as_of, placement_from_docs=False, request_source=req_source
        )
        # Отказ инварианта — ЕДИНСТВЕННЫЙ исход, при котором прогон завершается, не напечатав ни
        # строки паспорта: версия не создаётся, `publish_local` ниже не выполняется. Без сводки
        # снаружи виден только код возврата 18 и строка в `stderr` — то есть «ошибка», а не «сорвался
        # INV-9». Для INV-9 это принципиально: он срабатывает по качеству мастер-данных 1С, не по
        # нашему дефекту, поэтому отказ приходит без предупреждения и незамеченным означает
        # незамеченный пропуск ЦЕЛОГО прогона (окно 103, REQ-6). Исключение ПЕРЕподнимается: код
        # возврата, лог и отказ от публикации остаются ровно теми же — добавлена только видимость.
        try:
            result = build_capture(
                conn, register_groups, tab, cast(Grain, grain), decision, freshness, thresholds,
                readiness, applied_as_of=decision.as_of,
            )
        except CaptureValidationError as exc:
            click.echo(json.dumps(rejection_summary(exc), ensure_ascii=False, indent=2))
            raise

    meta = publish_local(store, result)

    def report(published: dict[str, object] | None) -> None:
        """Напечатать паспорт локально сохранённой версии.

        Вызывается и при неудачной публикации: оператору для разбора `409` нужен прежде всего
        **отпечаток** нашей версии, и терять его вместе с отказом публикации значило бы отнять
        единственное, с чем можно прийти к владельцу данных (найдено на code-review).
        """
        click.echo(
            json.dumps(capture_passport(meta, published), ensure_ascii=False, indent=2)
        )

    # Публикация — ПОСЛЕ локального сохранения и отдельным шагом: локальный архив остаётся, даже если
    # сервис недоступен, поэтому неудача публикации не уничтожает уже собранный захват (FR-021).
    if publisher_settings is None:
        report(None)
        return

    try:
        with CapturePublisher(publisher_settings) as publisher:
            outcome = publisher.publish(meta, result.rows)
    except FinplanRunError as exc:
        report({"error": f"{type(exc).__name__}: {exc}"})
        raise
    logger.info(
        "Версия опубликована: capture_id=%d, %s", outcome.capture_id, outcome.status_word
    )
    report(
        {
            "capture_id": outcome.capture_id,
            "created": outcome.created,
            "unknown_group_codes": list(outcome.unknown_group_codes),
        }
    )


@cli.command("capture-balances")
@click.option("--publish", is_flag=True, default=False,
              help="После локального сохранения опубликовать версию через сервис fin-plan "
                   "(нужны FINPLAN_SERVICE_*)")
@_capture_options
def capture_balances_cmd(
    grain: str, capture_dir: str | None,
    probe_interval: float | None, probe_attempts: int | None, probe_deadline: float | None,
    publish: bool, readiness_path: str | None,
) -> None:
    """Этап 4, домен 1 (фича 007): захват товарных остатков в grain `balances`.

    Поток симметричен `capture`: три проверки завершённости → единый `as_of` (правило 12) →
    чтение товарных секций единого запроса остатков → свёртка по `balances_key` → INV-B →
    атомарное сохранение. Периодов окон месяца НЕТ (derive_period не используется), гейты
    отсечки/гранулярности ЗЗ-формул не применяются — у домена нет формул B6/B9.

    `--grain` игнорируется (команда всегда работает с `balances`): опция наследуется от общих
    capture-опций ради единого набора флагов поезда.

    Коды возврата: те же, что у `capture` (17 — готовность, 18 — инварианты).
    С `--readiness <бандл>` готовность принимается из файла поезда без повторных проб: `as_of`
    фиксирован бандлом (М2, specs/009-*/contracts/cli-readiness-bundle.md).
    """
    from src.capture.publisher import CapturePublisher
    from src.capture.service import (
        build_balances_capture,
        capture_passport,
        publish_local,
        resolve_readiness,
    )
    from src.capture.store import LocalCaptureStore
    from src.capture.validate import CaptureValidationError, rejection_summary
    from src.config.settings import (
        load_capture_dir,
        load_capture_probe_settings,
        load_publisher_settings,
    )
    from src.extract.sources.goods_balances_src import fetch_goods_balances

    configure_logging()
    probe_settings = load_capture_probe_settings(probe_interval, probe_attempts, probe_deadline)
    thresholds = load_as_of_thresholds(None, None)
    store = LocalCaptureStore(load_capture_dir(capture_dir))
    publisher_settings = load_publisher_settings() if publish else None

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        readiness, decision, freshness = resolve_readiness(
            conn, probe_settings, thresholds, readiness_path, period_end=None
        )
        if readiness.overall == "failed":
            previous = store.latest("balances")
            logger.error(
                "Захват остатков не выполнен. Действующая версия: %s",
                f"as_of={previous.as_of}" if previous else "отсутствует",
            )
            raise CaptureRejected(readiness)

        logger.info("capture-balances начат: as_of=%s (%s)", decision.as_of, decision.source)
        tab_goods = fetch_goods_balances(conn)
        try:
            result = build_balances_capture(
                conn, tab_goods, decision, freshness, thresholds, readiness,
                applied_as_of=decision.as_of,
            )
        except CaptureValidationError as exc:
            click.echo(json.dumps(rejection_summary(exc), ensure_ascii=False, indent=2))
            raise

    meta = publish_local(store, result)

    def report(published: dict[str, object] | None) -> None:
        click.echo(json.dumps(capture_passport(meta, published), ensure_ascii=False, indent=2))

    if publisher_settings is None:
        report(None)
        return

    try:
        with CapturePublisher(publisher_settings) as publisher:
            outcome = publisher.publish(meta, result.rows)
    except FinplanRunError as exc:
        report({"error": f"{type(exc).__name__}: {exc}"})
        raise
    logger.info("Версия balances опубликована: capture_id=%d, %s",
                outcome.capture_id, outcome.status_word)
    report(
        {
            "capture_id": outcome.capture_id,
            "created": outcome.created,
            "unknown_group_codes": list(outcome.unknown_group_codes),
        }
    )


@cli.command("capture-sales")
@click.option("--publish", is_flag=True, default=False,
              help="После локального сохранения опубликовать версию через сервис fin-plan "
                   "(нужны FINPLAN_SERVICE_*)")
@click.option("--sample-org", "sample_org", default=None,
              help="Sample-срез литералом организации Е-ком (белый список трёх имён запроса) — "
                   "быстрые прогоны окна; полный прогон на verify обязателен")
@_capture_options
def capture_sales_cmd(
    grain: str, capture_dir: str | None,
    probe_interval: float | None, probe_attempts: int | None, probe_deadline: float | None,
    publish: bool, readiness_path: str | None, sample_org: str | None,
) -> None:
    """Этап 4, домен 2 (фича 008): захват факта продаж в grain `sales`.

    Поток симметричен `capture-balances`: три проверки завершённости → единый `as_of`
    (правило 12) → окно периода выгрузки от дня прогона (`[1-е прошлого, 1-е следующего)`,
    FR-002) → 4 ветки запроса 1С одним батчем → свёртка по `sales_key` → INV-S → атомарное
    сохранение. Периодов окон месяца ЗЕТ нет; гейты отсечки/гранулярности ЗЗ-формул не
    применяются.

    `--grain` игнорируется (команда всегда работает с `sales`): опция наследуется от общих
    capture-опций ради единого набора флагов поезда.

    Коды возврата: те же, что у `capture` (17 — готовность, 18 — инварианты).
    С `--readiness <бандл>` готовность принимается из файла поезда без повторных проб: `as_of`
    фиксирован бандлом (М2, specs/009-*/contracts/cli-readiness-bundle.md).
    """
    from src.capture.publisher import CapturePublisher
    from src.capture.service import (
        build_sales_capture,
        capture_passport,
        publish_local,
        resolve_readiness,
    )
    from src.capture.store import LocalCaptureStore
    from src.capture.validate import CaptureValidationError, rejection_summary
    from src.config.settings import (
        load_capture_dir,
        load_capture_probe_settings,
        load_publisher_settings,
    )
    from src.extract.sources.sales_src import fetch_sales_rows, sales_window

    configure_logging()
    probe_settings = load_capture_probe_settings(probe_interval, probe_attempts, probe_deadline)
    thresholds = load_as_of_thresholds(None, None)
    store = LocalCaptureStore(load_capture_dir(capture_dir))
    publisher_settings = load_publisher_settings() if publish else None

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        readiness, decision, freshness = resolve_readiness(
            conn, probe_settings, thresholds, readiness_path, period_end=None
        )
        if readiness.overall == "failed":
            previous = store.latest("sales")
            logger.error(
                "Захват продаж не выполнен. Действующая версия: %s",
                f"as_of={previous.as_of}" if previous else "отсутствует",
            )
            raise CaptureRejected(readiness)

        per_from, per_to = sales_window()
        logger.info(
            "capture-sales начат: as_of=%s (%s), окно периода [%s; %s), sample=%s",
            decision.as_of, decision.source, per_from, per_to, sample_org or "нет",
        )
        tab_sales = fetch_sales_rows(conn, per_from, per_to, sample_org=sample_org)
        try:
            result = build_sales_capture(
                conn, tab_sales, (per_from, per_to), decision, freshness, thresholds,
                readiness, applied_as_of=decision.as_of,
            )
        except CaptureValidationError as exc:
            click.echo(json.dumps(rejection_summary(exc), ensure_ascii=False, indent=2))
            raise

    meta = publish_local(store, result)

    def report(published: dict[str, object] | None) -> None:
        click.echo(json.dumps(capture_passport(meta, published), ensure_ascii=False, indent=2))

    if publisher_settings is None:
        report(None)
        return

    try:
        with CapturePublisher(publisher_settings) as publisher:
            outcome = publisher.publish(meta, result.rows)
    except FinplanRunError as exc:
        report({"error": f"{type(exc).__name__}: {exc}"})
        raise
    logger.info("Версия sales опубликована: capture_id=%d, %s",
                outcome.capture_id, outcome.status_word)
    report(
        {
            "capture_id": outcome.capture_id,
            "created": outcome.created,
            "unknown_group_codes": list(outcome.unknown_group_codes),
        }
    )


@cli.command("capture-list")
@click.option("--grain", type=click.Choice(["summary", "detail", "balances"]), default=None,
              help="Показать версии только этой гранулярности")
@click.option("--capture-dir", "capture_dir", default=None)
def capture_list_cmd(grain: str | None, capture_dir: str | None) -> None:
    """Список принятых версий захвата (новые первыми)."""
    from src.capture.store import LocalCaptureStore
    from src.config.settings import load_capture_dir

    configure_logging()
    store = LocalCaptureStore(load_capture_dir(capture_dir))
    versions = store.versions(cast("Grain | None", grain))
    click.echo(
        json.dumps(
            [
                {
                    "as_of": m.as_of.isoformat(),
                    "grain": m.grain,
                    "row_count": m.row_count,
                    "fingerprint": m.fingerprint[:12],
                    "capture_id": m.capture_id,
                    "created_at": m.created_at.isoformat(),
                }
                for m in versions
            ],
            ensure_ascii=False,
            indent=2,
        )
    )


def _resolve_capture(store: object, selector: str) -> object:
    """Выбрать версию по селектору: `latest` | `latest:summary` | `latest:detail` | `<capture_id>`.

    Разделение «последняя» и «последняя заданной гранулярности» обязательно (контракт §8): в недельный
    день потребитель, которому нужна лёгкая `summary`, иначе получил бы `detail` на сотни тысяч строк.
    """
    from src.models.errors import FreshnessError

    versions = store.versions()  # type: ignore[attr-defined]
    if selector.startswith("latest"):
        _, _, grain = selector.partition(":")
        chosen = store.latest(cast("Grain | None", grain or None))  # type: ignore[attr-defined]
        if chosen is None:
            raise FreshnessError(
                f"нет принятых версий захвата ({selector}) — сначала выполните `capture`"
            )
        return chosen
    for meta in versions:
        # `capture_id is None` у локальных версий: без этой проверки селектор «None» совпал бы с первой
        # же неопубликованной версией.
        if meta.capture_id is not None and str(meta.capture_id) == selector:
            return meta
    raise FreshnessError(f"версия захвата {selector!r} не найдена")


@cli.command("capture-prune")
@click.option("--capture-dir", "capture_dir", default=None)
@click.option("--pinned", "pinned", multiple=True,
              help="Ключи закреплённых версий: capture_id ИЛИ отпечаток (префикс от 8 символов). "
                   "У локальных версий capture_id нет, поэтому отпечаток — единственный рабочий ключ")
@click.option("--apply/--dry-run", "apply_", default=False,
              help="По умолчанию только показать план удаления")
def capture_prune_cmd(capture_dir: str | None, pinned: tuple[str, ...], apply_: bool) -> None:
    """Применить ретенцию к локальному хранилищу: 60 сводных / 6 детальных, раздельно (FR-029).

    Удаляются **строки** версии; метаданные и контрольные суммы остаются со статусом `pruned`
    (FR-030): записанный оперативный план ссылается на версию, и ответ «на каких входах он посчитан»
    обязан пережить ретенцию.

    По умолчанию — **сухой прогон**: удаление необратимо, и решение о нём принимает человек.
    В БД ретенцию исполняет владелец записи (сервис) — у задания нет прав на удаление.
    """
    from src.capture.retention import DEFAULT_LIMITS, plan_retention
    from src.capture.store import LocalCaptureStore
    from src.config.settings import load_capture_dir

    configure_logging()
    store = LocalCaptureStore(load_capture_dir(capture_dir))
    # Ретенция смотрит на ВСЕ версии, включая уже усечённые: иначе `pruned`-версия не занимала бы
    # места в лимите и следующая ретенция усекала бы ещё одну живую сверх нормы.
    plan = plan_retention(store.audit_versions(), pinned=set(pinned))

    removed: list[str] = []
    if apply_:
        for meta in plan.expired:
            if store.prune_rows(meta):
                removed.append(f"{meta.as_of.isoformat()} ({meta.grain})")

    click.echo(
        json.dumps(
            {
                "limits": DEFAULT_LIMITS,
                "mode": "apply" if apply_ else "dry-run",
                "expired": [
                    {"as_of": m.as_of.isoformat(), "grain": m.grain, "capture_id": m.capture_id}
                    for m in plan.expired
                ],
                "kept_pinned": [
                    {"as_of": m.as_of.isoformat(), "capture_id": m.capture_id}
                    for m in plan.kept_pinned
                ],
                "rows_pruned": removed,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@cli.command("report-from-capture")
@click.option("--from-capture", "selector", default="latest",
              help="Версия: latest | latest:summary | latest:detail | <capture_id>")
@click.option("--capture-dir", "capture_dir", default=None)
@click.option("--golden", "golden_path",
              default="specs/002-otchet-po-zapusku/golden-master/golden_baseline.json")
def report_from_capture_cmd(selector: str, capture_dir: str | None, golden_path: str) -> None:
    """Сводные данные отчёта и сверка — **из регистра**, без обращения к живой BI (FR-027, FR-031).

    Отчёт объявляет `as_of` **той версии**, из которой построен, — в том числе вчерашний, если
    сегодняшний захват не состоялся (FR-022). Это не оговорка в примечании: момент данных обязан быть
    объявлен фактический, иначе читатель примет вчерашние остатки за сегодняшние.

    **Ограничение, названное сознательно:** лист «Запуск» в прежнем виде отсюда не строится — в
    регистре нет `Резерв`, `Ручник`, `Поле3` (контракт §4.2.1). Строятся сводные данные отчёта и
    сверка; полный сырьевой лист остаётся у живого пути (`build-report`).
    """
    from src.capture.store import LocalCaptureStore
    from src.config.settings import load_capture_dir
    from src.reconcile.launch_reconcile import reconcile_capture
    from src.transform.report_from_capture import build_pivot, to_summary_rows

    configure_logging()
    store = LocalCaptureStore(load_capture_dir(capture_dir))
    meta = cast(Any, _resolve_capture(store, selector))
    rows = store.rows(meta)
    summary = to_summary_rows(rows, meta.grain)
    pivot = build_pivot(rows, meta.grain)
    recon = reconcile_capture(summary, golden_path)

    age_days = (datetime.now().date() - meta.as_of.date()).days
    if age_days >= 1:
        logger.warning(
            "Отчёт построен на захвате %d-дневной давности (as_of=%s) — сегодняшний захват не состоялся",
            age_days, meta.as_of,
        )

    click.echo(
        json.dumps(
            {
                "declared_as_of": meta.as_of.isoformat(),
                "as_of_age_days": age_days,
                "capture_id": meta.capture_id,
                "capture_fingerprint": meta.fingerprint,
                "grain": meta.grain,
                "pivot_rows": len(pivot),
                "reconciliation": recon.as_dict(),
                "limitation": (
                    "лист «Запуск» из регистра не воспроизводится: нет Резерв/Ручник/Поле3 "
                    "(контракт §4.2.1)"
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@cli.command("capture-verify")
@click.option("--capture", "selector", default="latest",
              help="Версия: latest | latest:summary | latest:detail | <capture_id>")
@click.option("--capture-dir", "capture_dir", default=None)
@click.option("--date0", type=click.DateTime(formats=["%Y-%m-%d"]), default="2018-10-01")
@click.option("--date1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--date3", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--today", "today_", type=click.DateTime(formats=["%Y-%m-%d"]), default=None)
@click.option("--shipping-end1", "shipping_end1", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
@click.option("--shipping-end2", "shipping_end2", type=click.DateTime(formats=["%Y-%m-%d"]), required=True)
def capture_verify_cmd(
    selector: str, capture_dir: str | None, date0: datetime, date1: datetime, date2: datetime,
    date3: datetime, today_: datetime | None, shipping_end1: datetime, shipping_end2: datetime,
) -> None:
    """Приёмочная проверка SC-001: отчёт из захвата == отчёт из живой BI на том же `as_of`.

    Живая сторона читается с `as_of` **версии**, а не «сейчас»: сравнение на разных моментах измеряло
    бы прирост данных, а не корректность захвата (тот же урок, что и с golden от 24.07).

    **Запускать сразу после захвата.** Отсечка выравнивает **состав** строк, но не значения: BI
    переписывает ресурсы фактовых строк, не меняя ни один `Adm*` (конституция 1.3.0; измерено на
    `Документы.План.Товары`, замер 2026-09-07 — ось касания пуста у всех 44 389 823 строк). Замер
    2026-08-14 гейтом `formula-verifier`: через 4 часа после сборки та же выборка на том же `as_of`
    дала +0,056 % штук по `ФактБрак` при полностью совпавшем составе ключей. Поэтому расхождение в
    поздней проверке означает дрейф источника, а не дефект захвата — и именно ради этого предела
    существует сам регистр.
    """
    from src.capture.analytic_groups import load_bi_groups
    from src.capture.grains import fold
    from src.capture.store import LocalCaptureStore
    from src.config.settings import load_capture_dir
    from src.models.errors import InvariantError
    from src.transform.context import load_context
    from src.transform.report_from_capture import build_pivot, compare_pivots
    from src.transform.sources import build_tab

    configure_logging()
    store = LocalCaptureStore(load_capture_dir(capture_dir))
    meta = cast(Any, _resolve_capture(store, selector))
    captured_rows = store.rows(meta)

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        period = _period_params(
            date0, date1, date2, date3, shipping_end1, shipping_end2, conn, today_
        )
        tab = build_tab(
            conn, period, meta.as_of, placement_from_docs=False,
            request_source=load_request_balances_source(None),
        )
        ctx = load_context(conn, tab, meta.as_of)
        groups = load_bi_groups(conn, {r.analytic_group_ref for r in tab if r.analytic_group_ref})
        live_rows = fold(tab, ctx, groups, meta.grain).rows

    from_capture = build_pivot(captured_rows, meta.grain)
    from_live = build_pivot(live_rows, meta.grain)
    diffs = compare_pivots(from_capture, from_live)

    click.echo(
        json.dumps(
            {
                "as_of": meta.as_of.isoformat(),
                "grain": meta.grain,
                "rows_from_capture": len(from_capture),
                "rows_from_live": len(from_live),
                "diff_count": len(diffs),
                "diffs": [str(d) for d in diffs[:20]],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if diffs:
        raise InvariantError(
            f"отчёт из захвата не совпал с отчётом из живой BI на том же as_of: расхождений "
            f"{len(diffs)} (SC-001 — блокирующий дефект)"
        )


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
