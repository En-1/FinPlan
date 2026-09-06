"""Общее соединение с BI для интеграционных тестов — окно 103, п. 12 / группа B.

## Зачем фикстура здесь, а не в каждом модуле

Десять модулей объявляли собственную фикстуру `conn` одним и тем же телом. Ни одна не отличала
«BI недоступна» от «тест нашёл дефект»: `get_connection` поднимал `pyodbc.Error`, pytest показывал
**ERROR**, и весь модуль отваливался с трейсбеком драйвера. Наружу это сегодня не вылезает только
потому, что при незаданном `MSSQL_HOST` модули скипаются раньше — в `tests/conftest.py`. То есть
защищала УДАЧА КОНФИГУРАЦИИ, а не проверка: при заданном, но недоступном хосте (сеть, VPN,
перезапуск сервера) набор данных валился ошибками, неотличимыми от находок.

Теперь недоступность даёт **громкий `skip`** с названной причиной, а всё остальное поднимается как
было. Разница принципиальная: `skip` говорит «не проверено», `ERROR` говорит «сломано», и путать их
— это ровно тот класс, из-за которого красный набора данных читают как «наверное, опять среда».

**Что фикстура НЕ делает: она не глушит ошибки запросов.** Скип ставится только на ОТКРЫТИЕ
соединения. Ошибка внутри теста (неверный SQL, нарушенный инвариант, взаимоблокировка сверх предела
повторов `src/db/connection.fetch_all`) идёт наружу как ошибка — иначе фикстура превратилась бы в
глушитель находок, то есть в тихий зелёный на уровне всего набора.

Область — `scope="module"`, как и было у всех десяти: одно соединение на модуль. Значение не
косметическое — модуль обязан снимать все свои числа в ОДНОМ прогоне на ОДНОМ `as_of`
(`ai/anti-patterns.md`, «сегодня против вчера»).
"""

from __future__ import annotations

from collections.abc import Iterator

import pyodbc
import pytest

from src.config.settings import MissingSettingError, load_mssql_settings, load_retry_settings
from src.db.connection import get_connection


@pytest.fixture(scope="module")
def conn() -> Iterator[pyodbc.Connection]:
    """Соединение с BI на модуль; недоступность — громкий `skip`, а не `ERROR`."""
    try:
        settings = load_mssql_settings()
        retry = load_retry_settings()
    except MissingSettingError as exc:
        pytest.skip(
            f"BI НЕДОСТУПНА (настройки не заданы): {exc}. Это НЕ успех и НЕ дефект — тесты модуля "
            "не выполнялись. Задайте MSSQL_* в .env или в CI/CD Variables."
        )
    try:
        cm = get_connection(settings, retry)
        connection = cm.__enter__()
    except pyodbc.Error as exc:
        pytest.skip(
            f"BI НЕДОСТУПНА (соединение не открылось после {retry.attempts} попыток): {exc}. "
            "Это НЕ успех и НЕ дефект — тесты модуля не выполнялись. Проверьте сеть, VPN и "
            f"доступность {settings.host}/{settings.database}."
        )
    try:
        yield connection
    finally:
        cm.__exit__(None, None, None)
