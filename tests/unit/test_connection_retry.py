"""Unit-тест retry-политики подключения (FR-011a) — найдено отсутствующим на /speckit-verify.

Мокает `pyodbc.connect`, не трогает реальную БД.
"""

from __future__ import annotations

import pyodbc
import pytest

from src.config.settings import MssqlConnectionSettings, RetrySettings
from src.db import connection
from src.db.connection import connect_with_retry, fetch_all

SETTINGS = MssqlConnectionSettings(host="h", user="u", password="p", database="d")
# min=1 в wait_exponential — минимум 1с ожидания; backoff_seconds маленький, чтобы тест был быстрым.
FAST_RETRY = RetrySettings(attempts=3, backoff_seconds=0.01)


def test_succeeds_after_transient_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def flaky_connect(*_args: object, **_kwargs: object) -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise pyodbc.Error("08001", "временная недоступность источника")
        return "OK"

    monkeypatch.setattr(pyodbc, "connect", flaky_connect)

    result = connect_with_retry(SETTINGS, FAST_RETRY)

    assert result == "OK"
    assert calls["n"] == 3  # 2 неудачные попытки + 1 успешная, в пределах attempts=3


def test_raises_after_exhausting_attempts_no_partial_result(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def always_fails(*_args: object, **_kwargs: object) -> str:
        calls["n"] += 1
        raise pyodbc.Error("08001", "источник недоступен")

    monkeypatch.setattr(pyodbc, "connect", always_fails)

    with pytest.raises(pyodbc.Error):
        connect_with_retry(SETTINGS, FAST_RETRY)

    assert calls["n"] == FAST_RETRY.attempts  # ровно attempts попыток, не больше и не меньше


# --- Взаимоблокировка чтения (окно 103, п. 10 / REQ-7) ----------------------------------------------
#
# `deadlock 40001` наблюдалась ТРИЖДЫ и в трёх разных местах: Ш14 (`test_freshness_live`), окно
# разметки 04.09 (`test_zaya_utv_fanout`, 2 теста), окно 102 (2 error, первый прогон набора данных
# забракован). Это не наш дефект: сервер выбирает жертву среди участников цикла, и тот же запрос при
# повторе проходит. Без повтора прогон падает НЕ ОТ ДЕФЕКТА, а красный приучаются читать как
# «наверное, опять блокировка» — это и есть цена, которую окно закрывает.

class _FakeCursor:
    """Курсор, падающий заданным числом взаимоблокировок подряд, затем отдающий строки."""

    def __init__(self, owner: "_FakeConnection") -> None:
        self._owner = owner

    def execute(self, _query: str, _params: object) -> None:
        self._owner.executed += 1
        if self._owner.executed <= self._owner.deadlocks:
            raise pyodbc.Error(self._owner.sqlstate, "[40001] Transaction ... deadlock victim")

    def fetchall(self) -> list[str]:
        return ["строка"]

    def close(self) -> None:
        self._owner.closed += 1


class _FakeConnection:
    def __init__(self, deadlocks: int, sqlstate: str = connection.DEADLOCK_SQLSTATE) -> None:
        self.deadlocks = deadlocks
        self.sqlstate = sqlstate
        self.executed = 0
        self.closed = 0
        self.rolled_back = 0

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self)

    def rollback(self) -> None:
        self.rolled_back += 1


@pytest.fixture
def no_deadlock_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Паузы повтора не ждём: предмет проверки — число попыток, а не секундомер.

    НЕ `autouse`: `connection.time` — это модуль stdlib, и подмена `sleep` на нём глушила бы паузы
    и у тестов `connect_with_retry` выше, которые ждут через тот же объект (tenacity). Их предмет
    другой, и менять им условия прогона молча — это подмена того, что они проверяют (найдено гейтом
    `review` окна 103).
    """
    monkeypatch.setattr(connection.time, "sleep", lambda _seconds: None)


def test_a_deadlocked_read_is_retried_and_succeeds(no_deadlock_sleep: None) -> None:
    """Жертва взаимоблокировки повторяется, и чтение доходит до результата.

    Повтор безопасен по построению: `fetch_all` — read-only `SELECT`, строки возвращаются только
    после успешного `fetchall`, поэтому частичного результата не бывает (FR-011).
    """
    conn = _FakeConnection(deadlocks=connection.DEADLOCK_ATTEMPTS - 1)
    assert fetch_all(conn, "SELECT 1") == ["строка"]  # type: ignore[arg-type]
    assert conn.executed == connection.DEADLOCK_ATTEMPTS, "повторов меньше объявленного предела"
    assert conn.closed == conn.executed, "курсор закрывается на КАЖДОЙ попытке, а не только на удачной"
    assert conn.rolled_back == connection.DEADLOCK_ATTEMPTS - 1, (
        "перед каждым повтором обязан быть `rollback()`: соединение открыто без autocommit, и без "
        "сброса клиент остаётся с транзакцией, убитой сервером, — повтор дал бы не 40001, а другой "
        "отказ, то есть оказался бы бесполезен ровно там, ради чего написан"
    )


def test_a_persistent_deadlock_still_fails_after_the_declared_limit(no_deadlock_sleep: None) -> None:
    """Предел повторов конечен: вечная блокировка обязана дойти до прогона как ошибка.

    Иначе retry превратился бы из «падает не от дефекта» в «висит и молчит» — тот же незамеченный
    пропуск прогона, только дороже.
    """
    conn = _FakeConnection(deadlocks=connection.DEADLOCK_ATTEMPTS + 5)
    with pytest.raises(pyodbc.Error):
        fetch_all(conn, "SELECT 1")  # type: ignore[arg-type]
    assert conn.executed == connection.DEADLOCK_ATTEMPTS


def test_any_other_error_is_raised_at_once_without_retry() -> None:
    """Содержательный отказ запроса НЕ повторяется — иначе диагноз пришёл бы втрое позже.

    Узко и по SQLSTATE: `42S02` («нет такой таблицы») повторять бессмысленно и вредно.
    """
    conn = _FakeConnection(deadlocks=99, sqlstate="42S02")
    with pytest.raises(pyodbc.Error):
        fetch_all(conn, "SELECT 1")  # type: ignore[arg-type]
    assert conn.executed == 1, "повторён отказ, который повторять нельзя"
    assert conn.rolled_back == 0, "содержательный отказ не повторяется, откатывать нечего"


def test_the_deadlock_is_recognised_by_sqlstate_not_by_message_text() -> None:
    """Опознание — по SQLSTATE, а не по подстроке в тексте.

    Текст локализован и меняется от версии драйвера, а поиск слова «deadlock» в сообщении однажды
    совпал бы с именем колонки в запросе — то есть повторялся бы отказ, повторять который нельзя.
    """
    assert connection.is_deadlock_victim(pyodbc.Error("40001", "что угодно"))
    assert not connection.is_deadlock_victim(pyodbc.Error("42S02", "... deadlock ..."))
    assert not connection.is_deadlock_victim(pyodbc.Error())
