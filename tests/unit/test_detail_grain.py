"""Детальная гранулярность: строки `use_flag = 0` и конвенция пустой ссылки — FR-009, FR-010.

Недельный слой существует ради разбора «почему не запущено», поэтому главное его свойство — наличие
строк, которые в отчёт **не пошли**. Если бы фильтр отчёта применялся и здесь, слой стал бы копией
суточного, а вопрос «почему не запущено» остался бы без данных.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.capture.grains import fold
from src.capture.model import EMPTY_REF, as_ref
from src.capture.store import LocalCaptureStore, read_rows_csv_gz, write_rows_csv_gz
from src.models.tab_row import TabRow
from src.transform.context import TransformContext

GROUP_REF = b"\x11" * 16


def _ctx() -> TransformContext:
    return TransformContext(
        ks_attr={}, channel_flags={}, shish={}, nom_attrs={}, warehouse_names={},
        analytic_group_names={GROUP_REF: "Массовка"},
        plan_vidplana_names={}, cw_names={}, request_names={}, plan_names={},
    )


def _row(source: str, nomenclature: bytes | None = b"\x22" * 16) -> TabRow:
    return TabRow(
        source=source,  # type: ignore[arg-type]
        qty_pcs=Decimal("5"),
        qty=Decimal("7.250"),
        reserve=None,
        contract_type_ref=None,
        analytic_group_ref=GROUP_REF,
        nomenclature_ref=nomenclature,
        period=date(2026, 8, 1),
        request_ref=b"\x33" * 16,
        plan_ref=None,
        warehouse_sender_ref=None,
        auto_placement=None,
        auto_reservation=None,
        cw_channel_ref=None,
        cw_field3_ref=None,
        actuality_date=None,
    )


def test_detail_keeps_rows_excluded_from_the_report() -> None:
    """`Остатки` без авторазмещения и склада-отправителя → Биром = 0; строка обязана остаться."""
    rows = fold([_row("Остатки")], _ctx(), {}, "detail").rows
    assert len(rows) == 1
    assert rows[0].use_flag is False


def test_summary_drops_the_same_row() -> None:
    """Тот же вход в суточной гранулярности отбрасывается — слои различаются составом, не логикой."""
    assert fold([_row("Остатки")], _ctx(), {}, "summary").rows == []


def test_detail_has_all_five_extra_dimensions() -> None:
    row = fold([_row("ФактПлан")], _ctx(), {}, "detail").rows[0]
    for field in ("request_ref", "plan_ref", "cw_ref", "nomenclature_ref"):
        assert getattr(row, field) is not None, field
    assert row.plan_type_name is not None


def test_missing_reference_becomes_empty_ref_not_none() -> None:
    """Пустая ссылка — 16 нулевых байт (контракт §4.4): `NULL` в ключе имеет особую семантику."""
    row = fold([_row("ФактПлан", nomenclature=None)], _ctx(), {}, "detail").rows[0]
    assert row.nomenclature_ref == EMPTY_REF
    assert row.plan_ref == EMPTY_REF, "у строки нет плана — тоже пустая ссылка, а не None"


def test_as_ref_rejects_a_wrong_length_reference() -> None:
    """Ссылка не 16 байт означает испорченные данные — молча писать её нельзя."""
    with pytest.raises(ValueError):
        as_ref(b"\x01\x02")


def test_empty_and_missing_reference_are_distinguishable_after_serialization(
    tmp_path: object,
) -> None:
    """В `detail` пустая ссылка сохраняется как нули, в `summary` измерения нет вовсе.

    Без этого различия «нет значения» и «нет измерения» слились бы, и `summary`, прочитанная как
    `detail`, выглядела бы как набор строк с пустыми ссылками — то есть как валидные данные.
    """
    from pathlib import Path

    path = Path(str(tmp_path)) / "rows.csv.gz"
    detail_rows = fold([_row("ФактПлан", nomenclature=None)], _ctx(), {}, "detail").rows
    write_rows_csv_gz(path, detail_rows, "detail")
    assert read_rows_csv_gz(path, "detail")[0].nomenclature_ref == EMPTY_REF

    summary_rows = fold([_row("ФактПлан")], _ctx(), {}, "summary").rows
    write_rows_csv_gz(path, summary_rows, "summary")
    assert read_rows_csv_gz(path, "summary")[0].nomenclature_ref is None


def test_detail_and_summary_are_stored_as_separate_versions(tmp_path: object) -> None:
    """Одна таблица, но версии разные: смешение гранулярностей в чтении невозможно (контракт §3)."""
    from pathlib import Path

    from tests.contract.test_capture_meta import _meta, _rows

    store = LocalCaptureStore(Path(str(tmp_path)))
    store.save(_meta("a" * 64), _rows())
    detail = _meta("b" * 64)
    store.save(type(detail)(**{**detail.__dict__, "grain": "detail"}), _rows())
    assert {v.grain for v in store.versions()} == {"summary", "detail"}
