"""Реестр источников — полнота, отсутствие мусора, запрет мёртвой таблицы (FR-006, FR-027).

Смысл тестов: реестр не должен устаревать молча. Если появится обращение к новой таблице BI, а записи
в реестре не будет, таблица выпадет из расчёта `as_of` и из аудита — именно то, что запрещает
принцип IX. Поэтому полнота проверяется автоматически, а не ревью.
"""

from __future__ import annotations

import re
from pathlib import Path

from src.config.source_registry import (
    BY_NAME,
    FORBIDDEN_TABLES,
    PROPAGATION_PAIRS,
    REGISTRY,
    non_rollbackable_tables,
)

SRC = Path(__file__).resolve().parents[2] / "src"
_TABLE_RE = re.compile(r"bigsoft5_bi_storage\.dbo\.\[([^\]]+)\]")
# Имя таблицы подставляется в f-string: `{table}` в src/transform/context.py, `{document}` /
# `{pair.register}` в src/db/freshness.py (запросы доезда строятся по реестру).
_PLACEHOLDER_RE = re.compile(r"^\{.*\}$")


def _tables_in_src() -> set[str]:
    found: set[str] = set()
    for path in SRC.rglob("*.py"):
        for name in _TABLE_RE.findall(path.read_text(encoding="utf-8")):
            if not _PLACEHOLDER_RE.match(name):
                found.add(name)
    return found


def _tables_used_dynamically() -> set[str]:
    """Таблицы, к которым обращаются по имени из реестра (проверка доезда) — тоже «используются»."""
    used: set[str] = set()
    for pair in PROPAGATION_PAIRS:
        used.add(pair.document)
        used.add(pair.register)
    return used


def test_registry_names_are_unique() -> None:
    names = [t.name for t in REGISTRY]
    assert len(names) == len(set(names))


def test_every_table_used_in_src_is_registered() -> None:
    missing = sorted(_tables_in_src() - set(BY_NAME))
    assert not missing, f"таблицы используются в src/, но отсутствуют в реестре: {missing}"


def test_registry_has_no_unused_tables() -> None:
    used = _tables_in_src() | _tables_used_dynamically()
    extra = sorted(
        t.name for t in REGISTRY if t.name not in used and not t.dynamic_name
    )
    assert not extra, f"таблицы есть в реестре, но не используются в src/: {extra}"


def test_forbidden_table_is_absent_from_registry_and_sources() -> None:
    """`Резервирование.Итоги` — данные 2023 г., решение владельца «не использовать никогда» (FR-006)."""
    for forbidden in FORBIDDEN_TABLES:
        assert forbidden not in BY_NAME
        assert forbidden not in _tables_in_src(), (
            f"{forbidden} снова используется в src/ — это мёртвый источник (данные 2023-09-24)"
        )


def test_dimensions_never_participate_in_as_of() -> None:
    for t in REGISTRY:
        if t.kind == "dimension":
            assert t.in_as_of is False
            assert t.cutoff is False, "отсечка по справочнику может тихо занулить атрибут в LEFT JOIN"


def test_snapshot_tables_are_never_cut() -> None:
    """Отсечка снимка обнулила бы таблицу целиком → блок молча стал бы пустым (research §1)."""
    for t in REGISTRY:
        if t.load_mode == "snapshot":
            assert t.cutoff is False


def test_non_rollbackable_tables_are_never_cut_and_define_as_of() -> None:
    """Три класса (FR-032/FR-033): не-откатываемые читаются целиком и задают `as_of` через MAX."""
    for t in REGISTRY:
        if t.load_mode in ("snapshot", "upsert_aggregate"):
            assert t.rollbackable is False
            assert t.cutoff is False, f"{t.name}: отсечка не-откатываемой таблицы искажает вычитаемое"
            assert t.in_as_of_max is t.in_as_of
        else:
            assert t.rollbackable is True
            assert t.in_as_of_max is False


def test_placement_turnovers_is_declared_upsert_aggregate() -> None:
    """Замер 2026-08-05: 83 % строк обновлены на месте, 61 209 за закрытые периоды — правило 12."""
    assert BY_NAME["РегистрыНакопления.РазмещениеВПланы.Обороты"].load_mode == "upsert_aggregate"


def test_non_rollbackable_set_is_not_empty() -> None:
    """Если не-откатываемых нет, `as_of` уходит в fallback `MIN` — это должно быть видно, а не случиться."""
    assert non_rollbackable_tables(), "B6/B9b читают снимки — они обязаны быть в реестре"


def test_propagation_pairs_reference_registered_tables() -> None:
    for pair in PROPAGATION_PAIRS:
        assert pair.document in BY_NAME, pair.document
        assert pair.register in BY_NAME, pair.register
        if pair.tref is None:
            assert pair.register_document_column, (
                "у регистра без Регистратора обязана быть колонка документа для проверки доезда"
            )
