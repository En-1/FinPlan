"""Подключение к bigsoft5_bi_storage (MSSQL) с retry при временной недоступности источника.

FR-011a / research.md §3: до N попыток с экспоненциальным бэкоффом перед тем, как прогон завершается
ошибкой целиком. Частичный результат никогда не возвращается вызывающему коду — либо соединение
установлено, либо исключение поднимается после исчерпания попыток (см. tenacity `reraise=True`).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pyodbc
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from src.config.settings import MssqlConnectionSettings, RetrySettings

logger = logging.getLogger("finplan")


def _build_connection_string(settings: MssqlConnectionSettings) -> str:
    return (
        f"DRIVER={{{settings.odbc_driver}}};"
        f"SERVER={settings.host};"
        f"DATABASE={settings.database};"
        f"UID={settings.user};"
        f"PWD={settings.password};"
        # Внутренний сервер mcp-БД использует сертификат без публичного CA — доверяем ему явно
        # (обнаружено на живой проверке T042; тот же сервер, что и в .mcp.json для mssql MCP).
        "Encrypt=yes;TrustServerCertificate=yes;"
    )


def connect_with_retry(
    settings: MssqlConnectionSettings, retry_settings: RetrySettings
) -> pyodbc.Connection:
    """Открыть соединение с retry. Поднимает исключение после исчерпания попыток (без partial result)."""

    @retry(
        stop=stop_after_attempt(retry_settings.attempts),
        wait=wait_exponential(multiplier=retry_settings.backoff_seconds, min=1, max=60),
        retry=retry_if_exception_type(pyodbc.Error),
        reraise=True,
    )
    def _connect() -> pyodbc.Connection:
        logger.info("Подключение к %s/%s...", settings.host, settings.database)
        return pyodbc.connect(_build_connection_string(settings), timeout=30)

    try:
        return _connect()
    except pyodbc.Error:
        logger.error(
            "Источник недоступен после %d попыток — прогон завершается ошибкой без частичного результата",
            retry_settings.attempts,
        )
        raise


@contextmanager
def get_connection(
    settings: MssqlConnectionSettings, retry_settings: RetrySettings
) -> Iterator[pyodbc.Connection]:
    conn = connect_with_retry(settings, retry_settings)
    try:
        yield conn
    finally:
        conn.close()


#: SQLSTATE жертвы взаимоблокировки MS SQL (ошибка 1205, «deadlock victim»).
DEADLOCK_SQLSTATE = "40001"

#: Сколько раз повторять чтение, выбранное жертвой взаимоблокировки, и с какой паузой.
#:
#: **Почему retry, а не «известный риск» (окно 103, REQ-7).** Взаимоблокировка наблюдалась ТРИЖДЫ и
#: в трёх разных местах: Ш14 (`test_freshness_live`), окно разметки 04.09 (`test_zaya_utv_fanout`,
#: 2 теста), окно 102 (2 error, прогон 1 забракован). Это не наш дефект: сервер выбирает жертву
#: среди участников цикла, и тот же самый запрос при повторе проходит. Причина повторяемости
#: внешняя — BI пишется батчами параллельно с чтением, и повлиять на это мы не можем.
#:
#: Повтор здесь безопасен, потому что `fetch_all` — read-only и идемпотентен по построению (FR-011,
#: один `SELECT`, ничего не пишется), поэтому повторное выполнение не может изменить данные и не
#: может дать частичный результат: строки возвращаются только после успешного `fetchall`.
#:
#: «Оставить как есть без записи» исходом не является: без повтора прогон падает не от дефекта, а
#: набор данных остаётся мигающим — и каждый такой прогон приходится браковать вручную, что и
#: приучает читать красный как «наверное, опять блокировка».
#:
#: Числа фиксированные, а не из `RetrySettings`: та политика описывает НЕДОСТУПНОСТЬ источника
#: (минуты ожидания, экспоненциальный рост), а взаимоблокировка разрешается за миллисекунды.
#: Смешивать их значило бы держать соединение открытым минутами там, где хватает трёх попыток.
DEADLOCK_ATTEMPTS = 3
DEADLOCK_BACKOFF_SECONDS = 0.5


def is_deadlock_victim(exc: BaseException) -> bool:
    """Ошибка — «выбран жертвой взаимоблокировки», а не содержательный отказ запроса.

    Опознаётся по SQLSTATE в первом аргументе (`pyodbc` кладёт туда `'40001'`), а не по подстроке в
    тексте: текст локализован и меняется от версии драйвера, а поиск «deadlock» в сообщении однажды
    совпал бы с именем колонки в запросе — то есть повторялся бы отказ, повторять который нельзя.
    """
    return bool(exc.args) and str(exc.args[0]) == DEADLOCK_SQLSTATE


def fetch_all(conn: pyodbc.Connection, query: str, params: tuple[Any, ...] = ()) -> list[pyodbc.Row]:
    """Выполнить один SELECT и вернуть все строки (read-only, FR-011).

    Чтение, выбранное жертвой взаимоблокировки (`SQLSTATE 40001`), повторяется — см.
    `DEADLOCK_ATTEMPTS`. Любая другая ошибка поднимается сразу: повторять содержательный отказ
    значило бы утроить время до диагноза.
    """
    for attempt in range(1, DEADLOCK_ATTEMPTS + 1):
        cursor = conn.cursor()
        try:
            cursor.execute(query, params)
            rows: list[pyodbc.Row] = cursor.fetchall()
            return rows
        except pyodbc.Error as exc:
            if not is_deadlock_victim(exc) or attempt == DEADLOCK_ATTEMPTS:
                raise
            logger.warning(
                "Взаимоблокировка (SQLSTATE %s), попытка %d из %d — повтор чтения через %.1f с. "
                "Запрос read-only, повтор данных не меняет",
                DEADLOCK_SQLSTATE, attempt, DEADLOCK_ATTEMPTS, DEADLOCK_BACKOFF_SECONDS,
            )
            # Откат — СБРОС СОСТОЯНИЯ, а не запись: `pyodbc.connect` открывает соединение без
            # `autocommit`, то есть чтение идёт в неявной транзакции, и сервер откатывает
            # транзакцию жертвы сам. Без явного `rollback()` клиент остаётся с «убитой»
            # транзакцией, и повтор мог бы дать уже не `40001`, а другой отказ — то есть оказался
            # бы бесполезен ровно в том сценарии, ради которого написан. Записывать здесь нечего:
            # `fetch_all` выполняет один `SELECT` (FR-011). Гипотеза гейта `review` окна 103; на
            # живой взаимоблокировке не воспроизводилась, поставлена как страховка.
            conn.rollback()
        finally:
            cursor.close()
        time.sleep(DEADLOCK_BACKOFF_SECONDS)
    # Недостижимо: последняя попытка либо возвращает строки, либо поднимает исключение выше.
    raise AssertionError("цикл повторов завершился без результата и без исключения")
