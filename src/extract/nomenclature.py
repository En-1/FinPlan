"""Номенклатура — spec.md FR-003, data-model.md → Номенклатура.

Найдено на `/speckit-verify` (2026-07-23): атрибуты номенклатуры использовались только внутри
JOIN-фильтров (`extract/plans.py`, `extract/corrections.py`), но сама номенклатура не выгружалась как
самостоятельный справочник, хотя FR-003/data-model.md явно требуют её как выгружаемую сущность.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal

import pyodbc

from src.db.connection import fetch_all

logger = logging.getLogger("finplan")

# SQL Server ограничивает запрос ~2100 параметрами — при десятках тысяч различных GUID номенклатуры
# (типично для месячного периода) IN (?,?,...) на весь набор сразу превысил бы лимит и падал с
# нечитаемой ошибкой "COUNT field incorrect" (найдено при живом прогоне). Бьём на батчи.
_BATCH_SIZE = 1000

NOMENCLATURE_QUERY = """
SELECT
    Ссылка              AS nomenclature_ref,
    ТипНоменклатуры       AS nomenclature_type_ref,
    НоменклатурнаяГруппа  AS nomenclature_group_ref,
    ОсновнойПоставщик     AS main_supplier_ref,
    ОсновнойМеталл        AS main_metal_ref,
    СредняяМасса          AS average_weight
FROM bigsoft5_bi_storage.dbo.[Справочники.Номенклатура]
WHERE Ссылка IN ({placeholders})
"""


@dataclass(frozen=True)
class NomenclatureRow:
    nomenclature_ref: bytes
    nomenclature_type_ref: bytes | None
    nomenclature_group_ref: bytes | None
    main_supplier_ref: bytes | None
    main_metal_ref: bytes | None
    average_weight: float | None


def _fetch_batch(conn: pyodbc.Connection, refs: list[bytes]) -> list[NomenclatureRow]:
    placeholders = ", ".join("?" for _ in refs)
    query = NOMENCLATURE_QUERY.format(placeholders=placeholders)
    rows = fetch_all(conn, query, tuple(refs))
    return [
        NomenclatureRow(
            nomenclature_ref=row.nomenclature_ref,
            nomenclature_type_ref=row.nomenclature_type_ref,
            nomenclature_group_ref=row.nomenclature_group_ref,
            main_supplier_ref=row.main_supplier_ref,
            main_metal_ref=row.main_metal_ref,
            average_weight=float(row.average_weight) if row.average_weight is not None else None,
        )
        for row in rows
    ]


def extract_nomenclature(conn: pyodbc.Connection, nomenclature_refs: set[bytes]) -> list[NomenclatureRow]:
    """Выгрузить атрибуты номенклатуры (FR-003) для набора GUID, встретившихся в планах/заявках.

    Батчируется по `_BATCH_SIZE`, т.к. набор различных GUID за плановый период может достигать
    десятков тысяч — существенно больше лимита параметров SQL Server на один запрос.
    """
    if not nomenclature_refs:
        return []

    refs = list(nomenclature_refs)
    result: list[NomenclatureRow] = []
    for start in range(0, len(refs), _BATCH_SIZE):
        result.extend(_fetch_batch(conn, refs[start : start + _BATCH_SIZE]))

    logger.info("Выгружено строк номенклатуры (справочник): %d", len(result))
    return result


# --- Этап 2: расширенная номенклатура #Ном (Выборка.sql, раздел 1) -----------------------------------
# Несёт поля, нужные разделам 3–5: АналитическаяГруппа (через НоменклатурныеГруппы), ТипНоменклатуры,
# СредняяМасса, флаги НеПроизводится/Освоено/ВДоработке, ОсновнойПоставщик, имя ГруппыКПодгруппамРаруса
# (для признака «Ручник»).

NOMENCLATURE_EXT_QUERY = """
SELECT
    n.Ссылка                AS nomenclature_ref,
    ng.АналитическаяГруппа   AS analytic_group_ref,
    n.ТипНоменклатуры         AS type_ref,
    n.СредняяМасса            AS average_weight,
    n.НеПроизводится          AS not_produced,
    n.Освоено                 AS mastered,
    n.ВДоработке              AS in_refinement,
    n.ОсновнойПоставщик       AS main_supplier_ref,
    grp.Наименование          AS rarus_group_name,
    n.ОсновнойМеталл          AS main_metal_ref
FROM bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS n
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] AS ng ON ng.Ссылка = n.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ГруппыКПодгруппамРаруса] AS grp ON grp.Ссылка = n.ГруппаКПодгруппамРаруса
WHERE n.Ссылка IN ({placeholders})
"""


@dataclass(frozen=True)
class NomenclatureAttrs:
    """`#Ном` — расширенные атрибуты номенклатуры для трансформации отчёта."""

    nomenclature_ref: bytes
    analytic_group_ref: bytes | None
    type_ref: bytes | None
    average_weight: float | None
    not_produced: bytes | None   # НеПроизводится (0x01/0x00)
    mastered: bytes | None       # Освоено
    in_refinement: bytes | None  # ВДоработке
    main_supplier_ref: bytes | None
    rarus_group_name: str | None  # ГруппаКПодгруппамРаруса.Наименование (для «Ручник»)
    #: А1 (окно 131): металл fallback при битой группе — `Номенклатура.ОсновнойМеталл`.
    main_metal_ref: bytes | None = None


def extract_nomenclature_attrs(
    conn: pyodbc.Connection, nomenclature_refs: set[bytes]
) -> dict[bytes, NomenclatureAttrs]:
    """`#Ном` по набору GUID номенклатуры. Ключ результата — nomenclature_ref (bytes)."""
    refs = [r for r in nomenclature_refs if r is not None]
    if not refs:
        return {}

    result: dict[bytes, NomenclatureAttrs] = {}
    for start in range(0, len(refs), _BATCH_SIZE):
        chunk = refs[start : start + _BATCH_SIZE]
        placeholders = ", ".join("?" for _ in chunk)
        for row in fetch_all(conn, NOMENCLATURE_EXT_QUERY.format(placeholders=placeholders), tuple(chunk)):
            result[bytes(row.nomenclature_ref)] = NomenclatureAttrs(
                nomenclature_ref=bytes(row.nomenclature_ref),
                analytic_group_ref=row.analytic_group_ref,
                type_ref=row.type_ref,
                average_weight=float(row.average_weight) if row.average_weight is not None else None,
                not_produced=row.not_produced,
                mastered=row.mastered,
                in_refinement=row.in_refinement,
                main_supplier_ref=row.main_supplier_ref,
                rarus_group_name=row.rarus_group_name,
                main_metal_ref=(
                    bytes(row.main_metal_ref) if row.main_metal_ref is not None else None
                ),
            )
    logger.info("Выгружено расширенной номенклатуры (#Ном): %d", len(result))
    return result


# --- Окно 110 (Э1-Б): проба номенклатуры для mass_fine_g ----------------------------------------------
# `Справочники.КлассификаторПроб.Содержание` (numeric(6,2)) хранит ПРОЦЕНТ напрямую — подтверждено
# прямым замером BI 2026-09-23 (specs/006-operator-sheets/research.md R1). Атрибутивный LEFT JOIN —
# принцип IX конституции: не отсекается по as_of, отсутствие пробы не должно выбрасывать факт (TabRow).
# `Справочники.Номенклатура` не фильтруется по AdmDeleted — колонки нет (describe_table, 2026-09-23).
# `Справочники.КлассификаторПроб` фильтруется по ПометкаУдаления — у него нет AdmDeleted, но есть эта
# колонка (describe_table, 2026-09-23).
NOMENCLATURE_FINENESS_QUERY = """
SELECT
    n.Ссылка       AS nomenclature_ref,
    kp.Содержание  AS soderzhanie
FROM bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS n
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.КлассификаторПроб] AS kp
    ON kp.Ссылка = n.ОсновнаяПроба AND kp.ПометкаУдаления = 0x00
WHERE n.Ссылка IN ({placeholders})
"""


@dataclass(frozen=True)
class NomenclatureFineness:
    """Проба номенклатуры (`Содержание`, процент) — вход формулы `mass_fine_g` (окно 110)."""

    nomenclature_ref: bytes
    soderzhanie: Decimal | None  # NULL: ОсновнаяПроба не задана, либо классификатор мягко-удалён


def extract_nomenclature_fineness(
    conn: pyodbc.Connection, nomenclature_refs: set[bytes]
) -> dict[bytes, NomenclatureFineness]:
    """Проба (`Содержание`, %) по набору GUID номенклатуры. Ключ результата — nomenclature_ref (bytes).

    Номенклатура вне набора (GUID отсутствует в результате) трактуется вызывающим кодом как
    «пробы нет» — тот же путь, что и `soderzhanie is None` (fallback, research.md R1/R2).
    """
    refs = [r for r in nomenclature_refs if r is not None]
    if not refs:
        return {}

    result: dict[bytes, NomenclatureFineness] = {}
    for start in range(0, len(refs), _BATCH_SIZE):
        chunk = refs[start : start + _BATCH_SIZE]
        placeholders = ", ".join("?" for _ in chunk)
        query = NOMENCLATURE_FINENESS_QUERY.format(placeholders=placeholders)
        for row in fetch_all(conn, query, tuple(chunk)):
            soderzhanie = Decimal(str(row.soderzhanie)) if row.soderzhanie is not None else None
            result[bytes(row.nomenclature_ref)] = NomenclatureFineness(
                nomenclature_ref=bytes(row.nomenclature_ref),
                soderzhanie=soderzhanie,
            )
    logger.info("Выгружено проб номенклатуры: %d (из запрошенных %d)", len(result), len(refs))
    return result
