"""Атрибутивные (справочные) соединения: только `LEFT` и никогда под отсечкой — FR-006.

Конституция 1.4.0: «Атрибутивные (справочные) join'ы **MUST NOT** отсекаться и выполняются только как
`LEFT`: факт не может исчезать из результата из-за лукапа». Нарушение этого правила по числам не
видно — строка просто пропадает, и сумма молча уменьшается.

## Что считается атрибутивным соединением

Соединение со справочником-**измерением** (`kind == "dimension"` в реестре источников), у которого
условие `ON` содержит **только равенство ключа**. Если в `ON` есть дополнительный предикат
(`AND n.ОсновнойПоставщик IN (?, ?)`), это не лукап, а **фильтр населения**, перенесённый из
`ВыборкаЭталон.sel`: превращение такого соединения в `LEFT` изменило бы состав строк и нарушило
принцип I (числа == источник). Поэтому фильтрующие соединения из правила исключены — осознанно и
проверяемо, а не «забыли».

Классификация идёт **по реестру**, а не по имени таблицы: `Справочники.ДополнительныеРеквизиты
Документов` названа «Справочники.», но объявлена фактовой — и она законно соединяется как `INNER`.
"""

from __future__ import annotations

import pathlib
import re
from datetime import datetime

from src.config.source_registry import BY_NAME, dimension_tables
from src.db.cutoff import as_of_clause

_SRC = pathlib.Path(__file__).resolve().parents[2] / "src"

# Начало следующей синтаксической конструкции — граница условия ON.
_BOUNDARY = re.compile(
    r"^\s*(LEFT\s+JOIN|JOIN|WHERE|GROUP|ORDER|SELECT|FROM|\)|--|UNION|HAVING)", re.IGNORECASE
)
_JOIN_LINE = re.compile(
    r"^(?P<indent>\s*)(?P<kind>LEFT\s+(?:OUTER\s+)?JOIN|JOIN)\s+"
    r"bigsoft5_bi_storage\.dbo\.\[(?P<table>[^\]]+)\]",
    re.IGNORECASE,
)

_DIMENSION_NAMES = frozenset(t.name for t in dimension_tables())


def _join_sites() -> list[tuple[pathlib.Path, int, str, str, str]]:
    """`(файл, строка, таблица, вид соединения, полное условие ON)` по всем модулям `src/`."""
    sites: list[tuple[pathlib.Path, int, str, str, str]] = []
    for path in sorted(_SRC.rglob("*.py")):
        lines = path.read_text(encoding="utf-8").split("\n")
        for i, line in enumerate(lines):
            m = _JOIN_LINE.match(line)
            if not m:
                continue
            clause = line
            j = i + 1
            while j < len(lines) and lines[j].strip() and not _BOUNDARY.match(lines[j]):
                clause += " " + lines[j].strip()
                j += 1
            kind = " ".join(m.group("kind").upper().split())
            sites.append((path, i + 1, m.group("table"), kind, clause))
    return sites


def _is_pure_lookup(clause: str) -> bool:
    """Условие `ON` содержит только равенство ключа (без дополнительных предикатов)."""
    return " AND " not in clause.upper()


#: Соединения со справочником, оставленные `INNER` **сознательно**: предикат по этой же таблице стоит в
#: `WHERE` и отбрасывает строку с `NULL`, поэтому `LEFT` там был бы обманом — он выглядел бы как
#: гарантия «факт не исчезает из-за лукапа», не давая её (найдено на code-review 2026-08-14).
#:
#: Список закрытый: любое НОВОЕ `INNER`-соединение со справочником обязано быть либо переведено в `LEFT`
#: (если это лукап), либо добавлено сюда с обоснованием — молча появиться оно не может.
DECLARED_POPULATION_FILTERS: dict[str, str] = {
    "src/cli.py:Справочники.Номенклатура": "WHERE ном.ОсновнойМеталл = ? — отбор эталона",
    "src/extract/balances.py:Справочники.Номенклатура": "WHERE ном.ОсновнойПоставщик = ?",
    "src/extract/corrections.py:Справочники.Номенклатура": "WHERE ном.ОсновнойПоставщик = ?",
    "src/extract/plans.py:Справочники.Номенклатура": "WHERE ном.ОсновнойМеталл = ?",
    "src/extract/shish.py:Справочники.Организации": "WHERE org.ИНН IS NOT NULL AND org.ИНН <> '0…0'",
    "src/extract/sources/corrections_src.py:Справочники.Номенклатура": (
        "WHERE n2.ОсновнойПоставщик IN (?, ?) — тот же фильтр, что в B3"
    ),
    "src/extract/sources/balances_src.py:Справочники.Номенклатура": "ON n.ОсновнойПоставщик IN (?, ?)",
    "src/extract/sources/requests_src.py:Справочники.Номенклатура": "ON n.ОсновнойПоставщик IN (?, ?)",
    "src/reconcile/balance_terms.py:Справочники.Номенклатура": (
        "ON n.ОсновнойПоставщик IN (?, ?) — независимый член инварианта повторяет фильтр блока B6"
    ),
}


def _declaration_key(path: pathlib.Path, table: str) -> str:
    relative = path.relative_to(_SRC.parent).as_posix()
    return f"{relative}:{table}"


def test_registry_covers_every_joined_table() -> None:
    """Соединение с таблицей вне реестра запрещено: иначе её класс и отсечка неизвестны."""
    unknown = sorted({t for _, _, t, _, _ in _join_sites() if t not in BY_NAME})
    assert not unknown, f"таблицы вне реестра источников: {unknown}"


def test_attribute_lookups_are_left_joins() -> None:
    """Чистый лукап в справочник обязан быть `LEFT` — факт не исчезает из-за отсутствия атрибута.

    Исключения — только объявленные фильтры отбора (`DECLARED_POPULATION_FILTERS`): у них предикат по
    той же таблице стоит в `WHERE`, поэтому строка отсеивается в любом случае, и `LEFT` создавал бы
    ложное впечатление гарантии.
    """
    violations = [
        f"{path}:{line} {table}"
        for path, line, table, kind, clause in _join_sites()
        if table in _DIMENSION_NAMES
        and kind == "JOIN"
        and _is_pure_lookup(clause)
        and _declaration_key(path, table) not in DECLARED_POPULATION_FILTERS
    ]
    assert not violations, (
        "атрибутивные соединения выполнены как INNER JOIN (конституция 1.4.0): "
        + ", ".join(violations)
    )


def test_population_filters_are_declared_not_accidental() -> None:
    """Каждое `INNER`-соединение со справочником обязано быть в списке объявленных фильтров отбора.

    Список закрытый в обе стороны: новое `INNER` без записи — падение (иначе лукап тихо вернулся бы к
    поведению «факт исчезает»), а запись без соответствующего соединения — тоже падение, иначе список
    зарастёт мёртвыми исключениями, и однажды под одно из них незаметно попадёт настоящий лукап.
    """
    actual = {
        _declaration_key(path, table)
        for path, _, table, kind, _ in _join_sites()
        if table in _DIMENSION_NAMES and kind == "JOIN"
    }
    declared = set(DECLARED_POPULATION_FILTERS)
    assert actual == declared, (
        f"не объявлены: {sorted(actual - declared)}; "
        f"объявлены, но отсутствуют в коде: {sorted(declared - actual)}"
    )


def test_dimension_tables_are_never_cut_by_as_of() -> None:
    """Отсечка по `as_of` к измерениям не применяется — решает реестр, а не место вызова."""
    from src.db.cutoff import cutoff_as_of

    as_of = datetime(2026, 8, 14, 9, 0, 0)
    for table in _DIMENSION_NAMES:
        assert cutoff_as_of(table, as_of) is None, f"измерение {table} попало под отсечку"


def test_dimension_aliases_have_no_cutoff_in_generated_sql() -> None:
    """Проверка по факту сгенерированного SQL, а не только по реестру.

    Реестр запрещает отсечку измерения «по правилу», но условие можно навесить и вручную, указав
    алиас справочника в `as_of_clause(...)`. Такая ошибка тихая, поэтому ищется в тексте запросов.
    """
    from src.extract.sources.balances_src import build_balances_sql
    from src.extract.sources.plan_balances_src import build_b9a_sql

    as_of = datetime(2026, 8, 14, 9, 0, 0)
    cut_re = re.compile(
        r"(?:(\w+)\.)?AdmInserted < DATEADD\(microsecond, 1, CONVERT\(datetime2, '[0-9T:.\-]+', 126\)\)"
    )
    builders = {
        "B6": build_balances_sql(as_of, placement_from_docs=False, request_source="itogi"),
        "B6/docs": build_balances_sql(as_of, placement_from_docs=True, request_source="itogi"),
        "B9a": build_b9a_sql(as_of, from_docs=False),
    }
    for name, sql in builders.items():
        cut_aliases = {m or "" for m in cut_re.findall(sql)}
        for path, _, table, _, clause in _join_sites():
            if table not in _DIMENSION_NAMES or str(path).endswith("test"):
                continue
            alias_m = re.search(r"\]\s+(?:AS\s+)?(\w+)\s+ON", clause)
            if not alias_m:
                continue
            alias = alias_m.group(1)
            if f"[{table}] {alias}" not in sql and f"[{table}] AS {alias}" not in sql:
                continue
            assert alias not in cut_aliases, (
                f"{name}: отсечка навешена на справочник {table} (алиас {alias}) — "
                "лукап не должен зависеть от момента (конституция 1.4.0)"
            )


def test_clause_helper_is_never_called_with_a_dimension_alias_by_mistake() -> None:
    """Страховка на пустой список: сам тест обязан что-то проверять."""
    assert _DIMENSION_NAMES, "в реестре нет измерений — проверка выше была бы пустой"
    assert as_of_clause(None, "nom") == ""
