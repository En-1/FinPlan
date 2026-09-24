"""Проводка `reporting_month`: `build-report` обязан подписывать fallback-`Период` текущим месяцем.

Заведено окном `112` (`docs/task-spec-reporting-month-fix.md`, `REQ-1`). Дефект: `src/cli.py:550`
передавал `reporting_month=period.date1` — `date1` на два месяца в прошлом (конвенция дат проекта,
`specs/002-otchet-po-zapusku/acceptance-launch-report.md`). Строки с `Период = NULL` (третий уровень
правила в `src/transform/operator_sheets.py::_population`) получали метку двухмесячной давности
вместо текущего месяца — найдено владельцем на ручной сверке 2026-09-24, `docs/backlog.md`,
«НАЙДЕНО ОКНОМ 111».

Разбор через `ast`, а не через полный прогон `build-report` (требует живую BI, DB-коннект и полный
конвейер извлечения — непропорционально для проверки ОДНОГО параметра одного вызова): предмет —
именно ЗНАЧЕНИЕ ключевого аргумента `reporting_month` в вызове `build_operator_sheet_rows` внутри
`build_report_cmd`, а не побочный эффект конвейера.
"""

from __future__ import annotations

import ast
import pathlib

_REPO = pathlib.Path(__file__).resolve().parents[2]
_CLI_PATH = "src/cli.py"


def _function(path: str, name: str) -> ast.FunctionDef:
    tree = ast.parse((_REPO / path).read_text(encoding="utf-8"))
    return next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == name
    )


def _reporting_month_source_attr(func: ast.FunctionDef) -> str:
    """Возвращает имя атрибута `period.<attr>`, переданного как `reporting_month=`.

    Падает, если вызова `build_operator_sheet_rows` нет вовсе или аргумент передан не как
    `period.<attr>` (т.е. проводка сменила форму — тест обязан заметить это, а не молчать).
    """
    calls = [
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == "build_operator_sheet_rows")
            or (isinstance(node.func, ast.Attribute) and node.func.attr == "build_operator_sheet_rows")
        )
    ]
    assert len(calls) == 1, (
        f"ожидался ровно один вызов build_operator_sheet_rows в {func.name}, найдено {len(calls)}"
    )
    (call,) = calls
    kwargs = {kw.arg: kw.value for kw in call.keywords}
    assert "reporting_month" in kwargs, "вызов build_operator_sheet_rows потерял именованный reporting_month"
    value = kwargs["reporting_month"]
    assert isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name), (
        f"reporting_month передан не как period.<attr>, а как {ast.dump(value)}"
    )
    assert value.value.id == "period", f"reporting_month взят не от period, а от {value.value.id}"
    return value.attr


def test_build_report_wires_reporting_month_to_date3_not_date1() -> None:
    """Зонд (мутационное зондирование REQ-1): верни `period.date3` на `period.date1` — тест краснеет.

    `date3` — месяц, содержащий `today` (конвенция проекта); `date1` — на два месяца в прошлом.
    PowerQuery-эталон оператора требует текущий месяц (`Date.From(ТекМес)`,
    `docs/contracts/operator-sheets-sample-powerquery-2026-09-23.txt`).
    """
    build_report_cmd = _function(_CLI_PATH, "build_report_cmd")
    attr = _reporting_month_source_attr(build_report_cmd)
    assert attr == "date3", (
        f"build_report_cmd передаёт reporting_month=period.{attr}, ожидается period.date3 "
        "(месяц, содержащий today) — не period.date1 (два месяца в прошлом)"
    )


def test_the_wiring_is_a_single_call_site() -> None:
    """`build_operator_sheet_rows` вызывается ровно один раз во всём `src/**` — второе место разошлось бы молча."""
    call_sites: list[str] = []
    for path in sorted((_REPO / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (
                (isinstance(node.func, ast.Name) and node.func.id == "build_operator_sheet_rows")
                or (isinstance(node.func, ast.Attribute) and node.func.attr == "build_operator_sheet_rows")
            ):
                call_sites.append(f"{path.relative_to(_REPO).as_posix()}")
    assert call_sites == ["src/cli.py"], (
        f"build_operator_sheet_rows вызывается из {call_sites}, ожидался ровно src/cli.py"
    )
