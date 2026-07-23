"""Резолвинг составного КонтрагентСклад (data-model.md, tasks.md T016/T019).

SQL-уровень (T-SQL перевод Выборка.sql) делает LEFT JOIN строки-источника сразу к обеим таблицам
(Справочники.Склады и Справочники.Контрагенты) по одному и тому же GUID + COALESCE — в БД
подтверждено отсутствие пересечений GUID между этими справочниками (см. комментарий в Выборка.sql).
Эта функция — чистая доменная логика над результатом уже выполненных JOIN'ов: не трогает БД, поэтому
полностью покрывается unit-тестами (tests/unit/test_contractor_warehouse.py).
"""

from __future__ import annotations

from src.models.contractor_warehouse import ContractorWarehouse


def resolve_contractor_warehouse(
    raw_guid: bytes,
    warehouse_ref: bytes | None,
    contractor_ref: bytes | None,
) -> ContractorWarehouse:
    """Построить ContractorWarehouse из результата LEFT JOIN к Склады/Контрагенты.

    FR-005/SC-001: если резолвится и warehouse_ref, и contractor_ref одновременно — это нарушение
    инварианта «пересечений GUID нет», поднимаем ValueError, а не молча выбираем один из двух (лучше
    упасть с ошибкой сверки, чем тихо потерять несоответствие данных).
    """
    if warehouse_ref is not None and contractor_ref is not None:
        raise ValueError(
            "КонтрагентСклад резолвился одновременно и в Склад, и в Контрагента "
            f"(raw_guid={raw_guid.hex()}) — нарушение инварианта «пересечений GUID нет»"
        )
    if warehouse_ref is not None:
        return ContractorWarehouse(kind="warehouse", raw_guid=raw_guid, warehouse_ref=warehouse_ref)
    if contractor_ref is not None:
        return ContractorWarehouse(kind="contractor", raw_guid=raw_guid, contractor_ref=contractor_ref)
    return ContractorWarehouse(kind="unresolved", raw_guid=raw_guid)


def count_unresolved(items: list[ContractorWarehouse]) -> int:
    """Число «осиротевших» строк — для отчёта о сверке (SC-001)."""
    return sum(1 for item in items if item.kind == "unresolved")
