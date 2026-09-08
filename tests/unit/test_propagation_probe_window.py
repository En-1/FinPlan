"""Окно пробы доезда — окно 106, `REQ-1`/`REQ-2`.

## Что было и чего не было

`_fresh_posted_documents` брала `TOP N … ORDER BY AdmInserted DESC` без нижней границы — ровно
передний край загрузки. Замер окна 105 (`docs/backlog.md`): при политике `latest` (`as_of=None`) это
давало **0 из 20** доехавших по обеим парам плана, при `strict` — **19/20**; следствие — доля
доехавших была свойством выбора политики (сортировки выборки), а не состоянием доезда.

`propagation_due_by` вводит вторую верхнюю границу: документы обязаны быть не новее
`reference − PROPAGATION_LAG_LIMIT_HOURS`, то есть у них было минимум **одно** окно батча, чтобы
доехать. Она же — тот самый порог `over_limit`, а не вторая независимая цифра «24» (принцип X).

Живой A/B этого же окна на данных 2026-09-08 12:22:03 (сервер), пара
`Документы.План → РегистрыНакопления.РазмещениеВПланы.Обороты` (и второй регистр,
`ОстаткиПланов.Итоги`, — то же самое население): **старое** окно (без `due_by`, просто самые свежие
20 проведённых документов) — **8/20 (40 %)** доехавших; **новое** окно (`due_by = сейчас − 24 ч`) —
**16/20 (80 %)** на ТОЙ ЖЕ базе, тем же запросом, в ту же секунду. Разница не в данных — в том, какие
документы вообще спрашивались: старое окно взяло документы 2026-09-07 17:27…2026-09-08 10:07 (часть
моложе суток и физически не могла доехать), новое — 2026-09-07 11:17…12:17 (сутки+ от `reference`).
Числа сняты вручную через `mssql`-MCP, не тестом (тест ниже проверяет МЕХАНИЗМ — что граница реально
уходит в SQL, — а не гоняет живой A/B на каждом прогоне).
"""

from __future__ import annotations

import ast
import inspect
from datetime import datetime, timedelta
from typing import Any

import src.capture.readiness as readiness_module
from src.db.freshness import PROPAGATION_LAG_LIMIT_HOURS, propagation_check, propagation_due_by


# --- REQ-1: окно — число, обоснованное каденцией, в одной копии -------------------------------------

def test_due_by_is_one_batch_period_before_the_reference() -> None:
    """Граница пробы — `reference` минус ровно один период батча."""
    reference = datetime(2026, 9, 8, 8, 30, 0)
    assert propagation_due_by(reference) == reference - timedelta(hours=24)
    assert PROPAGATION_LAG_LIMIT_HOURS == 24.0


def test_due_by_is_actually_parameterized_by_limit_hours() -> None:
    """Мутация: если бы `due_by` игнорировала `limit_hours`, эта проверка бы не заметила разницы."""
    reference = datetime(2026, 9, 8, 8, 30, 0)
    default = propagation_due_by(reference)
    mutated = propagation_due_by(reference, limit_hours=1.0)
    assert mutated != default
    assert mutated == reference - timedelta(hours=1)


def test_readiness_imports_the_limit_instead_of_redefining_it() -> None:
    """Зонд «вторая копия»: `readiness.py` не имеет собственного присваивания константы.

    Мутация — вернуть в `readiness.py` строку `PROPAGATION_LAG_LIMIT_HOURS = 24.0` (было так до
    окна 106) — эта проверка ловит её узко: ищет присваивание ИМЕНИ, а не значение, поэтому не
    зависит от того, совпадёт ли число случайно.
    """
    source = inspect.getsource(readiness_module)
    tree = ast.parse(source)
    redefinitions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "PROPAGATION_LAG_LIMIT_HOURS"
    ]
    assert redefinitions == [], (
        "readiness.py переопределяет PROPAGATION_LAG_LIMIT_HOURS вместо импорта — вторая копия "
        "порога/окна (принцип X)"
    )
    imported = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "src.db.freshness"
        and any(alias.name == "PROPAGATION_LAG_LIMIT_HOURS" for alias in node.names)
        for node in ast.walk(tree)
    )
    assert imported, "readiness.py обязан импортировать константу из src.db.freshness, а не иметь свою"


# --- REQ-2: подмена окна выборки краснеет ------------------------------------------------------------

def test_propagation_check_bounds_the_probe_by_due_by(monkeypatch: Any) -> None:
    """Зонд: `propagation_check` обязан ПОДСТАВИТЬ `due_by` в SQL, а не только его вычислить.

    Мутация «функция `propagation_due_by` существует, но её результат никуда не передаётся» — тот же
    класс дефекта, что и «объявление шире проверки» в других местах проекта. Ловится захватом текста
    запроса, который реально уходит в `fetch_all`, а не разбором исходника.
    """
    queries: list[str] = []

    def fake_fetch_all(_conn: Any, query: str, params: tuple[object, ...] = ()) -> list[Any]:
        queries.append(query)
        return []

    monkeypatch.setattr("src.db.freshness.fetch_all", fake_fetch_all)
    monkeypatch.setattr("src.db.freshness.server_now", lambda _conn: datetime(2026, 9, 8, 8, 30, 0))

    propagation_check(object(), None)  # as_of=None (политика latest) — ровно тот случай из backlog

    doc_queries = [q for q in queries if "Ссылка AS ref" in q]
    assert len(doc_queries) == 5, f"ожидались запросы по всем пяти парам, было {len(doc_queries)}"
    for q in doc_queries:
        assert " AND AdmInserted <=" in q, (
            "запрос свежих документов обязан резать по due_by — иначе окно снова вырождается в "
            f"«просто самые новые»: {q}"
        )


def test_propagation_check_recomputes_due_by_from_server_time_when_as_of_is_none(
    monkeypatch: Any,
) -> None:
    """При политике `latest` (`as_of=None`) граница берётся от СЕРВЕРНОГО времени, а не зависает.

    Мутация: если бы `propagation_check` считал `due_by` от `as_of` даже при `as_of is None`
    (то есть не звал `server_now`), эта проверка попадёт на `AttributeError`/сравнение с `None`
    раньше, чем дойдёт до assert — красный, узкий по причине.
    """
    seen_now_calls = []

    def fake_server_now(_conn: Any) -> datetime:
        seen_now_calls.append(1)
        return datetime(2026, 9, 8, 8, 30, 0)

    def fake_fetch_all(_conn: Any, _query: str, _params: tuple[object, ...] = ()) -> list[Any]:
        return []

    monkeypatch.setattr("src.db.freshness.server_now", fake_server_now)
    monkeypatch.setattr("src.db.freshness.fetch_all", fake_fetch_all)

    propagation_check(object(), None)
    assert seen_now_calls, "при as_of=None граница обязана считаться от server_now, а не быть пустой"
