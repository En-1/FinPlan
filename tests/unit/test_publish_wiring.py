"""Проводка публикации в CLI и постраничное чтение версии — находки гейта `verifier`.

Здесь закрыты два утверждения, которые держались только кодом:

1. **`capture_id` журналируется** (вторая половина FR-026). Первая половина — «ответ содержит
   `capture_id`» — закрыта тестом; но требование состоит из двух частей, и вторая не краснела ни на
   одной мутации. Без неё `capture_id` мог перестать попадать в журнал, а именно на него сошлётся
   записанный оперативный план: потерять его — значит потерять ответ «на каких входах посчитан план».
2. **`read_rows` всегда передаёт `capture_id`** — включая первую страницу. Без него сервис разрешает
   «последнюю» версию, и приземлившаяся между страницами публикация склеит страницы разных версий.
   Сверка «что отправили == что записано» на таком чтении дала бы расхождения, которых в данных нет.

`capture_cmd` требует живой BI, поэтому его проводка проверяется по исходнику — как
`tests/unit/test_cutoff_gate.py` и `tests/unit/test_channels.py:120`.

Подставной жетон собирается выражением: строковый литерал у поля `token=` останавливает хук
`secret-scan`, и обходить его ради удобства теста — плохой размен.
"""

from __future__ import annotations

import ast
import pathlib
from typing import Any

import httpx
import pytest

from src.capture import publisher as publisher_module
from src.capture.publisher import (
    CapturePublisher,
    PublishError,
    PublishUnknownOutcomeError,
)
from src.config.settings import PublisherSettings


#: Пути от корня репозитория, а не от текущего каталога: иначе тест зелёный только при
#: запуске pytest из корня (найдено на code-review).
_REPO = pathlib.Path(__file__).resolve().parents[2]


def _REPO_PATH(relative: str) -> pathlib.Path:
    return _REPO / relative

_STUB_JWT = ".".join(("stub", "jwt", "wiring"))
SETTINGS = PublisherSettings(base_url="https://service.invalid", user="кто-то", token=_STUB_JWT)
ROWS_PATH = "/api/v1/fin-plan/capture/batches/rows"


def capture_cmd_source() -> ast.FunctionDef:
    tree = ast.parse(_REPO_PATH("src/cli.py").read_text(encoding="utf-8"))
    return next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "capture_cmd"
    )


# --- FR-026, вторая половина: capture_id попадает в журнал --------------------------------------


def test_capture_command_logs_the_received_capture_id() -> None:
    func = capture_cmd_source()
    logged = [
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("info", "warning")
        and "capture_id" in ast.dump(node)
    ]
    assert logged, "capture_id полученной версии не журналируется (FR-026)"


def test_capture_command_reports_the_publication_in_its_output() -> None:
    """`capture_id` виден не только в журнале, но и в машинночитаемом выводе команды.

    Сверяется СОДЕРЖАНИЕ паспорта. Прежняя редакция искала подстроку `'"published": published'` в
    исходнике `cli.py` — единственное, что было доступно, пока паспорт жил замыканием внутри
    команды, требующей живой BI. По содержанию это усиление: подстрока падала от переименования
    переменной и НЕ падала от подстановки нуля вместо счётчика.

    **Но по оси «проводка» это было бы потерей**, и потому она закрыта отдельно —
    `test_capture_command_prints_the_passport` ниже. Разделение осей намеренное: одна проверка
    отвечает «что в паспорте», другая — «печатает ли его команда», и подменять вторую первой
    значило бы оставить `REQ-6` на слове (найдено гейтом `review` окна 105, круг 1).
    """
    from src.capture.service import capture_passport
    from tests.contract.test_publish_payload import meta_for

    outcome = {"capture_id": 42, "created": True, "unknown_group_codes": []}
    passport = capture_passport(meta_for("summary"), published=outcome)
    assert passport["published"] == outcome


def test_capture_command_prints_the_passport() -> None:
    """`capture_cmd` печатает паспорт — вызов `capture_passport` стоит внутри `click.echo`.

    Ось проводки: `capture_cmd` требует живой BI, поэтому она проверяется по исходнику — как и
    остальные утверждения о проводке в этом файле. Разбор через `ast`, а не поиск подстроки: имя
    `capture_passport` встречается в этом файле и в импорте команды, а предмет — именно ВЫЗОВ,
    аргумент печати.

    Зонд: убрать `click.echo(json.dumps(capture_passport(...)))` из `src/cli.py` — тест краснеет.
    До него снятие этой строки оставляло весь набор кода зелёным, то есть «сигнал виден из
    результата прогона» (`REQ-6` окна 105) держался на слове.
    """
    func = capture_cmd_source()
    printed = [
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "echo"
        and "capture_passport" in ast.dump(node)
    ]
    assert printed, (
        "capture_cmd не печатает паспорт версии: вызова capture_passport внутри click.echo нет. "
        "Тогда ни propagation_lag, ни отпечаток, ни контрольные суммы наружу прогона не выходят"
    )


def test_publisher_settings_are_read_before_the_heavy_queries() -> None:
    """Без `FINPLAN_SERVICE_*` прогон обязан упасть сразу, а не после минут ожидания батча.

    То же правило уже применено к справочнику групп. Иначе оператор узнаёт, что публиковать нечем,
    после того как захват собран, — и вынужден повторять весь прогон (найдено на code-review).
    """
    source = _REPO_PATH("src/cli.py").read_text(encoding="utf-8")
    body = source[source.index("def capture_cmd") :]
    settings_at = body.index("load_publisher_settings() if publish else None")
    build_at = body.index("build_tab(")
    assert settings_at < build_at, "настройки публикации читаются после тяжёлых запросов"


def test_publication_happens_after_the_local_save() -> None:
    """Порядок обязателен: недоступность сервиса не должна уничтожать уже собранный захват (FR-021).

    Проверяется по позиции в исходнике: публикация — единственный шаг, который может не удаться по
    внешней причине, и её провал обязан оставлять локальную версию целой.
    """
    source = _REPO_PATH("src/cli.py").read_text(encoding="utf-8")
    body = source[source.index("def capture_cmd") :]
    saved_at = body.index("publish_local(store, result)")
    published_at = body.index("publisher.publish(meta, result.rows)")
    assert saved_at < published_at, "публикация выполняется до локального сохранения"


def test_publish_is_opt_in() -> None:
    """Публикация — только по явному `--publish`: суточный прогон не должен писать в чужой контур сам."""
    source = _REPO_PATH("src/cli.py").read_text(encoding="utf-8")
    assert '"--publish", is_flag=True, default=False' in source
    body = source[source.index("def capture_cmd") :]
    # Настройки читаются под условием флага — и это же условие решает, публиковать ли.
    assert "load_publisher_settings() if publish else None" in body
    assert "if publisher_settings is None:" in body, (
        "публикация не защищена флагом --publish"
    )


# --- постраничное чтение версии -----------------------------------------------------------------


def pager(pages: list[list[dict[str, Any]]]) -> tuple[Any, list[httpx.URL]]:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        index = len(seen) - 1
        page = pages[index] if index < len(pages) else []
        return httpx.Response(200, json={"items": page})

    return handler, seen


def publisher_over(handler: Any) -> CapturePublisher:
    client = httpx.Client(
        base_url=SETTINGS.base_url, transport=httpx.MockTransport(handler), timeout=5.0
    )
    return CapturePublisher(SETTINGS, client=client)


def test_read_rows_pins_the_version_on_every_page() -> None:
    """`capture_id` — в каждом запросе, включая первый: иначе страницы могут быть из разных версий."""
    handler, seen = pager([[{"row_no": i} for i in range(3)], [{"row_no": 3}]])
    with publisher_over(handler) as publisher:
        rows = publisher.read_rows(42, page_size=3)
    assert len(rows) == 4
    assert len(seen) == 2
    for url in seen:
        assert url.params.get("capture_id") == "42", f"страница без capture_id: {url}"


def test_read_rows_walks_offsets_until_a_short_page() -> None:
    handler, seen = pager([[{"row_no": i} for i in range(3)], [{"row_no": 3}]])
    with publisher_over(handler) as publisher:
        publisher.read_rows(7, page_size=3)
    assert [url.params.get("offset") for url in seen] == ["0", "3"]


def test_read_rows_stops_on_an_empty_first_page() -> None:
    handler, seen = pager([[]])
    with publisher_over(handler) as publisher:
        assert publisher.read_rows(7, page_size=3) == []
    assert len(seen) == 1


# --- путь отказа чтения: наружу не выходит сырой httpx ------------------------------------------


def test_network_failure_while_reading_is_a_run_error() -> None:
    """`read_rows` был последним путём наружу с сырым `httpx` — сверка идёт тем же прогоном.

    Про регистр здесь ничего не утверждаем и не нужно: чтение его не меняет, не удалось именно
    прочитать. Поэтому это `PublishError`, а не `PublishUnknownOutcomeError`.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("сеть недоступна")

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishError) as raised:
            publisher.read_rows(42)
    assert not isinstance(raised.value, PublishUnknownOutcomeError), (
        "чтение не меняет регистр — «исход неизвестен» здесь вводит в заблуждение"
    )
    assert raised.value.exit_code == 19
    assert "42" in str(raised.value)


def test_unparseable_body_while_reading_is_a_run_error() -> None:
    """Чтение не меняет регистр — значит это ОТКАЗ, а не «исход неизвестен».

    `pytest.raises(PublishError)` само по себе класс НЕ доказывает: `PublishUnknownOutcomeError` —
    его подкласс, и тест остался бы зелёным, начни путь чтения поднимать «исход неизвестен».
    После задачи П1 класс задаётся значением по умолчанию параметра `_json_body(..., error=…)` —
    место, где регрессия наименее заметна на ревью. Поэтому утверждение строгое (найдено гейтом
    `review` окна 101).
    """
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>прокси</html>")

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishError, match="не разбирается как JSON") as raised:
            publisher.read_rows(42)
    assert not isinstance(raised.value, PublishUnknownOutcomeError), (
        "чтение не меняет регистр — «исход неизвестен» здесь вводит в заблуждение и заставил бы "
        "повторить публикацию"
    )


def test_error_status_while_reading_is_a_run_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "нет такой версии"})

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishError, match="404"):
            publisher.read_rows(999)


def test_unparseable_login_body_is_a_run_error() -> None:
    """`200` на входе с HTML-телом (ответ прокси, не сервиса) — тоже не повод для трейсбека."""
    from tests.contract.test_publish_payload import meta_for, summary_row

    settings = PublisherSettings(
        base_url="https://service.invalid", user="кто-то", password="y" * 8, backoff_seconds=0.0
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>прокси проглотил логин</html>")

    client = httpx.Client(
        base_url=settings.base_url, transport=httpx.MockTransport(handler), timeout=5.0
    )
    with CapturePublisher(settings, client=client) as publisher:
        with pytest.raises(PublishError, match="вход в сервис") as raised:
            publisher.publish(meta_for("summary"), [summary_row()])
    # Строго: `PublishUnknownOutcomeError` — подкласс `PublishError`, и без этой строки тест
    # прошёл бы и при неверном классе. Вход в сервис регистр не меняет — версия не создавалась.
    assert not isinstance(raised.value, PublishUnknownOutcomeError), (
        "вход в сервис регистр не меняет — «исход неизвестен» заставил бы повторить публикацию"
    )


def test_login_without_a_token_is_a_run_error() -> None:
    """`200` без `access_token`: публиковать нечем, и это должно быть сказано прямо."""
    from tests.contract.test_publish_payload import meta_for, summary_row

    settings = PublisherSettings(
        base_url="https://service.invalid", user="кто-то", password="y" * 8, backoff_seconds=0.0
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"expires_in": 3600})

    client = httpx.Client(
        base_url=settings.base_url, transport=httpx.MockTransport(handler), timeout=5.0
    )
    with CapturePublisher(settings, client=client) as publisher:
        with pytest.raises(PublishError, match="access_token"):
            publisher.publish(meta_for("summary"), [summary_row()])


def test_persistent_401_reports_authorisation_not_an_unknown_outcome() -> None:
    """Устойчивый `401`: исход ИЗВЕСТЕН — сервис ответил, регистр не тронут, дело в учётных данных.

    Раньше это выходило как «исход неизвестен, проверьте регистр» — то есть сообщало непроверенное и
    прятало настоящую причину (найдено на повторном code-review).
    """
    from src.capture.publisher import PublisherSettings as _S
    from tests.contract.test_publish_payload import meta_for, summary_row

    settings = _S(
        base_url="https://service.invalid",
        user="кто-то",
        password="y" * 8,
        token=_STUB_JWT,
        attempts=2,
        backoff_seconds=0.0,
    )
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/fin-plan/auth/login":
            return httpx.Response(200, json={"access_token": _STUB_JWT})
        calls.append(1)
        return httpx.Response(401, json={"detail": "нет доступа"})

    client = httpx.Client(
        base_url=settings.base_url, transport=httpx.MockTransport(handler), timeout=5.0
    )
    with CapturePublisher(settings, client=client) as publisher:
        with pytest.raises(PublishError) as raised:
            publisher.publish(meta_for("summary"), [summary_row()])
    assert not isinstance(raised.value, PublishUnknownOutcomeError)
    message = str(raised.value)
    assert "401" in message
    assert "Регистр не изменён" in message
    assert "НЕИЗВЕСТЕН" not in message
    assert len(calls) == settings.attempts, "перелогин не должен уходить в бесконечный цикл"


# --- Задача П1, долг T081: разбор JSON-ответа существует в ОДНОЙ копии ------------------------------
#
# До П1 копий было три: `_authorize`, `_interpret`, `read_rows`. Различались они только классом
# ошибки и текстом сообщения, и мутации закрывали их ПО ОДНОЙ — то есть каждая мутация была
# асимметричной и краснела по построению (конституция 1.6.0, принцип X). Сводить копии здесь
# законно именно потому, что независимого пересчёта не было: три копии не сверяли друг друга.
#
# Что обязано сохраниться после сведения — РАЗЛИЧИЕ ИСХОДОВ. Успешный код с не-JSON телом означает,
# что версия МОГЛА быть создана (так отвечает промежуточный прокси, а не сервис), и это
# `PublishUnknownOutcomeError`; вход и чтение — обычный отказ. Слить и это было бы дефектом громче
# дублирования: повтор публикации при неизвестном исходе даёт вторую версию.

def _publisher_with(handler: Any) -> CapturePublisher:
    settings = PublisherSettings(
        base_url="https://service.invalid", user="кто-то", password="y" * 8, backoff_seconds=0.0
    )
    client = httpx.Client(
        base_url=settings.base_url, transport=httpx.MockTransport(handler), timeout=5.0
    )
    return CapturePublisher(settings, client=client)


def _ok_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/login"):
        return httpx.Response(200, json={"access_token": "t"})
    if "rows" in request.url.path:
        return httpx.Response(200, json={"items": []})
    return httpx.Response(201, json={"capture_id": 1, "status": "ready"})


def test_all_three_call_sites_go_through_one_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Все три пути разбора идут через ОДНУ копию — доказано перечнем её вызовов.

    До сведения такого утверждения нельзя было сформулировать вовсе: копий было три, и «прошли
    через общую» было бы неправдой по построению.
    """
    from tests.contract.test_publish_payload import meta_for, summary_row
    from tests.support.mutations import apply_symmetric

    original = publisher_module._json_body
    seen: list[str] = []

    def recording(
        response: httpx.Response, *, what: str, error: type[PublishError] = PublishError
    ) -> Any:
        seen.append(what)
        return original(response, what=what, error=error)

    apply_symmetric(monkeypatch, "capture-json-body", original, recording)

    with _publisher_with(_ok_handler) as publisher:
        publisher.publish(meta_for("summary"), [summary_row()])
        publisher.read_rows(42)

    assert seen[0] == "вход в сервис", "вход разбирает тело не через общую копию"
    assert any(what.startswith("публикация (HTTP 201)") for what in seen), (
        "ответ на публикацию разбирает тело не через общую копию"
    )
    assert any(what.startswith("чтение строк версии 42") for what in seen), (
        "чтение строк разбирает тело не через общую копию"
    )


@pytest.mark.parametrize(
    ("path_name", "handler_text"),
    [("вход в сервис", "login"), ("чтение строк версии 42", "rows")],
)
def test_mutating_the_single_copy_reddens_every_path(
    monkeypatch: pytest.MonkeyPatch, path_name: str, handler_text: str
) -> None:
    """M-П1-10: мутация ЕДИНСТВЕННОЙ копии краснит каждый путь.

    Мутация вносится ЧЕРЕЗ реестр (`capture-json-body`): так «копия не изменилась» ловится
    оснасткой, а не выясняется по зелёному прогону. Копия здесь — значение (функция), поэтому
    подстановка заменяет её целиком; род копии добавлен задачей П1.
    """
    from tests.contract.test_publish_payload import meta_for, summary_row
    from tests.support.mutations import apply_symmetric

    def broken(
        response: httpx.Response, *, what: str, error: type[PublishError] = PublishError
    ) -> Any:
        raise error(f"{what}: подменённый разбор JSON")

    apply_symmetric(monkeypatch, "capture-json-body", publisher_module._json_body, broken)

    with _publisher_with(_ok_handler) as publisher:
        with pytest.raises(PublishError, match="подменённый разбор JSON"):
            if handler_text == "login":
                publisher.publish(meta_for("summary"), [summary_row()])
            else:
                publisher._token = "t"  # вход уже выполнен: предмет проверки — путь чтения
                publisher.read_rows(42)


def test_the_unknown_outcome_survives_the_deduplication() -> None:
    """Различие «отказ» и «исход неизвестен» сохранено: сведение копий его не съело.

    Слить исходы было бы дефектом громче дублирования: повтор публикации при неизвестном исходе
    создаёт вторую версию, а серверная идемпотентность спасает только при известном ключе.
    """
    from tests.contract.test_publish_payload import meta_for, summary_row

    settings = PublisherSettings(
        base_url="https://service.invalid", user="кто-то", password="y" * 8, backoff_seconds=0.0
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"access_token": "t"})
        return httpx.Response(201, text="<html>прокси проглотил ответ</html>")

    client = httpx.Client(
        base_url=settings.base_url, transport=httpx.MockTransport(handler), timeout=5.0
    )
    with CapturePublisher(settings, client=client) as publisher:
        with pytest.raises(PublishUnknownOutcomeError, match="не разбирается как JSON"):
            publisher.publish(meta_for("summary"), [summary_row()])


def test_the_diagnostics_path_deliberately_keeps_its_own_parse() -> None:
    """`_diagnostics` не использует общую копию — и это не забытая четвёртая копия.

    Контракт другой: диагностика отказа вызывается уже внутри обработки ошибки и падать сама не
    вправе — исключение отсюда затёрло бы исходную причину своим стеком. Поэтому неразбираемое тело
    здесь не ошибка, а ответ `("unparseable", …)`. Утверждение записано тестом, чтобы «почему
    иначе» не приходилось выяснять на ревью заново.
    """
    code, message, body = publisher_module._diagnostics(
        httpx.Response(422, text="<html>не json</html>")
    )
    assert (code, body) == ("unparseable", {})
    assert "не json" in message
