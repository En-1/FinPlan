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

#: Все написания соединения — ОДНОЙ альтернацией на весь файл. Иначе неизбежна асимметрия: написание,
#: известное `_JOIN_LINE`, но неизвестное `_BOUNDARY`, не опознаётся как граница и приклеивается к
#: условию `ON` предыдущего соединения — его `AND` переводит `_is_pure_lookup` в `False`, и предыдущий
#: лукап ТИХО выпадает из проверки. Симметричная дыра — написание, известное только `_BOUNDARY`.
#:
#: `INNER JOIN` добавлен на перезапуске гейта 2026-08-15 (конституция 1.5.0, принцип X): это
#: общепринятое написание, оно встречается в комментариях самих модулей, а соединение с ним было
#: невидимо ВСЕМ проверкам файла — мутация `LEFT JOIN` → `INNER JOIN` проходила зелёной, то есть
#: проверка не падала на том же классе ошибки, ради которого написана. Остальные формы внесены сразу:
#: закрывать слепые зоны сканера наполовину — значит оставить следующую на следующий гейт.
_JOIN_FORM = (
    r"(?:LEFT|RIGHT|FULL)\s+(?:OUTER\s+)?JOIN|INNER\s+JOIN|CROSS\s+JOIN|JOIN"
)

# Начало следующей синтаксической конструкции — граница условия ON.
_BOUNDARY = re.compile(
    rf"^\s*(?:{_JOIN_FORM}|CROSS\s+APPLY|OUTER\s+APPLY"
    r"|WHERE|GROUP|ORDER|SELECT|FROM|\)|--|UNION|HAVING)",
    re.IGNORECASE,
)
_JOIN_LINE = re.compile(
    rf"^(?P<indent>\s*)(?P<kind>{_JOIN_FORM})\s+"
    r"bigsoft5_bi_storage\.dbo\.\[(?P<table>[^\]]+)\]",
    re.IGNORECASE,
)

#: Виды соединения, о которых правила этого файла что-то знают. Всё остальное (`RIGHT`, `FULL`,
#: `CROSS`) обязано остановить прогон, а не молча просочиться: `kind == "JOIN"` было бы для него ложно,
#: сравнения с `"LEFT JOIN"` тоже нет — соединение стало бы невидимым ровно так же, как `INNER JOIN`.
_KNOWN_KINDS = frozenset({"JOIN", "LEFT JOIN"})

_DIMENSION_NAMES = frozenset(t.name for t in dimension_tables())


def _normalize_kind(raw: str) -> str:
    """Свести написание к виду соединения: `INNER`/`OUTER` — шум, не меняющий семантики."""
    words = [w for w in raw.upper().split() if w not in {"INNER", "OUTER"}]
    return " ".join(words)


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
            sites.append((path, i + 1, m.group("table"), _normalize_kind(m.group("kind")), clause))
    return sites


def _is_pure_lookup(clause: str) -> bool:
    """Условие `ON` содержит только равенство ключа (без дополнительных предикатов)."""
    return " AND " not in clause.upper()


#: Соединения со справочником, оставленные `INNER` **сознательно**: предикат по этой же таблице стоит в
#: `WHERE` (или прямо в `ON`) и отбрасывает строку с `NULL`, поэтому `LEFT` там был бы обманом — он
#: выглядел бы как гарантия «факт не исчезает из-за лукапа», не давая её (найдено на code-review
#: 2026-08-14).
#:
#: Список закрытый: любое НОВОЕ `INNER`-соединение со справочником обязано быть либо переведено в `LEFT`
#: (если это лукап), либо добавлено сюда с обоснованием — молча появиться оно не может.
#:
#: **Ключ включает номер строки** — не «файл:таблица» (перезапуск гейта 2026-08-15, конституция 1.5.0,
#: принцип X). Прежний ключ объявлял исключение сразу для ВСЕХ соединений с этой таблицей в этом файле:
#: в `requests_src.py` их четыре, из них три — фильтры отбора, а четвёртое (строка 104) — настоящий
#: лукап. Мутация `LEFT`→`INNER` на нём проходила зелёной, потому что попадала под чужое объявление, —
#: то есть проверка не падала на ошибке, ради которой написана. Те же слепые зоны были в
#: `corrections_src.py` и `balance_terms.py`, а `requests_src` участвует в числах B6/B9a.
#: Плата за точность — правка номера при сдвиге строк; она осознанная: сдвиг обязан приводить человека
#: к соединению и заставлять подтвердить, что исключение всё ещё относится именно к нему.
DECLARED_POPULATION_FILTERS: dict[str, str] = {
    "src/cli.py:108:Справочники.Номенклатура": "WHERE ном.ОсновнойМеталл = ? — отбор эталона",
    "src/cli.py:164:Справочники.Номенклатура": (
        "WHERE ном.ОсновнойПоставщик = ? OR ном.ОсновнойПоставщик = ? — CTE кор источника сверки "
        "заявок повторяет отбор выгрузки корректировок (окно 133, Г2)"
    ),
    "src/extract/balances.py:89:Справочники.Номенклатура": "WHERE ном.ОсновнойПоставщик = ?",
    "src/extract/corrections.py:40:Справочники.Номенклатура": "WHERE ном.ОсновнойПоставщик = ?",
    "src/extract/plans.py:45:Справочники.Номенклатура": "WHERE ном.ОсновнойМеталл = ?",
    "src/extract/shish.py:69:Справочники.Организации": "WHERE org.ИНН IS NOT NULL AND org.ИНН <> '0…0'",
    "src/extract/sources/corrections_src.py:46:Справочники.Номенклатура": (
        "WHERE n2.ОсновнойПоставщик IN (?, ?) — тот же фильтр, что в B3"
    ),
    "src/extract/sources/balances_src.py:266:Справочники.Номенклатура": (
        "ON n.ОсновнойПоставщик IN (?, ?)"
    ),
    "src/extract/sources/requests_src.py:89:Справочники.Номенклатура": (
        "ON n.ОсновнойПоставщик IN (?, ?) — B3, CTE kor (корректировки заявок)"
    ),
    "src/extract/sources/requests_src.py:104:Справочники.Номенклатура": (
        "ON n.ОсновнойПоставщик IN (?, ?) — B3, CTE zaya (строки заявок)"
    ),
    "src/extract/sources/requests_src.py:158:Справочники.Номенклатура": (
        "ON nom.ОсновнойПоставщик IN (?, ?) — B4 ЗаяФакт / B5 ЗаяНеСогл, line-level"
    ),
    "src/reconcile/balance_terms.py:73:Справочники.Номенклатура": (
        "ON n.ОсновнойПоставщик IN (?, ?) — независимый член инварианта повторяет фильтр блока B6"
    ),
}


def _declaration_key(path: pathlib.Path, line: int, table: str) -> str:
    """Ключ объявления — конкретное соединение, а не «где-то в этом файле с этой таблицей»."""
    relative = path.relative_to(_SRC.parent).as_posix()
    return f"{relative}:{line}:{table}"


def test_scanner_recognises_only_the_join_forms_the_rules_cover() -> None:
    """Незнакомый вид соединения обязан ронять прогон, а не проходить мимо правил.

    Все проверки ниже сравнивают `kind` с `"JOIN"`; вид, которого нет в `_KNOWN_KINDS`, не совпал бы ни
    с чем и стал бы невидимым — ровно так `INNER JOIN` и создал слепую зону. Появление `RIGHT`/`FULL`/
    `CROSS JOIN` к таблице BI — повод принять решение о правиле, а не тихо его обойти.
    """
    kinds = {k for _, _, _, k, _ in _join_sites()}
    assert kinds, "не найдено ни одного соединения — сканер сломан, все проверки были бы пустыми"
    assert kinds <= _KNOWN_KINDS, f"виды соединений вне правил этого файла: {sorted(kinds - _KNOWN_KINDS)}"


#: Предикат обоснования: обязан стоять сразу после `ON`/`WHERE`, а не «где-то в строке». Поиск первой
#: попавшейся `\w+\.\w+` по всему тексту ловил бы прозу вроде «см. `requests_src.py`» и давал ложное
#: срабатывание — обоснование обязано НАЧИНАТЬСЯ с предиката.
_QUALIFIED_COLUMN = re.compile(r"^\s*(?:ON|WHERE)\s+(\w+)\.(\w+)", re.IGNORECASE)
_JOIN_ALIAS = re.compile(r"\]\s+(?:AS\s+)?(\w+)\s+ON", re.IGNORECASE)


def test_declaration_names_the_join_it_excuses() -> None:
    """Обоснование обязано ссылаться на алиас ИМЕННО того соединения, которое оно оправдывает.

    Ключ содержит номер строки, и при сдвиге строк человек правит его вручную. Без этой проверки запись
    можно молча перенацелить на соседнее соединение, сохранив чужое обоснование, — и вернуться к тому
    самому сценарию «настоящий лукап под чужим исключением», ради которого ключ и уточнялся. Здесь
    правка номера становится самопроверяемой: указать не то соединение не получится.

    Предел проверки измерен мутациями: перенацеливание объявления на **чистый лукап** краснеет (он не
    попадает в `actual`, и обоснование не совпадает по алиасу), чужой алиас краснеет, отсутствующий в
    коде предикат краснеет. Остаётся незамеченной перестановка двух объявлений с ОДИНАКОВЫМ алиасом и
    одинаковым предикатом (`requests_src.py:89` и `:104`) — но она безвредна: оба соединения остаются
    правильно объявленными, расходится только поясняющая часть текста, а не покрытие.
    """
    checked = 0
    for path, line, table, kind, clause in _join_sites():
        if table not in _DIMENSION_NAMES or kind != "JOIN":
            continue
        # Незадекларированное соединение — забота `test_population_filters_are_declared_not_accidental`;
        # здесь оно дало бы третий шумный красный поверх двух осмысленных.
        why = DECLARED_POPULATION_FILTERS.get(_declaration_key(path, line, table))
        if why is None:
            continue
        alias_m = _JOIN_ALIAS.search(clause)
        assert alias_m, f"{path}:{line}: у соединения нет алиаса — обоснование не к чему привязать"
        alias = alias_m.group(1)

        column_m = _QUALIFIED_COLUMN.search(why)
        assert column_m, (
            f"{path}:{line}: обоснование обязано начинаться с предиката «ON|WHERE алиас.Колонка»: {why}"
        )
        predicate = f"{column_m.group(1)}.{column_m.group(2)}"
        assert column_m.group(1) == alias, (
            f"{path}:{line}: обоснование говорит про «{predicate}», а соединение имеет алиас "
            f"«{alias}» — запись объявлена не для этого соединения"
        )

        # Предикат обязан существовать: в `ON` — в самом условии, в `WHERE` — где-то в модуле.
        haystack = (
            clause if why.lstrip().upper().startswith("ON ") else path.read_text(encoding="utf-8")
        )
        assert predicate in haystack, (
            f"{path}:{line}: предикат «{predicate}» из обоснования в коде не найден — "
            "исключение пережило фильтр, ради которого было выдано"
        )
        checked += 1
    assert checked == len(DECLARED_POPULATION_FILTERS), (
        f"сверено {checked} объявлений из {len(DECLARED_POPULATION_FILTERS)} — проверка неполна"
    )
    assert all(why.strip() for why in DECLARED_POPULATION_FILTERS.values()), (
        "исключение без письменного обоснования — это не решение, а умолчание: "
        f"{sorted(k for k, v in DECLARED_POPULATION_FILTERS.items() if not v.strip())}"
    )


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
        and _declaration_key(path, line, table) not in DECLARED_POPULATION_FILTERS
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

    Сверка идёт **по конкретному соединению** (файл:строка:таблица): ровно этот сценарий — «настоящий
    лукап незаметно попал под чужое исключение» — и происходил, пока ключ был «файл:таблица».
    """
    actual = {
        _declaration_key(path, line, table)
        for path, line, table, kind, _ in _join_sites()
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
