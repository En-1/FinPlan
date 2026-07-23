"""Производственный план — data-model.md → ПроизводственныйПлан.

ВАЖНО (найдено на живой сверке T042, describe_table Документы.План/Документы.План.Товары):
в отличие от Заявки, у Плана НЕТ составного КонтрагентСклад. В шапке — простой `Контрагент`
(binary(16) → Справочники.Контрагенты), в строке товара — простой `Склад` (binary(16) →
Справочники.Склады, без ветвления). Проверено на реальных данных: 100% непустых `Склад`
резолвятся в Справочники.Склады. Изначальное предположение о композитном типе для Плана было
ошибочным (перенесено из описания Заявки в task-spec) — исправлено здесь и в data-model.md/spec.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class PlanLine:
    """Одна строка Документы.План.Товары."""

    plan_ref: bytes
    number: str
    plan_date: date
    organization_ref: bytes
    contractor_ref: bytes
    plan_type_ref: bytes
    nomenclature_ref: bytes
    qty_pcs: float
    qty: float
    warehouse_ref: bytes | None
