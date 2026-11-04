"""Сквозная наблюдаемость счётчика `metal_from_main_metal_rows` — А1 (окно 131), прецедент 121.

Без счётчика смена конвенции (битая группа → металл из `ОсновнойМеталл`) была бы невидима: рост
чистоты в отчёте читался бы как данные, а не как смена правила. Путь повторяет `zero_mass_rows`
окна 121: свёртка → meta → хранение (`meta.json`) → чтение (локально и из регистра) → паспорт.
Отдельная ось — счётчики считаются по строкам ЗАХВАТА после свёртки (не по строкам `#таб`).
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from src.capture.analytic_groups import AnalyticGroup
from src.capture.db_reader import _meta_from_row
from src.capture.grains import fold
from src.capture.publisher import meta_payload
from src.capture.service import capture_passport
from src.capture.store import LocalCaptureStore
from src.config.resolved_params import METAL_GOLD
from src.extract.nomenclature import NomenclatureAttrs
from src.models.tab_row import TabRow
from src.transform.context import TransformContext
from tests.contract.test_publish_payload import meta_for, summary_row
from tests.unit.test_capture_read_path import FakeRow, diagnostics

GROUP_REF = b"\x11" * 16
NOM_REF = b"\x22" * 16
METAL_SILVER = b"\x07" * 16
GROUPS = {GROUP_REF: AnalyticGroup(code="00002", name="Массовка")}


def _ctx(**over) -> TransformContext:
    base = dict(
        ks_attr={}, channel_flags={}, shish={}, warehouse_names={},
        analytic_group_names={GROUP_REF: "Массовка"},
        nom_attrs={
            NOM_REF: NomenclatureAttrs(
                nomenclature_ref=NOM_REF, analytic_group_ref=None, type_ref=None,
                average_weight=None, not_produced=None, mastered=None, in_refinement=None,
                main_supplier_ref=None, rarus_group_name=None, main_metal_ref=METAL_SILVER,
            )
        },
        nom_fineness={},
    )
    base.update(over)
    return TransformContext(**base)


def _broken_row(**over) -> TabRow:
    """Строка `#таб` с БИТОЙ группой — серебряный `ОсновнойМеталл` (главный случай замера 116 п.4)."""
    base = dict(
        source="ФактПлан", qty_pcs=Decimal(10), qty=Decimal("10.000"), reserve=None,
        contract_type_ref=None, analytic_group_ref=None, nomenclature_ref=NOM_REF,
        period=date(2026, 8, 1), request_ref=None, plan_ref=None, warehouse_sender_ref=None,
        auto_placement=None, auto_reservation=None, cw_channel_ref=None, cw_field3_ref=None,
        actuality_date=None,
    )
    base.update(over)
    return TabRow(**base)


def _meta_with(counter: int | None) -> object:
    """`counter=None` — legacy-версия до окна: ключа нет, читается нулём."""
    base = meta_for("summary")
    return type(base)(**{**base.__dict__, "metal_from_main_metal_rows": counter or 0})


def _gold_attrs() -> NomenclatureAttrs:
    """Номинальные атрибуты с золотым `ОсновнойМеталл` (базовая фикстура файла — серебряная)."""
    return NomenclatureAttrs(
        nomenclature_ref=NOM_REF, analytic_group_ref=None, type_ref=None,
        average_weight=None, not_produced=None, mastered=None, in_refinement=None,
        main_supplier_ref=None, rarus_group_name=None, main_metal_ref=METAL_GOLD,
    )


# --- свёртка: счётчик по строкам захвата, не по строкам #таб -------------------------------------


def test_counter_counts_folded_capture_rows_not_tab_rows() -> None:
    """Три строки `#таб` одной битой группы сворачиваются в одну строку захвата — счётчик 1.

    Те же единицы, что `row_count` (правило соседних счётчиков `period_from_plan_rows`): считать
    до свёртки значило бы «261 при row_count=729» — проценты, ни к чему не сопоставимые.
    """
    rows = [_broken_row(), _broken_row(qty=Decimal("5.000")), _broken_row(qty=Decimal("2.000"))]
    folded = fold(rows, _ctx(), GROUPS, "detail")
    assert len(folded.rows) == 1
    assert folded.metal_from_main_metal_rows == 1
    assert folded.rows[0].mass_fine_g == Decimal("15.725"), "17.000 × 0.925 — серебро, не 0.585"


def test_counter_counts_every_folded_key_once() -> None:
    """Два разных ключа (разные периоды) с битой группой — счётчик 2, по одному на строку захвата."""
    rows = [
        _broken_row(),
        _broken_row(period=date(2026, 9, 1)),
    ]
    folded = fold(rows, _ctx(), GROUPS, "detail")
    assert len(folded.rows) == 2
    assert folded.metal_from_main_metal_rows == 2


def test_counter_is_zero_when_groups_resolve() -> None:
    """Исправная группа — металл из имени, `ОсновнойМеталл` ни при чём: счётчик нулевой."""
    folded = fold([_broken_row(analytic_group_ref=GROUP_REF)], _ctx(), GROUPS, "detail")
    assert folded.metal_from_main_metal_rows == 0


def test_counter_is_nonzero_in_summary_grain() -> None:
    """Битая группа к `use_flag` отношения не имеет — строка попадает и в сводную гранулярность,
    и счётчик там обязан жить (не так, как сентинел периода, который в summary структурно 0)."""
    folded = fold([_broken_row()], _ctx(), GROUPS, "summary")
    assert folded.metal_from_main_metal_rows == 1


def test_counter_counts_gold_and_null_fallback_too() -> None:
    """Счётчик описывает ПРИМЕНЁННУЮ конвенцию (металл из `ОсновнойМеталл`), а не только смену доли:
    золотой fallback и NULL-металл тоже прошли через `ОсновнойМеталл` — считаются."""
    gold_ctx = _ctx(nom_attrs={NOM_REF: _gold_attrs()})  # main_metal_ref = METAL_GOLD
    folded = fold([_broken_row()], gold_ctx, GROUPS, "summary")
    assert folded.metal_from_main_metal_rows == 1
    assert folded.rows[0].mass_fine_g == Decimal("5.850"), "золото — поведение до окна сохранено"


# --- meta / хранение / чтение / паспорт -----------------------------------------------------------


def test_store_round_trip_restores_the_counter(tmp_path: Path) -> None:
    store = LocalCaptureStore(tmp_path)
    store.save(_meta_with(3), [summary_row(period=date(2026, 5, 1))])
    raw = json.loads(next(tmp_path.glob("*/meta.json")).read_text(encoding="utf-8"))
    assert raw["metal_from_main_metal_rows"] == 3
    restored = store.latest("summary")
    assert restored is not None
    assert restored.metal_from_main_metal_rows == 3


def test_store_reads_legacy_meta_json_without_the_counter_as_zero(tmp_path: Path) -> None:
    """`meta.json` версии до окна: ключа нет — читается нулём, без отказа (конвенция `zero_mass_rows`)."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta_with(3), [summary_row(period=date(2026, 5, 1))])
    meta_file = next(tmp_path.glob("*/meta.json"))
    data = json.loads(meta_file.read_text(encoding="utf-8"))
    del data["metal_from_main_metal_rows"]
    meta_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    restored = LocalCaptureStore(tmp_path).latest("summary")
    assert restored is not None
    assert restored.metal_from_main_metal_rows == 0


def test_db_reader_reads_the_counter_from_diagnostics() -> None:
    meta = _meta_from_row(  # type: ignore[arg-type]
        FakeRow(source_diagnostics=diagnostics(metal_from_main_metal_rows=7))
    )
    assert meta.metal_from_main_metal_rows == 7
    absent = _meta_from_row(FakeRow(source_diagnostics=diagnostics()))  # type: ignore[arg-type]
    assert absent.metal_from_main_metal_rows == 0, "версия до окна — ноль, не отказ"


def test_publisher_payload_carries_the_counter() -> None:
    """Публикация кладёт счётчик в `meta` → `source_diagnostics` сервиса: регистр его хранит
    дословно, чтение версии — оттуда (см. тест выше)."""
    payload = meta_payload(_meta_with(5))  # type: ignore[arg-type]
    assert payload["source_diagnostics"]["metal_from_main_metal_rows"] == 5


def test_passport_carries_the_counter() -> None:
    passport = capture_passport(_meta_with(2), published=None)
    assert passport["metal_from_main_metal_rows"] == 2
