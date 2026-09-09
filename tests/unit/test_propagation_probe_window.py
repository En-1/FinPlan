"""Две пробы доезда: ЖИВОСТЬ и СВОЕВРЕМЕННОСТЬ — окно 106, `REQ-1`/`REQ-2` + волна круга 1.

## Что было и чего не было

`_fresh_posted_documents` брала `TOP N … ORDER BY AdmInserted DESC` без нижней границы — ровно
передний край загрузки. Замер окна 105 (`docs/backlog.md`): при политике `latest` (`as_of=None`) это
давало **0 из 20** доехавших по обеим парам плана, при `strict` — **19/20**; следствие — доля
доехавших была свойством выбора политики, а не состоянием доезда.

## Что изменил круг 1 гейтов (решение планирующего чата)

Круг 1 попытался сделать блокирующей меру на населении «старше периода батча» — и **перевернул**
её: у регистров, чьи строки мягко удаляются по мере отработки документа, чем старше документ, тем
меньше живых строк. Живой A/B обоих гейтов: резерв **15/20 → 0/20** с блокировкой захвата на
здоровых данных, `Заявка` 20/20 → 7/20 (`docs/gates/106-verify.md` и `106-review.md`, must_fix 1).

Одна проба задавала **два разных вопроса**, и они разведены
(`docs/task-spec-propagation-probe.md`, «Метод: разделить ЖИВОСТЬ и СВОЕВРЕМЕННОСТЬ»):

| | живость (`propagation_check`) | своевременность (`propagation_timeliness`) |
|---|---|---|
| население | передний край загрузки | документы старше периода батча |
| предикат | `AdmDeleted IS NULL` | строка существовала когда-либо |
| исход | **блокирует** | **не блокирует**, идёт в `propagation_lag` |

**Окно пробы и порог сигнала — РАЗНЫЕ величины, каждая в одной копии.** Их сведение в круге 1
сделало `over_limit` тавтологией (`docs/gates/106-review.md`, must_fix 2); вывод одной из другой
(`2 * ...`) — то же сведение в другой форме, поэтому проверяется и это.

**Зонд `REQ-2` сравнивает ЗНАЧЕНИЕ границы, а не наличие подстроки.** Прежняя редакция утверждала
`" AND AdmInserted <=" in q`, и мутант `due_by = reference` (буквальный возврат поведения до окна 106)
оставлял **740 passed / 0 failed** (`docs/gates/106-verify.md`, must_fix 2).
"""

from __future__ import annotations

import ast
import inspect
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import src.capture.readiness as readiness_module
from src.config.source_registry import PROPAGATION_PAIRS
from src.db.cutoff import as_of_clause
from src.db.freshness import (
    PROPAGATION_PROBE_WINDOW_HOURS,
    propagation_check,
    propagation_due_by,
    propagation_timeliness,
)

_SRC = Path(__file__).resolve().parents[2] / "src"
_NOW = datetime(2026, 9, 8, 8, 30, 0)


class _DocRow:
    """Строка выборки документов: `Ссылка` и `AdmInserted`."""

    def __init__(self, ref: bytes, ins: datetime) -> None:
        self.ref = ref
        self.ins = ins


def _capture_queries(
    monkeypatch: pytest.MonkeyPatch, *, doc_ref: bytes = b"\x01\x02"
) -> list[str]:
    """Подменить выходы `freshness` за границу модуля и собрать тексты запросов.

    Документная выборка отдаёт одну ссылку — иначе `_movements_exist` выйдет по `if not refs` и
    запроса к регистру не будет вовсе, то есть зонд предиката проверял бы пустоту.
    """
    queries: list[str] = []

    def fake_fetch_all(
        _conn: object, query: str, _params: tuple[object, ...] = ()
    ) -> list[object]:
        queries.append(query)
        if "Ссылка AS ref" in query:
            return [_DocRow(doc_ref, _NOW - timedelta(hours=30))]
        return []

    monkeypatch.setattr("src.db.freshness.fetch_all", fake_fetch_all)
    monkeypatch.setattr("src.db.freshness.server_now", lambda _conn: _NOW)
    return queries


# --- REQ-1: срок — число, обоснованное каденцией, и величин ДВЕ, каждая в одной копии --------------

def test_due_by_is_one_batch_period_before_the_reference() -> None:
    """Срок доезда — `reference` минус ровно один период батча."""
    assert propagation_due_by(_NOW) == _NOW - timedelta(hours=24)
    assert PROPAGATION_PROBE_WINDOW_HOURS == 24.0


def test_due_by_is_actually_parameterized_by_the_window() -> None:
    """Мутация: если бы `due_by` игнорировала `window_hours`, эта проверка бы не заметила разницы."""
    default = propagation_due_by(_NOW)
    mutated = propagation_due_by(_NOW, window_hours=1.0)
    assert mutated != default
    assert mutated == _NOW - timedelta(hours=1)


def test_each_quantity_is_declared_exactly_once_in_src() -> None:
    """Зонд «вторая копия»: каждая из двух величин объявлена ровно один раз по всему `src/**`.

    Ловит обе формы присваивания (`x = ...` и `x: float = ...`) — прежняя редакция разбирала только
    `ast.Assign`, поэтому аннотированное объявление прошло бы мимо (`docs/gates/106-review.md`,
    should_fix 4). Область — весь `src/**`, а не один файл: копия в `cli.py` или `config/settings.py`
    прежней проверкой не ловилась.
    """
    counts: dict[str, list[str]] = {
        "PROPAGATION_PROBE_WINDOW_HOURS": [],
        "PROPAGATION_LAG_LIMIT_HOURS": [],
    }
    for path in sorted(_SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id in counts:
                    counts[target.id].append(str(path.relative_to(_SRC)).replace("\\", "/"))

    assert counts["PROPAGATION_PROBE_WINDOW_HOURS"] == ["db/freshness.py"], (
        f"окно пробы объявлено не в одной копии: {counts['PROPAGATION_PROBE_WINDOW_HOURS']}"
    )
    assert counts["PROPAGATION_LAG_LIMIT_HOURS"] == ["capture/readiness.py"], (
        f"порог сигнала объявлен не в одной копии: {counts['PROPAGATION_LAG_LIMIT_HOURS']}"
    )


def test_the_threshold_is_a_literal_and_not_derived_from_the_probe_window() -> None:
    """Две величины обязаны быть НЕЗАВИСИМЫ, а не одна выведена из другой.

    Совпадение чисел (обе 24) — совпадение, не тождество: окно — вход пробы («с какого возраста
    спрашивать»), порог — политика допуска («сколько просрочки терпим»). Круг 1 свёл их в одну
    величину и получил тавтологию `over_limit` (`docs/gates/106-review.md`, must_fix 2); запись
    `PROPAGATION_LAG_LIMIT_HOURS = 2 * PROPAGATION_PROBE_WINDOW_HOURS` — то же сведение в другой
    форме, поэтому она тоже обязана краснеть здесь.
    """
    tree = ast.parse(inspect.getsource(readiness_module))
    values = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "PROPAGATION_LAG_LIMIT_HOURS"
    ]
    assert len(values) == 1, f"порог объявлен {len(values)} раз, ожидался ровно один"
    assert isinstance(values[0], ast.Constant), (
        "порог сигнала выведен выражением, а не задан своим числом: величина снова привязана к окну "
        "пробы, и «сдедуплицировать» их сможет любая следующая правка"
    )


def test_readiness_does_not_declare_its_own_probe_window() -> None:
    """`readiness.py` берёт окно пробы из `freshness.py`, а не заводит своё понимание того же факта."""
    tree = ast.parse(inspect.getsource(readiness_module))
    imported = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "src.db.freshness"
        and any(alias.name == "PROPAGATION_PROBE_WINDOW_HOURS" for alias in node.names)
        for node in ast.walk(tree)
    )
    assert imported, "readiness.py обязан импортировать окно пробы, а не объявлять своё"


# --- REQ-2: проба своевременности реально применяет срок (сравнение ЗНАЧЕНИЯ) ----------------------

def test_timeliness_puts_the_computed_due_by_into_the_sql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Зонд: в SQL уходит РОВНО посчитанный срок, а не какой-нибудь.

    Сравнивается ЗНАЧЕНИЕ (готовое условие из `as_of_clause`), а не наличие подстроки: мутант
    `due_by = reference` — буквальный возврат поведения до окна 106 — оставляет подстроку на месте и
    прежней редакцией этого теста не ловился вовсе (`docs/gates/106-verify.md`, must_fix 2).
    """
    queries = _capture_queries(monkeypatch)

    probe = propagation_timeliness(object(), None)  # as_of=None — политика latest, случай из backlog

    assert probe.due_by == propagation_due_by(_NOW), "проба вернула не тот срок, по которому считала"
    doc_queries = [q for q in queries if "Ссылка AS ref" in q]
    assert len(doc_queries) == len(PROPAGATION_PAIRS), (
        f"ожидались запросы по всем {len(PROPAGATION_PAIRS)} парам, было {len(doc_queries)}"
    )
    expected = as_of_clause(propagation_due_by(_NOW), "")
    assert expected, "условие срока пусто — тест перестал что-либо проверять"
    for q in doc_queries:
        assert expected in q, (
            "в запрос ушёл не тот срок, что посчитала propagation_due_by: окно выборки не "
            f"применено или посчитано иначе.\nОжидалось: {expected}\nЗапрос: {q}"
        )
    assert as_of_clause(_NOW, "") not in doc_queries[0], (
        "срок совпал с reference — окно пробы выродилось в прежнее поведение (передний край)"
    )


def test_timeliness_takes_the_reference_from_server_time_when_as_of_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """При политике `latest` (`as_of=None`) срок считается от СЕРВЕРНОГО времени BI."""
    calls: list[int] = []

    def fake_server_now(_conn: object) -> datetime:
        calls.append(1)
        return _NOW

    monkeypatch.setattr("src.db.freshness.server_now", fake_server_now)
    monkeypatch.setattr("src.db.freshness.fetch_all", lambda _conn, _query, _params=(): [])

    propagation_timeliness(object(), None)
    assert calls, "при as_of=None срок обязан считаться от server_now, а не быть пустым"


# --- must_fix 1: живость и своевременность — РАЗНЫЕ население и предикат ---------------------------

def test_liveness_probe_does_not_apply_the_due_by_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Блокирующая проба берёт ПЕРЕДНИЙ КРАЙ загрузки, а не население «старше периода батча».

    Именно возврат блокирующего условия на прежнее население снимает `must_fix` 1 без подкрутки
    числа: измеренный столбец «СТАРОЕ окно» показывает, что на здоровых данных блокировки нет.
    Зонд: передать `due_by` в живость (как было в круге 1) — краснеет здесь.
    """
    queries = _capture_queries(monkeypatch)

    propagation_check(object(), None)

    doc_queries = [q for q in queries if "Ссылка AS ref" in q]
    assert len(doc_queries) == len(PROPAGATION_PAIRS)
    forbidden = as_of_clause(propagation_due_by(_NOW), "")
    for q in doc_queries:
        assert forbidden not in q, (
            "проба ЖИВОСТИ применила срок доезда — блокирующее условие снова стоит на населении "
            f"«сутки+», где мягко удалённые строки дают ложный ноль: {q}"
        )


def test_liveness_asks_for_live_rows_and_timeliness_asks_for_ever_existed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Предикаты РАЗНЫЕ, и это единственное исключение из правила `AdmDeleted IS NULL`.

    Живость спрашивает «пишет ли загрузчик сейчас» — там живость строки и есть ответ.
    Своевременность спрашивает «доехало ли» — там мягко удалённая строка есть положительное
    свидетельство (замер круга 1: на двадцатке резерва без фильтра 20/20, с фильтром 0).

    Зонды: снять фильтр у живости — краснеет здесь; вернуть фильтр своевременности — тоже здесь.
    """
    queries = _capture_queries(monkeypatch)
    propagation_check(object(), None)
    liveness_registers = [q for q in queries if "SELECT DISTINCT" in q]

    queries_t = _capture_queries(monkeypatch)
    propagation_timeliness(object(), None)
    timeliness_registers = [q for q in queries_t if "SELECT DISTINCT" in q]

    assert liveness_registers, "живость не спросила регистр — зонд ничего не проверяет"
    assert timeliness_registers, "своевременность не спросила регистр — зонд ничего не проверяет"
    for q in liveness_registers:
        assert "AdmDeleted IS NULL" in q, (
            f"проба живости перестала спрашивать живые строки — предмет пробы подменён: {q}"
        )
    for q in timeliness_registers:
        assert "AdmDeleted" not in q, (
            "проба своевременности фильтрует AdmDeleted — она снова спрашивает «жива ли строка "
            f"сейчас» вместо «доехала ли она», и краснеет на здоровых данных: {q}"
        )


def test_the_blocking_probe_does_not_fire_on_a_healthy_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Свойство КОДА живого теста (окно 107, решение владельца 2026-09-09).

    `tests/integration/test_freshness_live.py::test_the_blocking_probe_does_not_fire_on_healthy_data`
    охраняло два разных утверждения одним прогоном: что МЕХАНИЗМ живости не блокирует на здоровых
    данных (свойство кода — воспроизводимо на фикстуре) и что живая BI СЕГОДНЯ здорова (свойство
    данных — воспроизводимо только на живых данных). Живой тест остаётся под `data_dependent` и
    охраняет второе.

    **Форма фикстуры (правка круга 1 гейта `review`): живые данные, на которых держался этот тест,
    были ЧАСТИЧНЫМ доездом** (`Документы.План` 19/20, а не идеальные 20/20 по каждой паре) — именно
    «частичный лаг не блокирует» и было свойством, которое живой тест охранял. Прежняя редакция
    фикстуры отдавала идеальный доезд (1/1), где ветка `lagging` вообще не задействована. Здесь —
    два документа на пару, движения есть только у одного: `documents_with_movements < documents_checked`,
    но не ноль.
    """
    _ARRIVED_REF = b"\x01\x02"
    _LAGGING_REF = b"\x03\x04"

    def fake_fetch_all(
        _conn: object, query: str, _params: tuple[object, ...] = ()
    ) -> list[object]:
        if "Ссылка AS ref" in query:
            # Два «свежих проведённых» документа на каждую пару.
            return [
                _DocRow(_ARRIVED_REF, _NOW - timedelta(hours=30)),
                _DocRow(_LAGGING_REF, _NOW - timedelta(hours=29)),
            ]
        # Движения есть только у ОДНОГО из двух — частичный доезд, не полный ноль и не идеал.
        return [_DocRow(_ARRIVED_REF, _NOW)]

    monkeypatch.setattr("src.db.freshness.fetch_all", fake_fetch_all)
    monkeypatch.setattr("src.db.freshness.server_now", lambda _conn: _NOW)

    results = propagation_check(object(), _NOW)
    assert len(results) == len(PROPAGATION_PAIRS)
    assert all(r.documents_checked == 2 and r.documents_with_movements == 1 for r in results), (
        "фикстура обязана воспроизводить ЧАСТИЧНЫЙ доезд (1 из 2 доехало), а не идеальный или нулевой"
    )
    check = readiness_module.propagation_result(results)
    assert check.status == "passed", (
        f"проба живости заблокировала захват на частичном (не нулевом) лаге — здоровые данные: "
        f"{check.detail}"
    )


def test_both_probes_compute_arrival_through_one_body() -> None:
    """«Доехало» считается ОДНИМ способом на две пробы (принцип X): общее тело `_probe_pairs`.

    Две копии этой логики расходились бы молча — ровно тот класс, ради которого в проекте написан
    принцип X. Пробы отличаются двумя параметрами (`due_by`, `live_only`), а не двумя телами.
    """
    import src.db.freshness as freshness_module

    tree = ast.parse(inspect.getsource(freshness_module))
    functions = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    }
    for name in ("propagation_check", "propagation_timeliness"):
        assert name in functions, f"{name} не найдена — пробы переименованы"
        calls = [
            node.func.id
            for node in ast.walk(functions[name])
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        ]
        assert "_probe_pairs" in calls, (
            f"{name} считает доезд своим телом, а не общим `_probe_pairs`: две копии одной логики "
            "разойдутся молча (принцип X)"
        )
