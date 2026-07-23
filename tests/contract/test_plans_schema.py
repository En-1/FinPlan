"""Contract-тест: PlanLine соответствует contracts/extraction-output.md, таблица `plans` (tasks.md T012).

ВАЖНО: у Плана нет составного КонтрагентСклад (в отличие от Заявки) — найдено на живой сверке T042,
см. src/models/plan.py. `warehouse_ref` — простая (может отсутствующая) ссылка на Справочники.Склады.
"""

from __future__ import annotations

import dataclasses
from datetime import date

from src.models.plan import PlanLine


def test_plan_line_has_required_fields() -> None:
    field_names = {f.name for f in dataclasses.fields(PlanLine)}
    assert {
        "plan_ref",
        "number",
        "plan_date",
        "organization_ref",
        "contractor_ref",
        "plan_type_ref",
        "nomenclature_ref",
        "qty_pcs",
        "qty",
        "warehouse_ref",
    } <= field_names


def test_plan_line_allows_missing_warehouse_ref() -> None:
    """Строка плана без Склада (пустая ссылка в источнике) остаётся представимой, не выбрасывается."""
    plan = PlanLine(
        plan_ref=b"\x01" * 16,
        number="10001",
        plan_date=date(2026, 7, 1),
        organization_ref=b"\x02" * 16,
        contractor_ref=b"\x03" * 16,
        plan_type_ref=b"\x04" * 16,
        nomenclature_ref=b"\x05" * 16,
        qty_pcs=1.0,
        qty=1.0,
        warehouse_ref=None,
    )
    assert plan.warehouse_ref is None
