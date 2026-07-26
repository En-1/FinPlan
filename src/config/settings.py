"""Параметры прогона: период, GUID-путь, подключение к MSSQL, retry.

Источник значений — переменные окружения (.env локально, GitLab CI/CD Variables в test/prod) и
CLI-аргументы (src/cli.py). Секреты никогда не читаются из кода/конфиг-файлов репозитория —
только из окружения (конституция, принцип VII; FR-010).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


class MissingSettingError(RuntimeError):
    """Обязательная переменная окружения не задана."""


@dataclass(frozen=True)
class MssqlConnectionSettings:
    host: str
    user: str
    password: str
    database: str
    odbc_driver: str = "ODBC Driver 18 for SQL Server"


@dataclass(frozen=True)
class RetrySettings:
    attempts: int
    backoff_seconds: float


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise MissingSettingError(
            f"Обязательная переменная окружения {name} не задана "
            "(см. .env.example / GitLab CI/CD Variables)"
        )
    return value


def load_mssql_settings() -> MssqlConnectionSettings:
    load_dotenv()
    return MssqlConnectionSettings(
        host=_require_env("MSSQL_HOST"),
        user=_require_env("MSSQL_USER"),
        password=_require_env("MSSQL_PASSWORD"),
        database=os.environ.get("MSSQL_DATABASE", "bigsoft5_bi_storage"),
        odbc_driver=os.environ.get("FINPLAN_ODBC_DRIVER", "ODBC Driver 18 for SQL Server"),
    )


def load_retry_settings() -> RetrySettings:
    load_dotenv()
    return RetrySettings(
        attempts=int(os.environ.get("FINPLAN_RETRY_ATTEMPTS", "3")),
        backoff_seconds=float(os.environ.get("FINPLAN_RETRY_BACKOFF_SECONDS", "2")),
    )


# Каталог вывода Excel-отчёта по запуску (этап 2, FR-012). Не секрет — обычная переменная окружения
# (docs/deployment-profile.md: REPORT_OUTPUT_DIR). По умолчанию — ./out относительно текущего каталога
# прогона (в CI переопределяется на каталог артефактов).
DEFAULT_REPORT_OUTPUT_DIR = "out"


def load_report_output_dir(cli_override: str | None = None) -> str:
    """Каталог для .xlsx-отчёта: CLI-аргумент > REPORT_OUTPUT_DIR > значение по умолчанию."""
    load_dotenv()
    if cli_override:
        return cli_override
    return os.environ.get("REPORT_OUTPUT_DIR") or DEFAULT_REPORT_OUTPUT_DIR
