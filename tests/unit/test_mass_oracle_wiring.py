"""Проводка оракула массы: он действительно стоит на пути данных, и стоит в одном месте.

Заведено гейтом `review` окна 105 (круг 1, `must_fix` №2). Дефект был ровно того класса, против
которого написано само окно: **объявление шире проверки**. Мутационные тесты оракула
(`tests/integration/test_mass_oracle_mutations.py`) зовут `assert_mass`/`check_mass` НАПРЯМУЮ, про
`build_tab` не знают, и помечены `data_dependent` — то есть MR не гейтят. Снятие одной строки
`assert_mass(...)` из `build_tab` оставляло оба набора зелёными, а прод-прогон — без защиты массы:
предмет 1 возвращался целиком, не покраснев ни раз.

Здесь же живут утверждения об оснастке, которым **не нужна живая BI**: полнота единицы из шести
копий и одна копия допуска. Раньше они стояли в `data_dependent`-файле, то есть в наборе, который
MR не гейтит, — при том что это свойства КОДА, а не данных.

Разбор через `ast`, а не поиск подстроки: подстрока «assert_mass» есть и в докстринге, и в
комментарии, и в импорте, а предмет — именно ВЫЗОВ внутри функции сборки.
"""

from __future__ import annotations

import ast
import pathlib
from decimal import Decimal

from src.reconcile import mass_oracle
from src.reconcile.mass_oracle import MASS_RULE, MASS_TOLERANCE
from tests.support.mutations import LOGIC_COPIES

_REPO = pathlib.Path(__file__).resolve().parents[2]

#: Копии единицы `qty-mass-product` — шесть мест вывода `qty_mass`, замеренных на `9201bdd`.
_EXPECTED_COPIES = {
    ("fact_plan", "_B1_SELECT"),
    ("fact_plan", "_B2_SELECT"),
    ("balances_src", "_SQL_TEMPLATE"),
    ("plan_balances_src", "_B9A_REG"),
    ("plan_balances_src", "_B9A_DOCS"),
    ("plan_balances_src", "_B9B"),
}


def _function(path: str, name: str) -> ast.FunctionDef:
    tree = ast.parse((_REPO / path).read_text(encoding="utf-8"))
    return next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == name
    )


def _called_names(func: ast.FunctionDef) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                names.add(node.func.attr)
    return names


# --- Проводка ------------------------------------------------------------------------------------

def test_build_tab_calls_the_mass_oracle() -> None:
    """`build_tab` зовёт `assert_mass` — иначе защита массы не стоит ни на одном прогоне.

    Зонд: удалить строку `assert_mass(conn, rows, period, as_of)` из
    `src/transform/sources.py::build_tab` — этот тест краснеет. До него не краснело ничего.
    """
    build_tab = _function("src/transform/sources.py", "build_tab")
    assert "assert_mass" in _called_names(build_tab), (
        "build_tab не вызывает assert_mass: масса не защищена ни в build-report, ни в capture. "
        "Оракул при этом существует и его мутационные тесты зелёные — ровно ложно-зелёный гейт"
    )


def test_the_oracle_is_wired_in_exactly_one_place() -> None:
    """Подключение одно (принцип X): два места = два места, где его можно забыть.

    Проверяется по всему `src/**/*.py`: вызов `assert_mass` встречается ровно один раз, и именно в
    `build_tab`. Второе подключение не «страховка», а вторая копия решения, которая разойдётся с
    первой молча — как это было с гейтом гранулярности, продублированным в двух командах CLI.
    """
    call_sites: list[str] = []
    for path in sorted((_REPO / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and "assert_mass" in _called_names(node):
                call_sites.append(f"{path.relative_to(_REPO).as_posix()}::{node.name}")
    assert call_sites == ["src/transform/sources.py::build_tab"], (
        f"оракул массы подключён в {call_sites} — ожидалась ровно одна точка внутри build_tab"
    )


# --- Оснастка: полнота единицы и одна копия допуска -----------------------------------------------

def test_qty_mass_unit_declares_all_six_copies() -> None:
    """Полнота объявления: шесть мест вывода `qty_mass`, а не пять и не одно.

    Замер, а не оценка (разведка на `9201bdd`). Неполное объявление — дефект того же класса, что и
    незащищённая масса: симметричная мутация не тронула бы забытую копию, и гейт остался бы зелёным.
    """
    copies = LOGIC_COPIES["qty-mass-product"]
    assert len(copies) == 6, f"объявлено {len(copies)} копий вывода массы вместо шести"
    assert {(m.__name__.rsplit(".", 1)[-1], attr) for m, attr in copies} == _EXPECTED_COPIES


def test_every_declared_copy_actually_multiplies_a_quantity_by_a_mass() -> None:
    """Каждая объявленная копия действительно СОДЕРЖИТ умножение количества на массу.

    Реестр может остаться формально полным, а текст — уехать: тогда `apply_symmetric` упал бы
    `MutationNotApplied` на подстановке, то есть о рассинхронизации сообщил бы мутационный тест из
    набора данных — который MR не гейтит. Здесь это ловится в наборе кода.
    """
    for module, attr in LOGIC_COPIES["qty-mass-product"]:
        text = getattr(module, attr)
        assert isinstance(text, str)
        assert "qty_mass" in text, f"{module.__name__}.{attr}: вывода `qty_mass` в тексте нет"
        assert ("СредняяМасса" in text) or ("srm" in text), (
            f"{module.__name__}.{attr}: множителя массы в тексте нет — копия перестала быть "
            "копией правила «масса = количество × средняя масса»"
        )


def test_the_oracle_side_is_a_separate_unit() -> None:
    """`REQ-2` структурно: сторона оракула — ОТДЕЛЬНАЯ единица, а не седьмая копия продуктивной.

    Сведение их в одну единицу сделало бы симметричную мутацию слепой: одинаковая правка легла бы
    в обе стороны сверки, ошибка сократилась бы, и «зелёный» оракула не значил бы ничего — ровно
    тот случай, ради которого написан принцип X.
    """
    product = set(LOGIC_COPIES["qty-mass-product"])
    oracle = set(LOGIC_COPIES["qty-mass-oracle-stored"])
    assert len(oracle) == 1
    assert not (product & oracle), "стороны сверки объявлены одной единицей — мутация ослепнет"
    assert oracle == {(mass_oracle, "_STORED_MASS_SELECT")}


def test_oracle_tolerance_and_rule_live_in_one_copy() -> None:
    """Допуск и имя правила существуют в одной копии (принцип X), значения объявлены числом."""
    assert MASS_TOLERANCE == Decimal("0.05")
    assert mass_oracle.MASS_TOLERANCE is MASS_TOLERANCE
    assert MASS_RULE == "MASS-1"
    assert mass_oracle.MASS_RULE is MASS_RULE
