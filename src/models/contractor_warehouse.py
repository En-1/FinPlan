"""Составной тип КонтрагентСклад — data-model.md → КонтрагентСклад.

BI-формат 1С:Рарус не хранит настоящий полиморфный тип: строка либо ссылается на Склад, либо на
Контрагента, и это разрешается LEFT JOIN к обеим таблицам-источникам (см. Выборка.sql, комментарий:
«пересечений GUID нет»). Здесь — доменное представление результата такого резолва.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ContractorWarehouseKind = Literal["warehouse", "contractor", "unresolved"]


@dataclass(frozen=True)
class ContractorWarehouse:
    """Разрешённый составной КонтрагентСклад.

    Инвариант (FR-005/SC-001): ровно одно из warehouse_ref/contractor_ref заполнено, если
    kind != "unresolved"; при kind == "unresolved" оба None и raw_guid сохраняет исходное значение
    для отчёта о сверке (строка не теряется молча).
    """

    kind: ContractorWarehouseKind
    raw_guid: bytes
    warehouse_ref: bytes | None = None
    contractor_ref: bytes | None = None

    def __post_init__(self) -> None:
        if self.kind == "warehouse" and self.warehouse_ref is None:
            raise ValueError("kind='warehouse' требует заполненный warehouse_ref")
        if self.kind == "contractor" and self.contractor_ref is None:
            raise ValueError("kind='contractor' требует заполненный contractor_ref")
        if self.kind == "unresolved" and (self.warehouse_ref or self.contractor_ref):
            raise ValueError("kind='unresolved' не должен иметь заполненных ссылок")
