"""Гейт «вычитаемое не отсечено строже уменьшаемого» — FR-035, SC-013, REQ-A4.

Ключевой тест — `test_gate_fails_on_artificially_truncated_subtrahend`: гейт, который не падает на
искусственно урезанном вычитаемом, не является страховочной сетью. Второй по важности —
`test_gate_reproduces_the_measured_defect_of_the_min_rule`: он воспроизводит именно тот дефект, из-за
которого правило `as_of = MIN` было отменено (рост B6 на +1 371 шт).
"""

from __future__ import annotations

import ast
import functools
import pathlib
from datetime import datetime, timedelta

import pytest

from src.models.errors import CutoffOrderError
from src.reconcile.cutoff_gate import (
    assert_cutoff_order,
    check_cutoff_order,
    formulas_for,
)

SNAPSHOT = "РегистрыНакопления.ОстаткиЗаявок.Итоги"
PLACEMENT = "РегистрыНакопления.РазмещениеВПланы.Обороты"
RESERVE = "РегистрыНакопления.РезервированиеТоваровСоСклада"
REQUEST_ITEMS = "Документы.Заявка.Товары"
CORRECTION_ITEMS = "Документы.КорректировкаЗаявки.Товары"
PLAN_ITEMS = "Документы.План.Товары"

# Реальная картина батча 2026-08-06: снимок 08:04:53, upsert-агрегат 08:05:19, движения резерва 07:58.
SNAPSHOT_AT = datetime(2026, 8, 6, 8, 4, 53)
PLACEMENT_AT = datetime(2026, 8, 6, 8, 5, 19)
RESERVE_AT = datetime(2026, 8, 6, 7, 58, 10)
DOCS_AT = datetime(2026, 8, 6, 11, 37, 10)

WATERMARKS = {
    SNAPSHOT: SNAPSHOT_AT,
    PLACEMENT: PLACEMENT_AT,
    RESERVE: RESERVE_AT,
    REQUEST_ITEMS: DOCS_AT,
    CORRECTION_ITEMS: DOCS_AT,
    PLAN_ITEMS: DOCS_AT,
    "Документы.План": DOCS_AT,
    "РегистрыНакопления.ОстаткиЗаявок": DOCS_AT,
}

FORMULAS = formulas_for(placement_from_docs=False, request_source="itogi")

AS_OF_MAX = PLACEMENT_AT                      # действующее правило: MAX не-откатываемых
AS_OF_MIN = RESERVE_AT                        # отменённое правило: MIN фактовых


def test_gate_passes_under_the_max_rule() -> None:
    """При `as_of = MAX(watermark)` не-откатываемых правило 13 выполняется автоматически."""
    assert check_cutoff_order(FORMULAS, AS_OF_MAX, WATERMARKS) == ()
    assert_cutoff_order(FORMULAS, AS_OF_MAX, WATERMARKS)  # не поднимает


def test_gate_reproduces_the_measured_defect_of_the_min_rule() -> None:
    """`as_of = MIN` режет вычитаемое строже базы-снимка — измеренный дефект (+1 371 шт по B6)."""
    violations = check_cutoff_order(FORMULAS, AS_OF_MIN, WATERMARKS)
    assert violations, "гейт обязан ловить именно эту конфигурацию — иначе он бесполезен"
    b6 = [v for v in violations if v.block == "B6"]
    assert b6 and b6[0].minuend == SNAPSHOT
    assert {v.subtrahend for v in b6} == {REQUEST_ITEMS}, (
        "движения резерва на этом as_of строк не теряют (их батч прошёл раньше), а .Обороты в "
        "действующем реестре не отсекается вовсе — остаётся отсечка kamap, и она реальна: "
        "сопоставление ключей резерва теряло бы строки заявок, загруженные после as_of"
    )


def test_no_violation_when_the_filter_removes_nothing() -> None:
    """Гейт не «кричит волк»: у движений резерва отсечка есть, но строк новее неё в таблице нет."""
    violations = check_cutoff_order(
        (formulas_for(placement_from_docs=False, request_source="itogi")[0],),
        AS_OF_MIN,
        {**WATERMARKS, REQUEST_ITEMS: AS_OF_MIN},
    )
    assert violations == (), "остаточный разрыв источника — не дефект отсечки (FR-036)"


def test_cutoff_as_of_rejects_a_table_outside_the_registry() -> None:
    """Единая точка правды об отсечке: неизвестная таблица роняет прогон, а не «читается целиком»."""
    from src.db.cutoff import cutoff_as_of
    from src.models.errors import FreshnessError

    assert cutoff_as_of(RESERVE, AS_OF_MAX) == AS_OF_MAX
    assert cutoff_as_of(PLACEMENT, AS_OF_MAX) is None, "upsert-агрегат не отсекается"
    with pytest.raises(FreshnessError, match="отсутствует в реестре"):
        cutoff_as_of("РегистрыНакопления.РазмещениеВПлаы.Обороты", AS_OF_MAX)
    with pytest.raises(CutoffOrderError, match="строже уменьшаемого"):
        assert_cutoff_order(FORMULAS, AS_OF_MIN, WATERMARKS)


def test_gate_fails_on_artificially_truncated_subtrahend() -> None:
    """SC-013: искусственно урезанное вычитаемое ОБЯЗАНО ронять прогон (не предупреждение)."""
    truncated = {RESERVE: AS_OF_MAX - timedelta(minutes=30)}
    violations = check_cutoff_order(FORMULAS, AS_OF_MAX, WATERMARKS, applied=truncated)
    assert [v.subtrahend for v in violations] == [RESERVE]
    assert violations[0].loss_seconds > 0
    with pytest.raises(CutoffOrderError) as exc:
        assert_cutoff_order(FORMULAS, AS_OF_MAX, WATERMARKS, applied=truncated)
    assert RESERVE in str(exc.value)
    assert "B6" in str(exc.value)


def test_truncating_the_non_rollbackable_aggregate_is_caught() -> None:
    """Отсечка upsert-агрегата — ровно тот механизм, что искажал B6; гейт обязан её ловить."""
    violations = check_cutoff_order(
        FORMULAS, AS_OF_MAX, WATERMARKS, applied={PLACEMENT: SNAPSHOT_AT - timedelta(seconds=1)}
    )
    assert [v.subtrahend for v in violations] == [PLACEMENT]


def test_latest_policy_has_nothing_to_check() -> None:
    """В `latest` отсечки нет вовсе — значит и удалять строки вычитаемого нечем."""
    assert check_cutoff_order(FORMULAS, None, WATERMARKS) == ()


def test_unmeasured_table_is_a_failure_not_silence() -> None:
    """Нет замера — гейт «есть, но не работает». Это отказ, а не тишина (найдено на code-review)."""
    with pytest.raises(CutoffOrderError, match="нет замера свежести"):
        check_cutoff_order(FORMULAS, AS_OF_MAX, {})


def test_unknown_table_name_cannot_silently_disable_the_gate() -> None:
    """Опечатка в имени не должна выглядеть как «класс запрещает отсечку» — обязан быть отказ."""
    from src.models.errors import FreshnessError
    from src.reconcile.cutoff_gate import SubtractionFormula

    broken = (
        SubtractionFormula(
            block="B6", description="опечатка в имени вычитаемого",
            minuend=(SNAPSHOT,), subtrahend=("РегистрыНакопления.Опечатка",),
        ),
    )
    with pytest.raises(FreshnessError, match="отсутствует в реестре"):
        check_cutoff_order(broken, AS_OF_MAX, {**WATERMARKS, "РегистрыНакопления.Опечатка": DOCS_AT})


def test_formulas_follow_the_selected_sources() -> None:
    """Объявление формул обязано отражать фактически выбранные источники прогона."""
    docs = formulas_for(placement_from_docs=True, request_source="itogi")
    b9a_docs = next(f for f in docs if f.block == "B9a")
    assert b9a_docs.minuend == (PLAN_ITEMS, "Документы.План")
    assert b9a_docs.subtrahend == (PLACEMENT,)

    reg = formulas_for(placement_from_docs=False, request_source="moves")
    b6_moves = next(f for f in reg if f.block == "B6")
    assert b6_moves.minuend == ("РегистрыНакопления.ОстаткиЗаявок",)

    b5 = next(f for f in reg if f.block == "B5")
    assert b5.subtrahend == (CORRECTION_ITEMS,)


# --- Гейт обязан СТОЯТЬ на каждом пути данных (конституция 1.5.0, принцип X) ------------------------

#: Команды `cli`, строящие числа отчёта, — гейт обязан стоять в каждой до тяжёлых запросов.
#: `build-report` — исторический путь, `capture` — действующий после этапа 2.5.
_GATED_COMMANDS = ("build_report_cmd", "capture_cmd")

#: Команды, которые вызывают `build_tab`, но гейт им НЕ нужен — с письменным обоснованием, как в
#: `DECLARED_POPULATION_FILTERS`. Список закрытый в обе стороны: новая команда с `build_tab` обязана
#: быть либо в `_GATED_COMMANDS`, либо здесь. Молча появиться она не может — ровно этим дефектом
#: («добавлен путь данных, гейт не подключён») и был вызван первый заход этапа 2.5.
_GATE_NOT_REQUIRED: dict[str, str] = {
    "capture_verify_cmd": (
        "живая сторона читается на `as_of` УЖЕ принятой версии, а её захват гейт прошёл; watermark'и "
        "только растут, поэтому задним числом порядок отсечки испортиться не может. Свежесть здесь "
        "вообще не снимается — гейту нечего было бы сравнивать без лишних запросов к BI."
    ),
}

#: Модуль, из которого имя гейта обязано приходить: локальный `def assert_cutoff_order` или импорт из
#: другого места прошли бы проверки ниже, не давая гейта.
_GATE_MODULE = "src.reconcile.cutoff_gate"
_GATE_NAME = "assert_cutoff_order"
_HEAVY_CALL = "build_tab"

#: Путь от `__file__`, а не от рабочего каталога: прогон из `tests/` иначе падал бы «файла нет».
_CLI = pathlib.Path(__file__).resolve().parents[2] / "src" / "cli.py"


@functools.lru_cache(maxsize=1)
def _cli_tree() -> ast.Module:
    """Разбор `src/cli.py` — один раз на модуль, а не на каждый параметризованный случай."""
    return ast.parse(_CLI.read_text(encoding="utf-8"))


def _command_body(name: str) -> ast.FunctionDef:
    func = next(
        (
            node
            for node in ast.walk(_cli_tree())
            if isinstance(node, ast.FunctionDef) and node.name == name
        ),
        None,
    )
    assert func is not None, f"в src/cli.py нет команды {name} — её переименовали или удалили"
    return func


def _callee_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):  # `cutoff_gate.assert_cutoff_order(...)`
        return node.attr
    return None


#: Операторы, внутрь которых заходить НЕЛЬЗЯ: вызов гейта под условием, в цикле, в `try` или во
#: вложенном `def` — это отсутствие гейта на пути исполнения. Проверено мутацией: обёртка вызова в
#: `if <никогда не истинно>:` обязана краснеть, а поиск по всему дереву (`ast.walk` от тела команды)
#: объявлял её зелёной — текст в файле остаётся, гейт исчезает.
_CONTROL_FLOW = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.Match,
    ast.FunctionDef, ast.AsyncFunctionDef,
)


def _direct_statements(body: list[ast.stmt]) -> list[ast.stmt]:
    """Операторы на «прямой линии» команды: тело плюс тела `with` (соединение с БД).

    В `with` спускаемся — это не ветвление: тело выполняется безусловно. Всё из `_CONTROL_FLOW`
    отбрасывается целиком вместе с содержимым.
    """
    direct: list[ast.stmt] = []
    for stmt in body:
        if isinstance(stmt, ast.With | ast.AsyncWith):
            direct.extend(_direct_statements(stmt.body))
        elif not isinstance(stmt, _CONTROL_FLOW):
            direct.append(stmt)
    return direct


def _direct_call_lines(func: ast.FunctionDef, callee: str) -> list[int]:
    """Строки безусловных вызовов `callee` в теле команды."""
    return sorted(
        stmt.lineno
        for stmt in _direct_statements(func.body)
        for node in ast.walk(stmt)
        if isinstance(node, ast.Call) and _callee_name(node.func) == callee
    )


def _mentions_name(func: ast.FunctionDef, name: str) -> bool:
    """Имя УПОМИНАЕТСЯ в функции: вызов, ссылка или импорт.

    Для поиска путей данных нужен самый широкий обход. Вызов под `if` — всё равно путь данных. Больше
    того, искать `ast.Call` недостаточно: `fn = build_tab` с последующим `fn(...)` вызова с этим именем
    не содержит, и список путей данных снова оказался бы открытым (найдено на `/speckit-review`).
    Поэтому решение о гейте требуется от любой команды, которая имя вообще упомянула.
    """
    for node in ast.walk(func):
        if isinstance(node, ast.Name) and node.id == name:
            return True
        if isinstance(node, ast.Attribute) and node.attr == name:
            return True
        if isinstance(node, ast.ImportFrom | ast.Import) and any(
            alias.name == name or alias.asname == name for alias in node.names
        ):
            return True
    return False


@pytest.mark.parametrize("command", _GATED_COMMANDS)
def test_cutoff_gate_is_wired_into_every_command_that_builds_numbers(command: str) -> None:
    """Проверка по исходнику: вызов `assert_cutoff_order` присутствует в теле команды.

    Тесты выше доказывают, что гейт **умеет** падать; они ничего не говорят о том, что он **стоит** на
    пути данных. Ровно этот разрыв и был дефектом: в первом заходе этапа 2.5 гейт не стоял на новом
    пути (`capture`), и версия вышла бы систематически завышенной — при полностью зелёном наборе. После
    правки он стоит, но не удержан ничем: мутация «заменить вызов на `pass`» проходила зелёной на всех
    303 тестах, то есть проверки его присутствия не существовало (конституция 1.5.0, принцип X).

    Механизм — разбор исходника, а не прогон команды с подменёнными зависимостями: подмена соединения,
    справочника групп, чтения BI и хранилища проверяла бы поведение моков, а факт вызова — косвенно.
    Тот же приём уже применён в `tests/unit/test_channels.py` для полноты классификатора каналов.
    """
    func = _command_body(command)
    gate_lines = _direct_call_lines(func, _GATE_NAME)
    assert gate_lines, (
        f"в {command} нет безусловного вызова {_GATE_NAME}: гейт «вычитаемое не отсечено строже "
        "уменьшаемого» (FR-035, конституция IX) не стоит на этом пути данных"
    )


@pytest.mark.parametrize("command", _GATED_COMMANDS)
def test_cutoff_gate_stands_before_the_heavy_queries(command: str) -> None:
    """Гейт обязан стоять ДО `build_tab`: иначе он ловит дефект после нескольких минут чтения BI.

    Порядок — часть требования, а не стиль: смысл гейта в том, чтобы не считать заведомо завышенный
    результат, а в `capture` — ещё и не создавать версию, объявленную неизменяемой.
    """
    func = _command_body(command)
    gate_lines = _direct_call_lines(func, _GATE_NAME)
    tab_lines = _direct_call_lines(func, _HEAVY_CALL)
    assert gate_lines and tab_lines, "не найдены опорные вызовы — проверка была бы пустой"
    assert max(gate_lines) < min(tab_lines), (
        f"в {command} гейт отсечки стоит после {_HEAVY_CALL} — дефект был бы найден уже после "
        "чтения BI"
    )


def test_no_data_path_can_appear_without_a_decision_about_the_gate() -> None:
    """Список путей данных закрыт **со стороны кода**: новая команда с `build_tab` не пройдёт молча.

    Без этой проверки `_GATED_COMMANDS` — просто перечень уже исправленных мест: он ничего не говорит о
    команде, которую добавят завтра. А именно так дефект и возник — путь данных появился, гейт к нему
    не подключили, набор остался зелёным. Решение обязано быть принято письменно: команда либо под
    гейтом, либо в `_GATE_NOT_REQUIRED` с обоснованием.

    **Допущение, которое здесь принято:** путь данных опознаётся по `build_tab` и только в
    `src/cli.py` — на сегодня это полно (других входов в чтение BI из CLI нет, `@cli.command` вне этого
    файла тоже нет). Команда, читающая BI мимо `build_tab`, под проверку не попадёт: появится такой
    вход — расширять надо здесь, а не считать список закрытым по инерции.
    """
    callers = {
        func.name
        for func in ast.walk(_cli_tree())
        if isinstance(func, ast.FunctionDef) and _mentions_name(func, _HEAVY_CALL)
    }
    assert callers, f"в src/cli.py не найдено вызовов {_HEAVY_CALL} — проверка была бы пустой"
    decided = set(_GATED_COMMANDS) | set(_GATE_NOT_REQUIRED)
    assert callers == decided, (
        f"о гейте отсечки не принято решение: {sorted(callers - decided)}; "
        f"решение есть, а команды нет: {sorted(decided - callers)}"
    )
    assert all(why.strip() for why in _GATE_NOT_REQUIRED.values()), (
        "исключение без письменного обоснования — это не решение, а умолчание: "
        f"{sorted(k for k, v in _GATE_NOT_REQUIRED.items() if not v.strip())}"
    )


def test_the_gated_call_is_the_real_one() -> None:
    """Имя `assert_cutoff_order` в команде обязано быть связано с настоящим модулем гейта.

    Проверки выше ищут имя в исходнике. Локальная заглушка `def assert_cutoff_order(...): pass` или
    импорт из другого модуля прошли бы их, не дав гейта, — то есть проверка снова была бы формальной.
    """
    from src.reconcile import cutoff_gate

    assert callable(cutoff_gate.assert_cutoff_order)
    assert _GATED_COMMANDS, "список команд пуст — проверки выше были бы пустыми"

    shadowed = [
        node.name
        for node in ast.walk(_cli_tree())
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == _GATE_NAME
    ]
    assert not shadowed, f"в src/cli.py имя {_GATE_NAME} переопределено локально — гейт подменён"

    def _bindings(scope: ast.AST) -> set[str | None]:
        return {
            node.module
            for node in ast.walk(scope)
            if isinstance(node, ast.ImportFrom)
            and any(a.asname is None and a.name == _GATE_NAME for a in node.names)
        }

    module_level = _bindings(_cli_tree())
    for command in _GATED_COMMANDS:
        # Импорт может стоять и в теле команды (так сделаны все тяжёлые импорты `cli.py`), и на уровне
        # модуля — важно не место, а из какого модуля пришло имя.
        bindings = _bindings(_command_body(command)) or module_level
        assert bindings == {_GATE_MODULE}, (
            f"в {command} имя {_GATE_NAME} связано не с {_GATE_MODULE}, а с "
            f"{sorted(str(b) for b in bindings)}"
        )


def test_every_declared_table_is_registered() -> None:
    """Формулы гейта не должны ссылаться на таблицы вне реестра — иначе горизонт не измерить."""
    from src.config.source_registry import BY_NAME

    for placement_from_docs in (False, True):
        for request_source in ("itogi", "moves", "itogi_plus_delta"):
            for f in formulas_for(
                placement_from_docs=placement_from_docs, request_source=request_source
            ):
                for table in (*f.minuend, *f.subtrahend):
                    assert table in BY_NAME, table
