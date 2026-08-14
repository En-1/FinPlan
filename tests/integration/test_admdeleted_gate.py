"""Живая сверка снимка схемы `AdmDeleted` с реальной BI (FR-018).

Юнит-гейт (`tests/unit/test_admdeleted_gate.py`) работает на снимке схемы, снятом 2026-08-14: так он
не зависит от БД и держит CI зелёным. Но снимок — это утверждение о внешней системе, и оно может
устареть: если BI добавит колонку таблице, юнит-гейт перестанет требовать по ней фильтр и молча
ослабнет. Здесь снимок сверяется с фактом.
"""

from __future__ import annotations

import pytest

from src.config.settings import load_mssql_settings, load_retry_settings
from src.config.source_registry import REGISTRY
from src.db.connection import get_connection
from src.db.freshness import soft_delete_tables
from tests.unit.test_admdeleted_gate import TABLES_WITH_ADMDELETED


@pytest.fixture(scope="module")
def live_soft_delete() -> frozenset[str]:
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        return soft_delete_tables(conn)


def test_schema_snapshot_matches_live_bi(live_soft_delete: frozenset[str]) -> None:
    """Снимок схемы совпадает с BI по всем таблицам реестра.

    Сверяем **в пределах реестра**: в BI 460+ таблиц, и снимок сознательно перечисляет только те, к
    которым обращается код. Расхождение в любую сторону — сигнал: появилась колонка (нужен фильтр)
    или исчезла (фильтр упадёт `Invalid column name`).
    """
    live = live_soft_delete
    registry_names = {t.name for t in REGISTRY}
    live_in_registry = {t for t in live if t in registry_names}
    snapshot_in_registry = {t for t in TABLES_WITH_ADMDELETED if t in registry_names}

    appeared = sorted(live_in_registry - snapshot_in_registry)
    disappeared = sorted(snapshot_in_registry - live_in_registry)
    assert not appeared, (
        f"в BI появилась колонка AdmDeleted: {appeared} — добавьте их в снимок и поставьте фильтр "
        "во все запросы к ним (иначе мягко удалённые строки задвоят суммы)"
    )
    assert not disappeared, (
        f"в BI исчезла колонка AdmDeleted: {disappeared} — фильтр по ней теперь уронит запрос"
    )


def test_document_headers_still_have_no_soft_delete_column(
    live_soft_delete: frozenset[str],
) -> None:
    """Опорный факт замера: у шапок документов и справочников колонки нет.

    Он объясняет, почему гейт спрашивает схему, а не ставит фильтр везде. Если факт изменится, об этом
    надо узнать сразу — от него зависит формулировка правила, а не только список таблиц.
    """
    live = live_soft_delete
    for table in ("Документы.Заявка", "Документы.План", "Справочники.АналитическиеГруппы"):
        assert table not in live, (
            f"у {table} появилась AdmDeleted — правило «фильтр по схеме» надо перечитать"
        )
