"""Контракт настроек публикации: коды возврата, обязательность секретов, дефолты.

Заведено по находке финального `verifier`: **must-fix предыдущего ревью можно было откатить, и ни один
тест не покраснел бы.** Мутации «`MissingSettingError(FinplanRunError)` → `(RuntimeError)`» и
«`exit_code = 20` → `1`» проходили зелёными на всех 390 проверках — то есть прогон снова начал бы
отдавать трейсбек и код 1 вместо кода 20, а обнаружилось бы это только в аварии, где диагностика нужнее
всего. Асимметрия была особенно заметна на фоне кода 19, который удержан двумя тестами.

Здесь же закреплены значения, задокументированные в трёх местах (`.env.example`, `quickstart.md`,
`docs/deployment-profile.md`), но не проверявшиеся нигде: обязательность логина и пароля без токена и
таймаут по умолчанию. Документация, которую ничто не удерживает, расходится с кодом молча.
"""

from __future__ import annotations

import pytest

from src.config.settings import (
    MissingSettingError,
    load_publisher_settings,
    load_register_settings,
)
from src.models.errors import FinplanRunError

#: Все переменные публикации — чтобы окружение теста было заведомо чистым.
SERVICE_VARS = (
    "FINPLAN_SERVICE_URL",
    "FINPLAN_SERVICE_USER",
    "FINPLAN_SERVICE_PASSWORD",
    "FINPLAN_SERVICE_TOKEN",
    "FINPLAN_SERVICE_TIMEOUT_SECONDS",
    "FINPLAN_SERVICE_ATTEMPTS",
    "FINPLAN_SERVICE_BACKOFF_SECONDS",
)

_STUB_CREDENTIAL = "z" * 10


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Убрать переменные публикации и запретить подхват `.env`.

    Без подавления `load_dotenv` тест зависел бы от машины разработчика: локальный `.env` мог бы задать
    то, отсутствие чего мы проверяем.
    """
    for name in SERVICE_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("src.config.settings.load_dotenv", lambda *a, **k: False)


# --- код возврата: отсутствие переменной — не трейсбек -------------------------------------------


def test_missing_setting_is_a_run_error_not_a_bare_runtime_error() -> None:
    """Иначе прогон отдаёт код 1, неотличимый от опечатки в аргументе (`src/cli.py` ловит только
    `FinplanRunError`). Это откат must-fix code-review, и он обязан краснеть."""
    assert issubclass(MissingSettingError, FinplanRunError)


def test_missing_setting_carries_its_own_exit_code() -> None:
    """Код 20 объявлен в `quickstart.md` — значение, а не просто «не ноль»."""
    assert MissingSettingError.exit_code == 20
    assert MissingSettingError.exit_code not in {10, 11, 12, 13, 14, 15, 16, 17, 18, 19}


def test_unset_service_url_raises_the_run_error(clean_env: None) -> None:
    with pytest.raises(MissingSettingError, match="FINPLAN_SERVICE_URL"):
        load_publisher_settings()


# --- обязательность учётных данных ---------------------------------------------------------------


def test_login_and_password_are_required_without_a_token(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-025: без токена логин и пароль обязательны.

    Мутация «`_require_env` → `os.environ.get(..., "")`» выживала, а её цена — пустой пароль, уехавший
    в `POST /auth/login`: отказ пришёл бы от сервиса и выглядел бы как проблема доступа, а не как
    незаданное окружение.
    """
    monkeypatch.setenv("FINPLAN_SERVICE_URL", "https://service.invalid")
    with pytest.raises(MissingSettingError, match="FINPLAN_SERVICE_USER"):
        load_publisher_settings()

    monkeypatch.setenv("FINPLAN_SERVICE_USER", "кто-то")
    with pytest.raises(MissingSettingError, match="FINPLAN_SERVICE_PASSWORD"):
        load_publisher_settings()

    monkeypatch.setenv("FINPLAN_SERVICE_PASSWORD", _STUB_CREDENTIAL)
    settings = load_publisher_settings()
    assert settings.user == "кто-то"
    assert settings.token is None


def test_a_given_token_makes_login_and_password_optional(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Токен, выданный извне, — законный обход логина; требовать пароль тогда незачем."""
    monkeypatch.setenv("FINPLAN_SERVICE_URL", "https://service.invalid")
    monkeypatch.setenv("FINPLAN_SERVICE_TOKEN", "jwt.from.env")
    settings = load_publisher_settings()
    assert settings.token == "jwt.from.env"
    assert (settings.user, settings.password) == ("", "")


def test_register_settings_require_their_own_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`FINPLAN_REGISTER_*` — отдельная учётная запись, и её отсутствие тоже код 20, не трейсбек."""
    monkeypatch.setattr("src.config.settings.load_dotenv", lambda *a, **k: False)
    for name in ("FINPLAN_REGISTER_HOST", "FINPLAN_REGISTER_USER", "FINPLAN_REGISTER_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(MissingSettingError, match="FINPLAN_REGISTER_HOST"):
        load_register_settings()


# --- дефолты, задокументированные в трёх местах --------------------------------------------------


def test_documented_defaults_hold(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """600 с / 3 попытки / 2 с — значения из `.env.example`, `quickstart.md`, `deployment-profile.md`.

    Таймаут именно 600 с, а не «какой-нибудь»: `detail` идёт одной транзакцией, и таймаут, рассчитанный
    на короткий запрос, обрывал бы успешную загрузку на сервере, оставляя клиенту неизвестный исход.
    """
    monkeypatch.setenv("FINPLAN_SERVICE_URL", "https://service.invalid")
    monkeypatch.setenv("FINPLAN_SERVICE_TOKEN", "jwt.from.env")
    settings = load_publisher_settings()
    assert settings.timeout_seconds == 600.0
    assert settings.attempts == 3
    assert settings.backoff_seconds == 2.0


def test_defaults_are_overridable_from_the_environment(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FINPLAN_SERVICE_URL", "https://service.invalid")
    monkeypatch.setenv("FINPLAN_SERVICE_TOKEN", "jwt.from.env")
    monkeypatch.setenv("FINPLAN_SERVICE_TIMEOUT_SECONDS", "90")
    monkeypatch.setenv("FINPLAN_SERVICE_ATTEMPTS", "5")
    monkeypatch.setenv("FINPLAN_SERVICE_BACKOFF_SECONDS", "0.5")
    settings = load_publisher_settings()
    assert (settings.timeout_seconds, settings.attempts, settings.backoff_seconds) == (90.0, 5, 0.5)
