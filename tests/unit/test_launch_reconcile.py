"""Unit-тест сверки отчёта по запуску с golden — штуки+масса, канал, допуск, overall (tasks T030/T031)."""

from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal

from src.reconcile.launch_reconcile import reconcile_launch
from src.transform.aggregate import AggRow


def _agg(source: str, qty: int, channel: str = "Остатки ОСП", birom: int = 1) -> AggRow:
    return AggRow(
        channel=channel, analytic_group_ref=None, source=source, qty_pcs=Decimal(qty), qty=Decimal(qty),
        qty_fine=Decimal(0), birom=birom, reserve=Decimal(0), vid_dogovor_d="0", pole3=None, actuality_month=None,
        ruchnik=0, period=date(2026, 5, 1), plan_ref=None, cw_field3_ref=None, request_ref=None,
        auto_placement=None, auto_reservation=None, warehouse_sender_ref=None,
    )


def _golden(tmp_path, by_source: dict[str, tuple[int, float]], by_channel: dict[str, int] | None = None) -> str:
    p = tmp_path / "golden_baseline.json"
    p.write_text(
        json.dumps(
            {
                "by_source": {k: {"qty_pcs": v[0], "qty_mass": v[1]} for k, v in by_source.items()},
                "by_channel": {k: {"qty_pcs": v} for k, v in (by_channel or {}).items()},
            }
        ),
        encoding="utf-8",
    )
    return str(p)


def test_matched_only_when_exact(tmp_path) -> None:
    g = _golden(tmp_path, {"ФактПлан": (1000, 1000.0)}, {"Остатки ОСП": 1000})
    recon = reconcile_launch([_agg("ФактПлан", 1000)], g)
    assert recon.sources[0].status == "matched"
    assert recon.overall_status == "passed"
    assert recon.channels[0].channel == "Остатки ОСП" and recon.channels[0].status == "matched"


def test_mass_mismatch_is_diff_documented(tmp_path) -> None:
    # штуки совпадают, масса — нет (FR-013: сверяется И масса)
    g = _golden(tmp_path, {"ФактПлан": (1000, 2000.0)})
    recon = reconcile_launch([_agg("ФактПлан", 1000)], g)  # наша масса=1000 != 2000
    assert recon.sources[0].status == "diff_documented"


def test_pcs_mismatch_is_diff_documented(tmp_path) -> None:
    g = _golden(tmp_path, {"ЗаяУтв": (1000, 1000.0)})
    recon = reconcile_launch([_agg("ЗаяУтв", 1050)], g)
    assert recon.sources[0].status == "diff_documented"
    assert recon.overall_status == "passed_with_documented_diffs"


def test_perezakaz_not_covered(tmp_path) -> None:
    g = _golden(tmp_path, {"Перезаказ": (346, 1241.0), "ФактПлан": (1000, 1000.0)})
    recon = reconcile_launch([_agg("ФактПлан", 1000)], g)
    st = {s.source: s.status for s in recon.sources}
    assert st["Перезаказ"] == "not_covered"
    assert recon.overall_status == "partial_coverage"


def test_bi_residual_always_documented(tmp_path) -> None:
    g = _golden(tmp_path, {"Остатки": (100, 100.0)})
    recon = reconcile_launch([_agg("Остатки", 100)], g)  # даже при совпадении — BI-зазор
    assert recon.sources[0].status == "diff_documented"


def test_comment_required_for_non_matched(tmp_path) -> None:
    g = _golden(tmp_path, {"Перезаказ": (10, 10.0)})
    recon = reconcile_launch([], g)
    for s in recon.sources:
        if s.status != "matched":
            assert s.comment


def test_channel_none_is_visible_not_silently_dropped(tmp_path, caplog) -> None:
    """Г4 (окно 133, реестр «Сверка отчёта с golden» П9+П4): строки без канала — `None` ключей
    агрегата и строковое "None" (одно и то же «канал не задан») — не выбрасываются из сверки молча:
    сворачиваются в ВИДИМУЮ строку `(без канала)` со статусом `not_covered` (в golden им нет
    соответствия, поэтому не `diff_documented`). «Отсутствующая сторона = 0» (П4) обоснована
    конвенцией `reconcile_totals` и видна комментарием строки + счётчиком `односторонних строк`
    в логе сверки. Значения мер не меняются — меняется только видимость. Негатив: возврат
    к молчаливому `continue` (без видимой строки) или снятие счётчика из лога красит тест.
    """
    # отчёт: 8 шт без канала (5 с ключом None + 3 со строковым "None"); golden: канал есть, отчёт его не дал
    g = _golden(tmp_path, {"ФактПлан": (8, 8.0)}, {"Остатки ОСП": 1000})
    rows = [_agg("ФактПлан", 5, channel=None), _agg("ФактПлан", 3, channel="None")]

    with caplog.at_level(logging.INFO, logger="finplan"):
        recon = reconcile_launch(rows, g)

    visible = {c.channel: c for c in recon.channels}
    assert "(без канала)" in visible, "строки без канала снова выбрасываются из репорта молча"
    row = visible["(без канала)"]
    assert row.status == "not_covered"
    assert row.qty_pcs_report == 8 and row.qty_pcs_source == 0
    assert None not in visible and "None" not in visible, "сырые None-ключи не публикуются"
    # П4: канал golden без стороны отчёта — ноль приравнен с пометкой и счётчиком в логе сверки
    assert "сторона приравнена 0" in visible["Остатки ОСП"].comment
    assert "односторонних строк=1" in caplog.text, "счётчик односторонних строк исчез из лога сверки"
    assert "шт без канала=8" in caplog.text
