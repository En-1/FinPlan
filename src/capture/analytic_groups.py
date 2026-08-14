"""Коды аналитических групп: чтение из BI и проверка против `dict_analytic_group` (FR-017).

`analytic_group_code` берётся из BI (`Справочники.АналитическиеГруппы.Код`) и служит ключом соединения
с `dict_analytic_group` соседнего контура. Замер 2026-08-14: 10 из 10 кодов и наименований совпадают
побитово, все активны (`research.md` §5).

**Проверка вводится не из-за расхождения, а из-за времени его обнаружения.** Новая группа появляется в
BI раньше, чем в справочнике фин-плана; без проверки захват молча принял бы код, который не с чем
соединить, и это выяснилось бы через неделю — при записи оперативного плана, когда разбираться уже
дороже. Поэтому незнакомый код роняет **захват**.

У `Справочники.АналитическиеГруппы` **нет колонки `AdmDeleted`** (замер по `INFORMATION_SCHEMA`,
2026-08-14) — фильтр мягкого удаления здесь не ставится сознательно, а не по забывчивости: он упал бы
с `Invalid column name`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pyodbc

from src.db.connection import fetch_all
from src.models.errors import CaptureInvalidError

logger = logging.getLogger("finplan")

_BATCH = 1000

_BI_GROUPS_SQL = (
    "SELECT Ссылка AS ref, Код AS code, Наименование AS name "
    "FROM bigsoft5_bi_storage.dbo.[Справочники.АналитическиеГруппы] WHERE Ссылка IN ({ph})"
)

_REGISTER_GROUPS_SQL = "SELECT code, name, is_active FROM app_fin_plan_db.dbo.dict_analytic_group"


@dataclass(frozen=True)
class AnalyticGroup:
    """Аналитическая группа в терминах BI."""

    code: str
    name: str


class UnknownAnalyticGroupError(CaptureInvalidError):
    """Код группы отсутствует в `dict_analytic_group` или неактивен — захват отклоняется."""


def load_bi_groups(conn: pyodbc.Connection, refs: set[bytes]) -> dict[bytes, AnalyticGroup]:
    """Ссылка группы → её код и наименование (батчами, как остальные лукапы контекста)."""
    clean = [r for r in refs if r]
    result: dict[bytes, AnalyticGroup] = {}
    for i in range(0, len(clean), _BATCH):
        chunk = clean[i : i + _BATCH]
        ph = ", ".join("?" for _ in chunk)
        for row in fetch_all(conn, _BI_GROUPS_SQL.format(ph=ph), tuple(chunk)):
            if row.code is None:
                continue
            result[bytes(row.ref)] = AnalyticGroup(
                code=str(row.code).strip(), name=(row.name or "").strip()
            )
    logger.info("Аналитические группы из BI: %d из %d ссылок", len(result), len(clean))
    return result


def load_register_groups(conn: pyodbc.Connection) -> dict[str, tuple[str, bool]]:
    """Код → (наименование, активность) из `dict_analytic_group` (read-only)."""
    return {
        str(row.code).strip(): ((row.name or "").strip(), bool(row.is_active))
        for row in fetch_all(conn, _REGISTER_GROUPS_SQL)
    }


def assert_groups_resolvable(
    used_codes: set[str], register_groups: dict[str, tuple[str, bool]]
) -> None:
    """Все коды выборки существуют в `dict_analytic_group` и активны — иначе отказ захвата.

    В сообщении перечисляются **конкретные** коды: «есть незнакомые группы» не позволяет ни оценить
    масштаб, ни завести их в справочнике, а именно это и требуется сделать в ответ.
    """
    missing = sorted(c for c in used_codes if c not in register_groups)
    inactive = sorted(c for c in used_codes if c in register_groups and not register_groups[c][1])
    if missing or inactive:
        parts = []
        if missing:
            parts.append(f"отсутствуют в dict_analytic_group: {', '.join(missing)}")
        if inactive:
            parts.append(f"неактивны: {', '.join(inactive)}")
        raise UnknownAnalyticGroupError(
            "коды аналитических групп не разрешаются справочником фин-плана — "
            + "; ".join(parts)
            + ". Захват отклонён: соединить такие строки с выходом будет нечем"
        )
