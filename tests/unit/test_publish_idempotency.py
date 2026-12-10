"""Идемпотентность публикации и разбор ответов сервиса — T046, T043, FR-024.

Сервис — на стороне сети, поэтому проверяется через подставной транспорт `httpx.MockTransport`: он
исполняет **настоящий** клиент (сборка `multipart`, ретраи, разбор ответа), подменяя только сеть. Это
принципиально отличается от подмены самого метода `publish`: подменив его, мы проверяли бы тест, а не
код (конституция, принцип X — проверка обязана уметь падать).

Реализованное поведение сервиса, которое здесь и закрепляется:

* уникальность стоит на (`as_of`, `grain`) — **без** отпечатка (замер по индексу
  `uq_capture_batch_as_of_grain`), поэтому повтор разрешается до разбора тела;
* `200` — идемпотентный повтор, тот же `capture_id`, второй версии нет: это **успех**;
* `409` — тот же момент, другое содержимое: отказ, и в диагностике обязаны быть **оба** отпечатка;
* `422` — дефект содержимого;
* незнакомые коды групп сервис **принимает** и возвращает списком — задание их логирует, а не падает.

Подставные учётные данные собираются выражением, а не строковым литералом: литерал вида `password=…`
останавливает хук `secret-scan`, и обходить его в тестах ради удобства — плохой размен.
"""

from __future__ import annotations

import gzip
import json
from typing import Any

import httpx
import pytest

from src.capture.publisher import (
    CapturePublisher,
    PublishConflictError,
    PublishError,
    PublishRejectedError,
    PublishUnknownOutcomeError,
)
from src.config.settings import PublisherSettings
from src.models.errors import FinplanRunError
from tests.contract.test_publish_payload import meta_for, summary_row

_STUB_CREDENTIAL = "x" * 8
#: Только ASCII: значение уезжает в заголовок `Authorization`, а он по HTTP не бывает юникодным.
_STUB_JWT = "stub.jwt.from-mock-transport"

SETTINGS = PublisherSettings(
    base_url="https://service.invalid",
    user="кто-то",
    password=_STUB_CREDENTIAL,
    attempts=3,
    backoff_seconds=0.0,  # тест не должен ждать настоящий backoff
    poll_budget_seconds=0.0,  # опрос регистра выключен: эти тесты — про HTTP-семантику повторов;
    # опрос подтверждения (фича 010) проверяется своим файлом test_publish_register_poll.py
)

LOAD = "/api/v1/fin-plan/capture/load"
LOGIN = "/api/v1/fin-plan/auth/login"


def logged_in() -> httpx.Response:
    return httpx.Response(200, json={"access_token": _STUB_JWT, "expires_in": 3600})


class FakeRegister:
    """Реестр версий с уникальностью по (`as_of`, `grain`) — как индекс в `app_fin_plan_db`.

    Ключ намеренно НЕ включает отпечаток: именно так устроен сервис, и тест, повторяющий наше прежнее
    ТЗ (тройка с отпечатком), проходил бы там, где сервис отвечает `409`.
    """

    def __init__(self) -> None:
        self.versions: dict[tuple[str, str], dict[str, Any]] = {}
        self.next_id = 100
        self.load_calls = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        assert request.url.path == LOAD
        self.load_calls += 1
        meta = self._meta_of(request)
        key = (str(meta["as_of"]), str(meta["grain"]))
        existing = self.versions.get(key)
        if existing is None:
            self.next_id += 1
            self.versions[key] = {"capture_id": self.next_id, "fingerprint": meta["fingerprint"]}
            return httpx.Response(201, json={"capture_id": self.next_id, "unknown_group_codes": []})
        if existing["fingerprint"] != meta["fingerprint"]:
            return httpx.Response(
                409,
                json={
                    "detail": {
                        "error": "fingerprint_conflict",
                        "message": "момент занят версией с другим содержимым",
                        "stored_fingerprint": existing["fingerprint"],
                        "incoming_fingerprint": meta["fingerprint"],
                    }
                },
            )
        return httpx.Response(
            200, json={"capture_id": existing["capture_id"], "unknown_group_codes": []}
        )

    @staticmethod
    def _meta_of(request: httpx.Request) -> dict[str, Any]:
        """Достать часть `meta` из собранного клиентом multipart-тела."""
        body = request.content.decode("utf-8", errors="replace")
        chunk = body[body.index('name="meta"') :].split("\r\n\r\n", 1)[1]
        payload: dict[str, Any] = json.loads(chunk.split("\r\n--")[0])
        return payload


def rows_part_of(request: httpx.Request) -> bytes:
    """Распакованное содержимое части `rows` из multipart-тела."""
    body = request.content
    tail = body[body.index(b'name="rows"') :].split(b"\r\n\r\n", 1)[1]
    return gzip.decompress(tail.rsplit(b"\r\n--", 1)[0])


def publisher_over(handler: Any) -> CapturePublisher:
    client = httpx.Client(
        base_url=SETTINGS.base_url, transport=httpx.MockTransport(handler), timeout=5.0
    )
    return CapturePublisher(SETTINGS, client=client)


def with_fingerprint(meta: Any, value: str) -> Any:
    return type(meta)(**{**meta.__dict__, "fingerprint": value})


# --- идемпотентность ---------------------------------------------------------------------------


def test_repeat_with_the_same_key_returns_the_same_capture_id() -> None:
    register = FakeRegister()
    meta, rows = meta_for("summary"), [summary_row()]
    with publisher_over(register.handle) as publisher:
        first = publisher.publish(meta, rows)
        second = publisher.publish(meta, rows)
    assert first.capture_id == second.capture_id
    assert (first.created, second.created) == (True, False)


def test_repeat_does_not_create_a_second_version() -> None:
    register = FakeRegister()
    meta, rows = meta_for("summary"), [summary_row()]
    with publisher_over(register.handle) as publisher:
        publisher.publish(meta, rows)
        publisher.publish(meta, rows)
        publisher.publish(meta, rows)
    assert len(register.versions) == 1
    assert register.load_calls == 3  # запросы дошли, версия одна — это серверная идемпотентность


def test_idempotent_repeat_is_success_not_an_error() -> None:
    """`200` — успех: повтор после таймаута обязан завершаться нулевым кодом, а не тревогой."""
    register = FakeRegister()
    meta, rows = meta_for("summary"), [summary_row()]
    with publisher_over(register.handle) as publisher:
        publisher.publish(meta, rows)
        result = publisher.publish(meta, rows)
    assert result.created is False
    assert "уже существовала" in result.status_word


def test_the_same_moment_at_another_grain_is_a_different_version() -> None:
    """Гранулярность входит в ключ: `summary` и `detail` одного момента — две версии, не повтор."""
    register = FakeRegister()
    with publisher_over(register.handle) as publisher:
        summary = publisher.publish(meta_for("summary"), [summary_row()])
        detail = publisher.publish(meta_for("detail"), [summary_row()])
    assert summary.capture_id != detail.capture_id
    assert len(register.versions) == 2


def test_body_is_byte_identical_across_the_repeat() -> None:
    """Повтор отправляет ровно те же строки: иначе он публиковал бы другие данные под тем же ключом."""
    bodies: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        bodies.append(rows_part_of(request))
        return httpx.Response(201, json={"capture_id": 7})

    meta, rows = meta_for("summary"), [summary_row()]
    with publisher_over(handler) as publisher:
        publisher.publish(meta, rows)
        publisher.publish(meta, rows)
    assert bodies[0] == bodies[1]


# --- 409: тот же момент, другое содержимое ------------------------------------------------------


def test_diverged_content_at_the_same_moment_is_refused_with_both_fingerprints() -> None:
    register = FakeRegister()
    rows = [summary_row()]
    stored = meta_for("summary")
    with publisher_over(register.handle) as publisher:
        publisher.publish(stored, rows)
        with pytest.raises(PublishConflictError) as raised:
            publisher.publish(with_fingerprint(stored, "b" * 64), rows)
    message = str(raised.value)
    assert "a" * 64 in message, "в диагностике нет сохранённого отпечатка"
    assert "b" * 64 in message, "в диагностике нет отправленного отпечатка"


def test_conflict_names_the_sent_fingerprint_even_when_the_service_does_not_echo_it() -> None:
    """Отправленный отпечаток в диагностику подставляем МЫ, а не пересказываем ответ сервиса.

    Сервис вправе сообщить только сохранённый отпечаток — он и так знает, что получил. Если бы наше
    сообщение состояло из одного пересказа ответа, разбирающий конфликт человек не увидел бы, с чем
    именно разошлась версия, и предыдущая проверка этого не поймала бы: там сервис эхом возвращает
    оба отпечатка.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        return httpx.Response(
            409,
            json={
                "detail": {
                    "error": "capture_exists",
                    "message": "версия на этот момент уже есть",
                    "stored_fingerprint": "d" * 64,
                }
            },
        )

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishConflictError) as raised:
            publisher.publish(with_fingerprint(meta_for("summary"), "e" * 64), [summary_row()])
    message = str(raised.value)
    assert "d" * 64 in message, "в диагностике нет сохранённого отпечатка"
    assert "e" * 64 in message, "в диагностике нет отправленного отпечатка"


def test_conflict_does_not_overwrite_the_stored_version() -> None:
    register = FakeRegister()
    rows = [summary_row()]
    stored = meta_for("summary")
    with publisher_over(register.handle) as publisher:
        first = publisher.publish(stored, rows)
        with pytest.raises(PublishConflictError):
            publisher.publish(with_fingerprint(stored, "c" * 64), rows)
    assert len(register.versions) == 1
    kept = register.versions[next(iter(register.versions))]
    assert kept["capture_id"] == first.capture_id
    assert kept["fingerprint"] == "a" * 64


# --- 422 и незнакомые коды групп ----------------------------------------------------------------


def test_content_defect_is_reported_with_the_service_diagnostics() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        return httpx.Response(
            422,
            json={
                "detail": {"error": "row_count_mismatch", "message": "Объявлено 898, принято 897"}
            },
        )

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishRejectedError) as raised:
            publisher.publish(meta_for("summary"), [summary_row()])
    assert "row_count_mismatch" in str(raised.value)
    assert "897" in str(raised.value)


def test_unknown_group_codes_are_logged_and_do_not_fail_the_run(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Наш справочник — зеркало; его несвежесть не делает данные BI неверными (решение сервиса).

    Поле называется `unknown_analytic_group_codes` — так его отдаёт сервис (замер по реальному ответу
    2026-08-19). Прежний тест использовал имя колонки таблицы (`unknown_group_codes`) и потому проходил
    зелёным при клиенте, который список молча терял.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        return httpx.Response(
            201, json={"capture_id": 42, "unknown_analytic_group_codes": ["00099", "00100"]}
        )

    with caplog.at_level("WARNING", logger="finplan"):
        with publisher_over(handler) as publisher:
            result = publisher.publish(meta_for("summary"), [summary_row()])
    assert result.capture_id == 42
    assert result.unknown_group_codes == ("00099", "00100")
    assert "00099" in caplog.text and "00100" in caplog.text


# --- что реально уходит в запрос (находки гейта `verifier`) -------------------------------------


def captured_request(meta: Any = None) -> httpx.Request:
    """Выполнить публикацию на подставном транспорте и вернуть сам запрос `load`."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        seen.append(request)
        return httpx.Response(201, json={"capture_id": 1})

    with publisher_over(handler) as publisher:
        publisher.publish(meta or meta_for("summary"), [summary_row()])
    return seen[0]


def test_request_carries_the_bearer_token() -> None:
    """FR-025: токен обязан реально уходить в запрос.

    Без этой проверки мутация «не передавать `Authorization`» проходила зелёной: подставной транспорт
    отвечает `201` независимо от заголовков, поэтому «авторизация работает» держалось ни на чём.
    """
    request = captured_request()
    assert request.headers.get("Authorization") == f"Bearer {_STUB_JWT}"


def test_declared_row_count_matches_the_rows_actually_sent() -> None:
    """Сервис сверяет `row_count` с принятым и отвечает `row_count_mismatch` — расхождение фатально."""
    rows = [summary_row(analytic_group_code=f"0000{i}") for i in range(1, 4)]
    meta = with_fingerprint(meta_for("summary", rows=len(rows)), "a" * 64)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        seen.append(request)
        return httpx.Response(201, json={"capture_id": 1})

    with publisher_over(handler) as publisher:
        publisher.publish(meta, rows)

    payload = FakeRegister._meta_of(seen[0])
    body = rows_part_of(seen[0]).decode("utf-8").splitlines()
    assert payload["row_count"] == len(rows)
    assert len(body) - 1 == payload["row_count"], "объявлено не то число строк, что уехало в теле"


def test_as_of_travels_with_microsecond_precision() -> None:
    """`as_of` — половина серверного ключа версии, и обрезка точности склеила бы разные моменты."""
    payload = FakeRegister._meta_of(captured_request())
    as_of = str(payload["as_of"])
    assert as_of.count(":") == 2 and "." in as_of, f"момент уехал без дробной части: {as_of}"
    assert len(as_of.split(".")[1]) == 6, f"микросекунды обрезаны: {as_of}"


def test_grain_and_fingerprint_travel_unchanged() -> None:
    payload = FakeRegister._meta_of(captured_request(with_fingerprint(meta_for("detail"), "f" * 64)))
    assert payload["grain"] == "detail"
    assert payload["fingerprint"] == "f" * 64


# --- ретраи ------------------------------------------------------------------------------------


def test_the_sentinel_is_subtracted_from_the_service_list() -> None:
    """Сервис возвращает наш сентинел как незнакомый — он и не обязан его знать.

    Замер реального ответа: `"unknown_analytic_group_codes": ["00000"]`. Оставить его в списке — значит
    получать предупреждение в КАЖДОМ захвате и утопить сигнал «в BI появилась новая группа» (§4.4).
    """
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        return httpx.Response(
            201, json={"capture_id": 7, "unknown_analytic_group_codes": ["00000"]}
        )

    with publisher_over(handler) as publisher:
        result = publisher.publish(meta_for("summary"), [summary_row()])
    assert result.unknown_group_codes == (), "сентинел не вычтен из списка сервиса"


def test_a_real_new_group_survives_the_sentinel_subtraction() -> None:
    """Вычитание сентинела не должно глушить настоящий сигнал."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        return httpx.Response(
            201, json={"capture_id": 7, "unknown_analytic_group_codes": ["00000", "00099"]}
        )

    with publisher_over(handler) as publisher:
        result = publisher.publish(meta_for("summary"), [summary_row()])
    assert result.unknown_group_codes == ("00099",)


def test_server_error_is_retried_and_then_succeeds() -> None:
    """`5xx` — исход неизвестен; повтор безопасен именно из-за серверной идемпотентности."""
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        attempts.append(1)
        if len(attempts) < 3:
            return httpx.Response(503, json={"detail": "сервис недоступен"})
        return httpx.Response(201, json={"capture_id": 55})

    with publisher_over(handler) as publisher:
        result = publisher.publish(meta_for("summary"), [summary_row()])
    assert result.capture_id == 55
    assert len(attempts) == 3


def test_content_defect_is_not_retried() -> None:
    """Повтор `422` бессмысленен: содержимое от него не изменится."""
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        attempts.append(1)
        return httpx.Response(
            422, json={"detail": {"error": "meta_invalid", "message": "нет grain"}}
        )

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishRejectedError):
            publisher.publish(meta_for("summary"), [summary_row()])
    assert len(attempts) == 1


def test_exhausted_retries_raise_a_run_error_not_a_raw_httpx_error() -> None:
    """Сетевой сбой обязан выйти наружу ошибкой прогона с кодом возврата, а не трейсбеком `httpx`.

    Планировщик иначе не отличит «сервис недоступен» от «опечатка в аргументе»: обе дали бы код 1
    (`src/cli.py` ловит только `FinplanRunError`). Найдено на code-review.
    """
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        raise httpx.ConnectError("сеть недоступна")

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishUnknownOutcomeError) as raised:
            publisher.publish(meta_for("summary"), [summary_row()])
    assert isinstance(raised.value, FinplanRunError)
    assert raised.value.exit_code == 19
    assert "ConnectError" in str(raised.value)


def test_network_failure_does_not_claim_the_register_is_unchanged() -> None:
    """При обрыве исход НЕИЗВЕСТЕН: запрос мог дойти, и утверждать обратное — сообщать непроверенное.

    Это отличает сетевой сбой от `409`/`422`, где сервис успел ответить и потому точно ничего не
    записал (принцип I).
    """
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        raise httpx.ReadTimeout("таймаут чтения")

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishUnknownOutcomeError) as raised:
            publisher.publish(meta_for("summary"), [summary_row()])
    message = str(raised.value)
    assert "НЕИЗВЕСТЕН" in message
    assert "регистр не изменён" not in message


def test_success_code_with_unparseable_body_is_an_unknown_outcome() -> None:
    """`201` от промежуточного прокси с не-JSON телом: версия могла быть создана."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        return httpx.Response(201, text="<html>502 от прокси</html>")

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishUnknownOutcomeError, match="не разбирается как JSON"):
            publisher.publish(meta_for("summary"), [summary_row()])


def test_rejection_diagnostics_carry_the_row_and_column() -> None:
    """Координаты дефекта — самое действенное поле на 143 977 строках, терять их нельзя."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        return httpx.Response(
            422,
            json={
                "detail": {
                    "error": "row_invalid",
                    "message": "Строка 49, поле «analytic_group_code»: значение обязательно",
                    "row": 49,
                    "column": "analytic_group_code",
                }
            },
        )

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishRejectedError) as raised:
            publisher.publish(meta_for("summary"), [summary_row()])
    message = str(raised.value)
    assert "49" in message and "analytic_group_code" in message


def test_success_without_capture_id_is_an_error() -> None:
    """`capture_id` — то, на что сошлётся записанный план: без него «успех» бесполезен (FR-026)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == LOGIN:
            return logged_in()
        return httpx.Response(201, json={"ok": True})

    with publisher_over(handler) as publisher:
        with pytest.raises(PublishError, match="без capture_id"):
            publisher.publish(meta_for("summary"), [summary_row()])
