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


# --- Фича 003: пороги устаревания as_of (FR-018) ---
# Значения по умолчанию — решение владельца (/speckit-clarify, 2026-08-04): 24 ч → отказ,
# 12 ч → предупреждение. Настраиваемые, чтобы ужесточить для расчётных этапов 6–8 и ослабить для
# разовой диагностики без правки кода.
DEFAULT_AS_OF_ERROR_HOURS = 24.0
DEFAULT_AS_OF_WARN_HOURS = 12.0


@dataclass(frozen=True)
class AsOfThresholds:
    """Пороги давности as_of в часах: warn_hours <= error_hours."""

    error_hours: float = DEFAULT_AS_OF_ERROR_HOURS
    warn_hours: float = DEFAULT_AS_OF_WARN_HOURS

    def __post_init__(self) -> None:
        if self.error_hours <= 0 or self.warn_hours <= 0:
            raise MissingSettingError("Пороги as_of должны быть положительными")
        if self.warn_hours > self.error_hours:
            raise MissingSettingError(
                f"Порог предупреждения ({self.warn_hours} ч) не может быть больше "
                f"порога отказа ({self.error_hours} ч)"
            )


def load_as_of_thresholds(
    error_hours: float | None = None, warn_hours: float | None = None
) -> AsOfThresholds:
    """Пороги as_of: CLI-аргумент > env (AS_OF_ERROR_HOURS / AS_OF_WARN_HOURS) > дефолт."""
    load_dotenv()
    return AsOfThresholds(
        error_hours=(
            error_hours
            if error_hours is not None
            else float(os.environ.get("AS_OF_ERROR_HOURS", DEFAULT_AS_OF_ERROR_HOURS))
        ),
        warn_hours=(
            warn_hours
            if warn_hours is not None
            else float(os.environ.get("AS_OF_WARN_HOURS", DEFAULT_AS_OF_WARN_HOURS))
        ),
    )


def load_as_of_policy(cli_override: str | None = None) -> str:
    """Политика согласованности: CLI-аргумент > AS_OF_POLICY > `strict`."""
    load_dotenv()
    value = (cli_override or os.environ.get("AS_OF_POLICY") or "strict").strip().lower()
    if value not in ("strict", "latest"):
        raise MissingSettingError(f"Неизвестная политика as_of: {value!r} (ожидалось strict|latest)")
    return value


def load_request_balances_source(cli_override: str | None = None) -> str:
    """Источник остатков заявок: CLI-аргумент > REQUEST_BALANCES_SOURCE > дефолт из resolved_params.

    Дефолт `itogi` — не «по инерции», а результат обязательной сверки REQ-3: движения
    `ОстаткиЗаявок` в BI исторически неполны (см. specs/003-*/research.md §4).
    """
    from src.config.resolved_params import REQUEST_BALANCES_SOURCE_DEFAULT

    load_dotenv()
    value = (
        cli_override or os.environ.get("REQUEST_BALANCES_SOURCE") or REQUEST_BALANCES_SOURCE_DEFAULT
    ).strip().lower()
    if value not in ("itogi", "moves", "itogi_plus_delta"):
        raise MissingSettingError(
            f"Неизвестный источник остатков заявок: {value!r} "
            "(ожидалось itogi|moves|itogi_plus_delta)"
        )
    return value
