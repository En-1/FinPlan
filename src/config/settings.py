"""Параметры прогона: период, GUID-путь, подключение к MSSQL, retry.

Источник значений — переменные окружения (.env локально, GitLab CI/CD Variables в test/prod) и
CLI-аргументы (src/cli.py). Секреты никогда не читаются из кода/конфиг-файлов репозитория —
только из окружения (конституция, принцип VII; FR-010).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

from src.models.errors import FinplanRunError


class MissingSettingError(FinplanRunError):
    """Обязательная переменная окружения не задана.

    Наследник `FinplanRunError`, а не `RuntimeError`: иначе отсутствие переменной давало оператору
    трейсбек и код возврата 1, неотличимый от опечатки в аргументе. Для прогона по расписанию это
    разница между «почини окружение» и «почини вызов» (найдено на code-review).
    """

    exit_code = 20


@dataclass(frozen=True)
class MssqlConnectionSettings:
    """Подключение к MS SQL.

    `password` исключён из `repr`: объект уезжает в `get_connection` и попадает в traceback при любом
    сбое соединения — то есть ровно тем путём, ради которого секреты и держат вне текстового
    представления (принцип VII; найдено на code-review вместе с тем же дефектом у публикации).
    """

    host: str
    user: str
    database: str
    password: str = field(repr=False, default="")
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


# --- Фича 004: регистр выборки (захват входных данных) ---
# Регистр живёт в `app_fin_plan_db` (соседний контур). Подключение — ТОЛЬКО read-only: писать в БД
# заданию нельзя и не будет можно, запись идёт через сервис (конституция, принцип III; контракт §7).
DEFAULT_CAPTURE_DIR = "out/captures"


@dataclass(frozen=True)
class CaptureProbeSettings:
    """Параметры пробы стабильности батча BI (FR-001).

    Значения по умолчанию выбраны по наблюдённому разбросу завершения батча (08:17 / 08:29 / 08:34 /
    09:02): предел ожидания обязан покрывать разброс от раннего старта, иначе задание падало бы в дни
    позднего батча. По расписанию ориентироваться MUST NOT — решает только проба.
    """

    interval_seconds: float = 60.0
    attempts: int = 10
    deadline_minutes: float = 45.0

    def __post_init__(self) -> None:
        if self.interval_seconds <= 0 or self.attempts < 1 or self.deadline_minutes <= 0:
            raise MissingSettingError(
                "Параметры пробы стабильности должны быть положительными "
                f"(interval={self.interval_seconds}, attempts={self.attempts}, "
                f"deadline={self.deadline_minutes})"
            )


def load_capture_probe_settings(
    interval_seconds: float | None = None,
    attempts: int | None = None,
    deadline_minutes: float | None = None,
) -> CaptureProbeSettings:
    """Параметры пробы: CLI-аргумент > env (`CAPTURE_PROBE_*`) > дефолт."""
    load_dotenv()
    return CaptureProbeSettings(
        interval_seconds=(
            interval_seconds
            if interval_seconds is not None
            else float(os.environ.get("CAPTURE_PROBE_INTERVAL_SECONDS", "60"))
        ),
        attempts=(
            attempts if attempts is not None else int(os.environ.get("CAPTURE_PROBE_ATTEMPTS", "10"))
        ),
        deadline_minutes=(
            deadline_minutes
            if deadline_minutes is not None
            else float(os.environ.get("CAPTURE_PROBE_DEADLINE_MINUTES", "45"))
        ),
    )


def load_capture_dir(cli_override: str | None = None) -> str:
    """Каталог локальных захватов: CLI-аргумент > `FINPLAN_CAPTURE_DIR` > дефолт."""
    load_dotenv()
    if cli_override:
        return cli_override
    return os.environ.get("FINPLAN_CAPTURE_DIR") or DEFAULT_CAPTURE_DIR


def load_register_settings() -> MssqlConnectionSettings:
    """Подключение к БД регистра (`app_fin_plan_db`) — read-only.

    Отдельные переменные `FINPLAN_REGISTER_*`, а не переиспользование `MSSQL_*`: это другой сервер
    (BI — POWERBIDB, регистр — SRV-DEV) и другая учётная запись. Общая пара переменных означала бы,
    что одна опечатка в окружении направляет запрос не в ту БД, а такой отказ тихий.
    """
    load_dotenv()
    return MssqlConnectionSettings(
        host=_require_env("FINPLAN_REGISTER_HOST"),
        user=_require_env("FINPLAN_REGISTER_USER"),
        password=_require_env("FINPLAN_REGISTER_PASSWORD"),
        database=os.environ.get("FINPLAN_REGISTER_DATABASE", "app_fin_plan_db"),
        odbc_driver=os.environ.get("FINPLAN_ODBC_DRIVER", "ODBC Driver 18 for SQL Server"),
    )


@dataclass(frozen=True)
class PublisherSettings:
    """Параметры публикации захвата через сервис `fin-plan`.

    `repr=False` у пароля и токена — не украшение: dataclass печатает **все** поля, и любой
    `logger.exception`, `repr(settings)` в отладке или попадание объекта в traceback вынесли бы секрет
    в журнал (принцип VII).

    Таймаут по умолчанию 600 с: `detail` — сотни тысяч строк одной транзакцией, и таймаут, рассчитанный
    на короткий запрос, обрывал бы успешную загрузку на сервере, оставляя клиенту неизвестный исход.
    """

    base_url: str
    user: str
    password: str = field(repr=False, default="")
    token: str | None = field(repr=False, default=None)
    timeout_seconds: float = 600.0
    attempts: int = 3
    backoff_seconds: float = 2.0
    #: Фича 010 (М1б): read-timeout «попытки №0» POST публикации. Живой ответ раньше него — прежний
    #: путь (опрос регистра не включается); транспортный сбой после него — вход в опрос регистра.
    #: 90 с отделяет быстрые ответы (summary 2–5 с, sales ~3 мин) от зависания balances (660.9 с,
    #: поезд 9.12): суммарный конверт 90+600 покрывает позднюю видимость версии без траты страховки.
    post_timeout_seconds: float = 90.0
    #: Период цикла опроса регистра (с): GET /batches лёгкий, но долбить сервис чаще незачем.
    poll_interval_seconds: float = 5.0
    #: Бюджет опроса от первого цикла (с): стена, после которой — страховочный повтор POST.
    #: 0 — опрос выключен (транспортный сбой сразу уходит в страховку): откат к поведению до фичи.
    poll_budget_seconds: float = 600.0


def load_publisher_settings() -> PublisherSettings:
    """Параметры публикации захвата через сервис `fin-plan` (FR-025).

    Отдельные переменные `FINPLAN_SERVICE_*`, как и у регистра: это третий контур со своей учётной
    записью, и переиспользование чужой пары означало бы, что одна опечатка отправляет данные не туда.

    Авторизация — логин/пароль → JWT (решение владельца; у сервиса нет выдачи долгоживущих токенов).
    `FINPLAN_SERVICE_TOKEN` поддержан как обход логина для прогонов, где токен уже выдан извне; если
    он не задан, обязательны логин и пароль. Ни одно из значений в журнал не пишется.

    Таймаут по умолчанию 600 с, а не общий retry-таймаут: `detail` — сотни тысяч строк одной
    транзакцией, и таймаут, рассчитанный на короткий запрос, обрывал бы успешную загрузку на сервере,
    оставляя клиенту неизвестный исход.
    """
    load_dotenv()
    token = os.environ.get("FINPLAN_SERVICE_TOKEN") or None
    return PublisherSettings(
        base_url=_require_env("FINPLAN_SERVICE_URL"),
        user="" if token else _require_env("FINPLAN_SERVICE_USER"),
        password="" if token else _require_env("FINPLAN_SERVICE_PASSWORD"),
        token=token,
        timeout_seconds=float(os.environ.get("FINPLAN_SERVICE_TIMEOUT_SECONDS", "600")),
        attempts=int(os.environ.get("FINPLAN_SERVICE_ATTEMPTS", "3")),
        backoff_seconds=float(os.environ.get("FINPLAN_SERVICE_BACKOFF_SECONDS", "2")),
        # Фича 010 (М1б): короткий read-timeout попытки №0 + период/бюджет опроса регистра
        # (docs: specs/010-*/contracts/publish-confirmation.md §2). FINPLAN_SERVICE_TIMEOUT_SECONDS
        # НЕ переопределяется: полный таймаут страховочных повторов и логина — решение владельца (М1а).
        post_timeout_seconds=float(os.environ.get("FINPLAN_SERVICE_POST_TIMEOUT_SECONDS", "90")),
        poll_interval_seconds=float(os.environ.get("FINPLAN_SERVICE_POLL_INTERVAL_SECONDS", "5")),
        poll_budget_seconds=float(os.environ.get("FINPLAN_SERVICE_POLL_BUDGET_SECONDS", "600")),
    )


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


def load_reserve_match(cli_override: str | None = None) -> str:
    """Режим сопоставления резерва в B6: CLI-аргумент > `RESERVE_MATCH` > дефолт `ka` (фича 005).

    Дефолт `ka` — соединение по естественному ключу строки. `bridge` воспроизводит **известный
    дефект** ради замера «до/после» на одном `as_of` и публиковать в нём отчёт нельзя (проверяется в
    `src/cli.py`); блок при этом выходит за область определения инварианта.
    """
    from src.config.resolved_params import RESERVE_MATCH_DEFAULT, RESERVE_MATCH_MODES

    load_dotenv()
    value = (
        cli_override or os.environ.get("RESERVE_MATCH") or RESERVE_MATCH_DEFAULT
    ).strip().lower()
    if value not in RESERVE_MATCH_MODES:
        raise MissingSettingError(
            f"Неизвестный режим сопоставления резерва: {value!r} "
            f"(ожидалось {'|'.join(RESERVE_MATCH_MODES)})"
        )
    return value
