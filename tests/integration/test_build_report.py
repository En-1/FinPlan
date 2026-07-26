"""Интеграционный тест конвейера build-report против тестовой выборки БД (tasks T040).

Скипается без MSSQL_HOST (см. tests/conftest.py). Проверяет, что конвейер #таб → канал/Биром →
агрегация → отчёт → сверка отрабатывает и даёт непустой отчёт по запуску на периоде golden.
"""

from __future__ import annotations

from datetime import date

from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import get_connection
from src.models.run_metadata import PeriodParams
from src.reconcile.launch_reconcile import reconcile_launch
from src.transform.aggregate import aggregate
from src.transform.context import load_context
from src.transform.report import build_report
from src.transform.sources import build_tab

# Скип без БД — по пути tests/integration/ (см. tests/conftest.py); отдельный marker не нужен.
_PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 5, 1), date2=date(2026, 6, 1), date3=date(2026, 7, 1),
    today=date(2026, 7, 7), shipping_end1=date(2026, 4, 20), shipping_end2=date(2026, 9, 1),
)
_GOLDEN = "specs/002-otchet-po-zapusku/golden-master/golden_baseline.json"


def test_build_report_pipeline_produces_launch_rows() -> None:
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        tab = build_tab(conn, _PERIOD)
        ctx = load_context(conn, tab)
    agg = aggregate(tab, ctx)
    rows = build_report(agg, ctx)

    assert tab, "#таб не должен быть пустым на периоде golden"
    assert rows, "должны быть строки запуска (Биром=1)"
    assert all(r.birom == 1 for r in rows)


def test_build_report_reconciliation_matches_core_sources() -> None:
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        tab = build_tab(conn, _PERIOD)
        ctx = load_context(conn, tab)
    agg = aggregate(tab, ctx)
    recon = reconcile_launch(agg, _GOLDEN)

    by = {s.source: s for s in recon.sections}
    # Производимые источники сверены с golden (matched или diff_documented — зависит от дрейфа снимка,
    # т.к. golden — точка во времени, а БД живая). Точное совпадение демонстрируется на отсечке снимка
    # (B1 ФактПлан == 806 901, см. golden-master/README.md). Здесь важно: НИ ОДИН не not_covered.
    for src in ("ФактПлан", "ФактБрак", "ЗаяНеСогл", "ЗаяУтв", "ЗаяФакт", "Коррект"):
        assert by[src].status in ("matched", "diff_documented"), f"{src}: {by[src].comment}"
    # ФактПлан/ФактБрак — только дрейф снимка → относительное расхождение мало (< 5%).
    for src in ("ФактПлан", "ФактБрак"):
        assert abs(by[src].qty_pcs_report - by[src].qty_pcs_source) <= by[src].qty_pcs_source * 0.05
    # Известные BI-зазоры и не перенесённый Перезаказ — явно помечены (не молча).
    assert by["Остатки"].status == "diff_documented"
    assert by["ОстатокПланов"].status == "diff_documented"
    assert by["Перезаказ"].status == "not_covered"
    assert recon.overall_status == "partial_coverage"
