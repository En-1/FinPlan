"""Свёртка захвата: те же суммы, что у отчёта; состав по гранулярностям — FR-009, FR-012, SC-005.

Главная проверка здесь — **равенство сумм со свёрткой отчёта**. Именно на нём стоит SC-001: если бы
захват считал своё население, приёмочное «регистр == живая BI» пришлось бы доказывать заново для
каждой правки любой из двух реализаций.
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

from src.capture.analytic_groups import AnalyticGroup
import pytest

from src.capture.grains import by_source, fold, sort_canonically, totals
from src.capture.model import CAPTURE_SOURCES, EMPTY_GROUP_CODE
from src.capture.model import EMPTY_REF
from src.extract.contractor_warehouse_attrs import KsAttr
from src.models.tab_row import TabRow
from src.transform.aggregate import aggregate
from src.transform.channel import BUSINESS_RETAIL
from src.transform.context import TransformContext

GROUP_REF = b"\x11" * 16
NOM_REF = b"\x22" * 16
REQ_REF = b"\x33" * 16
PLAN_REF = b"\x44" * 16
CW_REF = b"\x55" * 16

GROUPS = {GROUP_REF: AnalyticGroup(code="00002", name="Массовка")}

# КС с розничным направлением бизнеса: канал «Розница» без авторезерва даёт заявочной
# строке `use_flag = 1` (ветка 3 `compute_birom`) — иначе `ЗаяФакт` вылетал бы из `summary`
# гашением `use_flag`, и тест состава проверял бы не состав, а признак запуска.
CW_RETAIL = b"\x66" * 16
RETAIL_KS = KsAttr(cw_ref=CW_RETAIL, kind="Склад", business_direction=BUSINESS_RETAIL)


def _ctx(ks: dict[bytes, KsAttr] | None = None) -> TransformContext:
    """Пустой контекст: канал сведётся к «Остатки ОСП», признак отчётности — по правилам источника.

    `ks` — справочник КС: с розничным направлением бизнеса канал строки становится «Розница».
    """
    return TransformContext(
        ks_attr=ks or {},
        channel_flags={},
        shish={},
        nom_attrs={},
        warehouse_names={},
        analytic_group_names={GROUP_REF: "Массовка"},
        plan_vidplana_names={PLAN_REF: "План ручной сборки"},
        cw_names={CW_REF: "Склад отгрузки"},
        request_names={REQ_REF: "Заявка 1 от 01.08.2026 0:00:00"},
        plan_names={PLAN_REF: "План по заявкам 4 215 251 от 01.08.2026 0:00:00"},
    )


def _row(
    source: str = "ФактПлан",
    qty_pcs: str = "10",
    mass: str = "20.5",
    nomenclature: bytes | None = NOM_REF,
    period: date | None = date(2026, 8, 1),
    group: bytes | None = GROUP_REF,
    cw_channel: bytes | None = None,
) -> TabRow:
    return TabRow(
        source=source,  # type: ignore[arg-type]
        qty_pcs=Decimal(qty_pcs),
        qty=Decimal(mass),
        reserve=None,
        contract_type_ref=None,
        analytic_group_ref=group,
        nomenclature_ref=nomenclature,
        period=period,
        request_ref=REQ_REF,
        plan_ref=PLAN_REF,
        warehouse_sender_ref=None,
        auto_placement=None,
        auto_reservation=None,
        cw_channel_ref=cw_channel,
        cw_field3_ref=CW_REF,
        actuality_date=None,
    )


# --- Равенство с агрегацией отчёта -----------------------------------------------------------------

def test_summary_totals_equal_report_aggregation() -> None:
    """Обе свёртки группируют одно население — суммы обязаны совпасть побитово (основа SC-001)."""
    rows = [_row(nomenclature=bytes([i]) * 16) for i in range(1, 6)]
    ctx = _ctx()

    agg = aggregate(rows, ctx)
    report_pcs = sum((a.qty_pcs for a in agg if a.birom == 1), Decimal(0))
    report_mass = sum((a.qty for a in agg if a.birom == 1), Decimal(0))

    capture_pcs, capture_mass = totals(fold(rows, ctx, GROUPS, "summary").rows)
    assert capture_pcs == report_pcs
    assert capture_mass == report_mass


def test_detail_totals_equal_summary_totals_on_reporting_rows() -> None:
    """Детальная свёртка — измельчение той же выборки, а не другая выборка."""
    rows = [_row(nomenclature=bytes([i]) * 16) for i in range(1, 4)]
    ctx = _ctx()
    summary = fold(rows, ctx, GROUPS, "summary").rows
    detail = [r for r in fold(rows, ctx, GROUPS, "detail").rows if r.use_flag]
    assert totals(detail) == totals(summary)


def test_nonpositive_rows_are_dropped_like_in_the_report() -> None:
    """Фильтр `КоличествоШт > 0` — из `.sel`; захват обязан применять тот же, иначе суммы разойдутся.

    **Тест переписан по находке `formula-verifier` (2026-08-14).** Прежняя редакция была вакуумной:
    строки с `qty_pcs = 10` и `qty_pcs = 0` различались только номенклатурой, которой в сводном ключе
    нет, поэтому они схлопывались в одну строку с суммой `10 + 0 = 10` — тест проходил и с **выключенным**
    фильтром. Мутация «убрать `qty_pcs > 0`» не падала ни на одном из 292 тестов.

    Теперь нулевая и отрицательная строки отличаются **периодом** (он в ключе), поэтому пропущенная
    строка даёт лишний ключ; сверяется и масса, которая при пропуске нулевой строки изменилась бы.
    """
    ctx = _ctx()
    rows = [
        _row(qty_pcs="10", mass="20.500"),
        _row(qty_pcs="0", mass="99.000", period=date(2026, 9, 1)),
        _row(qty_pcs="-3", mass="7.000", period=date(2026, 10, 1)),
    ]
    captured = fold(rows, ctx, GROUPS, "summary").rows
    assert len(captured) == 1, "нулевая и отрицательная строки обязаны исчезнуть целиком"
    assert totals(captured) == (Decimal(10), Decimal("20.500"))


def test_negative_quantity_never_reaches_the_capture() -> None:
    """Отрицательные штуки в `#таб` встречаются; в отчёт они не идут, значит и в захват — тоже."""
    captured = fold([_row(qty_pcs="-5", mass="-9.000")], _ctx(), GROUPS, "detail").rows
    assert captured == []


def test_capture_sources_are_pinned_to_the_contract() -> None:
    """REQ-1 (окно 151): состав захвата — ровно восемь источников контракта §4.3.

    Пин литералом, а не «включает»: мутация «убрать `ЗаяФакт`» (возврат к семи) роняет
    тест, как и девятое значение мимо контракта. Порядок — порядок блоков `#таб`
    (`Выборка.sql`, Поле1): B4 `ЗаяФакт` встаёт между `ЗаяУтв` и `ЗаяНеСогл`. Прежняя
    редакция (до 151) проверяла исключение `ЗаяФакт`/`Коррект` — защиту «только в проде»
    закрыла находка `formula-verifier`; инверсию состава несёт следующий тест.
    """
    assert CAPTURE_SOURCES == (
        "ФактПлан", "ФактБрак", "ЗаяУтв", "ЗаяФакт", "ЗаяНеСогл",
        "Остатки", "ОстаткиНепр", "ОстатокПланов",
    )


def test_zayafakt_is_captured_and_korrect_is_excluded_offline() -> None:
    """FR-008 без БД, редакция окна 151: `ЗаяФакт` попадает в захват, `Коррект` — нет.

    Инверсия прежнего правила: до 151 исключались оба. `ЗаяФакт` идёт с каналом «Розница»
    (см. `RETAIL_KS`): заявочная строка получает `use_flag = 1` и доходит до `summary` —
    без канала она вылетала бы из сводной гранулярности гашением `use_flag`, и ассерт
    проверял бы признак запуска, а не состав. Мутация «исключить `ЗаяФакт` обратно»
    обязана ронять тест в обеих гранулярностях.
    """
    ctx = _ctx(ks={CW_RETAIL: RETAIL_KS})
    rows = [
        _row(source="ФактПлан"),
        _row(source="ЗаяФакт", period=date(2026, 9, 1), cw_channel=CW_RETAIL),
        _row(source="Коррект", period=date(2026, 10, 1)),
    ]
    for grain in ("summary", "detail"):
        captured = fold(rows, ctx, GROUPS, grain).rows  # type: ignore[arg-type]
        assert {r.source_code for r in captured} == {"ФактПлан", "ЗаяФакт"}, grain


def test_zayafakt_rows_reach_summary_without_skipped_counter(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """REQ-2 (окно 151): строка `ЗаяФакт` в summary-результате; счётчик пропуска — только `Коррект`.

    Счётчик `skipped_sources` виден из `fold` только логом свёртки; до 151 он считал
    `ЗаяФакт` пропущенным источником. После включения строка обязана быть в результате,
    а в счётчике — только реально исключённые. Инверсия ловит и обратную мутацию:
    верни фильтр `ЗаяФакт` — источник снова появится в счётчике, и ассерт покраснеет.
    """
    ctx = _ctx(ks={CW_RETAIL: RETAIL_KS})
    with caplog.at_level(logging.INFO, logger="finplan"):
        result = fold(
            [
                _row(source="ЗаяФакт", period=date(2026, 9, 1), cw_channel=CW_RETAIL),
                _row(source="Коррект", period=date(2026, 10, 1)),
            ],
            ctx,
            GROUPS,
            "summary",
        )
    assert {r.source_code for r in result.rows} == {"ЗаяФакт"}
    skipped = " ".join(r.message for r in caplog.records if "Свёртка захвата" in r.message)
    assert "Коррект=1" in skipped
    assert "ЗаяФакт=" not in skipped


def test_all_capture_sources_pass_through() -> None:
    """Обратная сторона: ни один из восьми не должен потеряться вместе с исключёнными."""
    ctx = _ctx()
    rows = [
        _row(source=src, period=date(2026, 1 + i, 1))
        for i, src in enumerate(CAPTURE_SOURCES)
    ]
    captured = fold(rows, ctx, GROUPS, "detail").rows
    assert {r.source_code for r in captured} == set(CAPTURE_SOURCES)


# --- Состав гранулярностей -------------------------------------------------------------------------

def test_summary_folds_away_nomenclature() -> None:
    """Разная номенклатура одной группы схлопывается в одну сводную строку."""
    ctx = _ctx()
    rows = [_row(nomenclature=b"\x01" * 16), _row(nomenclature=b"\x02" * 16)]
    captured = fold(rows, ctx, GROUPS, "summary").rows
    assert len(captured) == 1
    assert captured[0].qty_pcs == Decimal(20)


def test_detail_keeps_nomenclature_apart() -> None:
    ctx = _ctx()
    rows = [_row(nomenclature=b"\x01" * 16), _row(nomenclature=b"\x02" * 16)]
    captured = fold(rows, ctx, GROUPS, "detail").rows
    assert len(captured) == 2
    assert {r.nomenclature_ref for r in captured} == {b"\x01" * 16, b"\x02" * 16}


def test_summary_has_no_detail_dimensions() -> None:
    """В сводной гранулярности дополнительных измерений нет вовсе — это не «пустые значения»."""
    captured = fold([_row()], _ctx(), GROUPS, "summary").rows[0]
    assert captured.nomenclature_ref is None
    assert captured.request_ref is None
    assert captured.plan_type_name is None


def test_detail_fills_names_and_plan_type() -> None:
    captured = fold([_row()], _ctx(), GROUPS, "detail").rows[0]
    assert captured.request_name == "Заявка 1 от 01.08.2026 0:00:00"
    assert captured.plan_type_name == "План ручной сборки"
    assert captured.cw_name == "Склад отгрузки"


def test_empty_reference_is_zero_bytes_not_none() -> None:
    """Конвенция 1С: пустая ссылка — 16 нулевых байт (контракт §4.4)."""
    captured = fold([_row(nomenclature=None)], _ctx(), GROUPS, "detail").rows[0]
    assert captured.nomenclature_ref == EMPTY_REF


def test_summary_contains_only_reporting_rows() -> None:
    """SC-005: `use_flag = 0` в суточном слое быть не может — он и есть источник отчёта."""
    ctx = _ctx()
    # `Остатки` без авторазмещения и без склада-отправителя → Биром = 0 (launch.py, ветвь «иначе»).
    rows = [_row(source="Остатки"), _row(source="ФактПлан", nomenclature=b"\x07" * 16)]
    summary = fold(rows, ctx, GROUPS, "summary").rows
    detail = fold(rows, ctx, GROUPS, "detail").rows
    assert all(r.use_flag for r in summary)
    assert any(not r.use_flag for r in detail), "детальный слой обязан хранить непрошедшие строки"


def test_row_without_analytic_group_is_kept_with_empty_code() -> None:
    """Отсутствие группы — свойство данных: строку теряем не мы, и терять её нельзя."""
    captured = fold([_row(group=None)], _ctx(), GROUPS, "summary").rows
    assert len(captured) == 1
    assert captured[0].analytic_group_code == EMPTY_GROUP_CODE


# --- Канонический порядок и разрезы ----------------------------------------------------------------

def test_canonical_sort_is_total_and_stable() -> None:
    """Ключ содержит `None`, `bytes`, `date`, `bool` — прямое сравнение упало бы на первой же паре."""
    ctx = _ctx()
    rows = [_row(period=None), _row(period=date(2026, 7, 1), nomenclature=b"\x03" * 16)]
    captured = fold(rows, ctx, GROUPS, "detail").rows
    first = sort_canonically(captured, "detail")
    second = sort_canonically(list(reversed(captured)), "detail")
    assert [r.key("detail") for r in first] == [r.key("detail") for r in second]


def test_by_source_splits_rows() -> None:
    ctx = _ctx()
    rows = [_row(source="ФактПлан"), _row(source="ФактБрак", nomenclature=b"\x08" * 16)]
    grouped = by_source(fold(rows, ctx, GROUPS, "summary").rows)
    assert set(grouped) == {"ФактПлан", "ФактБрак"}
