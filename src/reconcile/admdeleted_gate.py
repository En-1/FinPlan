"""Гейт `AdmDeleted`: где колонка есть по схеме — фильтр обязателен (FR-018).

BI-реплика хранит мягко удалённые строки. Забытый фильтр `AdmDeleted IS NULL` **не падает** — он
двоит строки и завышает суммы, то есть относится к тому же классу дефектов, что и потерянная отсечка:
числа меняются молча. Правило нарушалось дважды (`docs/handover-2026-08-14.md`), поэтому проверяется
кодом, а не ревью.

## Почему наличие колонки берётся из схемы, а не из списка в коде

Колонка есть **не у всех** таблиц, и закономерность неочевидна (замер 2026-08-14 по
`INFORMATION_SCHEMA`):

| Есть `AdmDeleted` | Нет `AdmDeleted` |
|---|---|
| табличные части (`Документы.Заявка.Товары`, `Документы.План.Товары`) | **шапки** документов (`Документы.Заявка`, `Документы.План`) |
| таблицы регистров (`.Итоги`, `.Обороты`, движения) | справочники (`Номенклатура`, `АналитическиеГруппы`, `НоменклатурныеГруппы`, …) |

Второй список в коде неизбежно разъедется со схемой, а цена расхождения несимметрична: лишний фильтр
падает громко (`Invalid column name`), забытый — тихо искажает числа. Поэтому источник правды —
схема.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_TABLE_RE = re.compile(
    r"bigsoft5_bi_storage\.dbo\.\[(?P<table>[^\]]+)\]\s*(?:AS\s+)?(?P<alias>[A-Za-zА-Яа-я_][\w]*)?",
)

# Слова, которые не могут быть алиасом: иначе `[T] JOIN ...` дало бы алиас «JOIN».
_KEYWORDS = frozenset(
    {
        "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "WHERE", "ON", "GROUP", "ORDER",
        "SELECT", "FROM", "AND", "OR", "UNION", "HAVING", "AS", "WITH",
    }
)


@dataclass(frozen=True)
class SoftDeleteViolation:
    """Обращение к таблице с колонкой `AdmDeleted` без фильтра по ней."""

    query: str
    table: str
    alias: str

    def __str__(self) -> str:
        where = f"{self.alias}.AdmDeleted IS NULL" if self.alias else "AdmDeleted IS NULL"
        return f"{self.query}: [{self.table}] — нет фильтра `{where}`"


def _alias_of(match: re.Match[str]) -> str:
    alias = match.group("alias") or ""
    return "" if alias.upper() in _KEYWORDS else alias


def referenced_tables(sql: str) -> set[tuple[str, str]]:
    """Пары `(таблица, алиас)`, к которым обращается запрос (алиас `''` — обращение без алиаса)."""
    return {(m.group("table"), _alias_of(m)) for m in _TABLE_RE.finditer(sql)}


def check_query(
    name: str, sql: str, tables_with_column: frozenset[str]
) -> list[SoftDeleteViolation]:
    """Нарушения гейта в одном запросе.

    Фильтр засчитывается, если в тексте есть `<алиас>.AdmDeleted IS NULL` (или `AdmDeleted IS NULL`
    для обращения без алиаса). Проверка текстовая — как и вся эта защита: она ловит **пропуск**
    фильтра, а не доказывает корректность его размещения.
    """
    normalized = " ".join(sql.split())
    violations: list[SoftDeleteViolation] = []
    for table, alias in sorted(referenced_tables(sql)):
        if table not in tables_with_column:
            continue
        if not _has_filter(normalized, alias):
            violations.append(SoftDeleteViolation(query=name, table=table, alias=alias))
    return violations


def _has_filter(normalized_sql: str, alias: str) -> bool:
    """Есть ли в запросе фильтр `AdmDeleted IS NULL` **именно для этого** обращения.

    Для таблицы без алиаса нужен фильтр без префикса, и искать его подстрокой нельзя: `AdmDeleted IS
    NULL` входит в `зт.AdmDeleted IS NULL` как часть. В запросе с несколькими таблицами гейт засчитал бы
    фильтр соседа и промолчал — ровно тот тихий класс дефектов, ради которого он и написан (найдено на
    code-review). Отрицательный просмотр назад отсекает и точку, и букву перед именем колонки.
    """
    prefix = re.escape(alias) + r"\." if alias else ""
    pattern = rf"(?<![\w.]){prefix}AdmDeleted\s+IS\s+NULL"
    return re.search(pattern, normalized_sql, re.IGNORECASE) is not None


def check_queries(
    queries: dict[str, str], tables_with_column: frozenset[str]
) -> list[SoftDeleteViolation]:
    """Нарушения по набору запросов — отсортированы, чтобы вывод гейта был воспроизводим."""
    result: list[SoftDeleteViolation] = []
    for name in sorted(queries):
        result.extend(check_query(name, queries[name], tables_with_column))
    return result
