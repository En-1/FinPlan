"""Подтверждение публикации по регистру — фича 010, US1–US3 (T006–T008).

Сеть подменяется `httpx.MockTransport` (тот же принцип, что `test_publish_idempotency.py`):
исполняется настоящий клиент — сборка `multipart`, короткий read-timeout попытки №0, опрос
`GET /batches`, страховочные повторы, — подменяется только провод.

Закрепляемое поведение (контракт `specs/010-*/contracts/publish-confirmation.md`):

* транспортный сбой POST **после доставки** → опрос регистра: версия с тем же `as_of`+`grain`,
  `status='accepted'` и нашим отпечатком — успех **без повторного POST**;
* чужой отпечаток того же момента — конфликт с обоими отпечатками в диагностике;
* версии нет за бюджет опроса — страховочный повтор POST (200/409) по прежним правилам tenacity;
* все попытки упали — `PublishUnknownOutcomeError`, код возврата 19 (как прежде);
* живой ответ раньше короткого таймаута — прежний путь: ни одного `GET /batches` (US2);
* данные подтверждения по регистру — те же поля, что из ответа (US3), сентинел вычитается
  симметрично HTTP-пути.

Скорость прогонов — малые бюджеты (research D12): `poll_interval=0.01`, `poll_budget=0.05`,
поезд 9.12 (660.9 с ответа POST) здесь в миниатюре. Счётчик запросов в фикстуре роняет тест
при бесконечном опросе — страховка от зависшего прогона.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from typing import Any, get_args, get_type_hints

import httpx
import pytest

from src.capture.publisher import (
    CapturePublisher,
    PublishConflictError,
    PublishRejectedError,
    PublishResult,
    PublishUnknownOutcomeError,
)
from src.config.settings import PublisherSettings
from src.models.errors import FinplanRunError
from tests.contract.test_publish_payload import meta_for, summary_row

_STUB_CREDENTIAL = "x" * 8
#: Только ASCII: значение уезжает в заголовок `Authorization`, а он по HTTP не бывает юникодным.
_STUB_JWT = "stub.jwt.from-mock-transport"

LOAD = "/api/v1/fin-plan/capture/load"
LOGIN = "/api/v1/fin-plan/auth/login"
BATCHES = "/api/v1/fin-plan/capture/batches"
HEALTHZ = "/healthz"

#: Малые бюджеты (research D12): прогоны секундные; реальные 90/5/600 покрыты конвертом
#: из contracts/publish-confirmation.md §2, а не ожиданием здесь.
SETTINGS = PublisherSettings(
    base_url="https://service.invalid",
    user="кто-то",
    password=_STUB_CREDENTIAL,
    attempts=3,
    backoff_seconds=0.0,  # тест не должен ждать настоящий backoff
    timeout_seconds=600.0,
    post_timeout_seconds=13.5,
    poll_interval_seconds=0.01,
    poll_budget_seconds=0.05,
)

AS_OF_WIRE = "2026-08-14T09:00:42.000000"


def our_version(**overrides: Any) -> dict[str, Any]:
    """Элемент регистра — наша версия (момент/зерно/отпечаток фикстуры `meta_for`)."""
    base: dict[str, Any] = {
        "capture_id": 101,
        "as_of": AS_OF_WIRE,
        "grain": "summary",
        "fingerprint": "a" * 64,
        "status": "accepted",
    }
    base.update(overrides)
    return base


class DelayedService:
    """Сервис «поезда 9.12 в миниатюре»: POST пишет версию, но ответ приходит позже read-timeout.

    Первые `slow_loads` POST роняются на чтении ответа (`httpx.ReadTimeout` — сбой фазы чтения,
    «запрос мог дойти»); страховочные POST отвечают `load_status`/`load_body`. Регистр
    (`GET /batches`) отдаётся списком `batches` с пагинацией до 50 — как настоящий эндпоинт.
    Числа запросов считаются по видам: страховка теста от бесконечного цикла опроса.
    """

    def __init__(self, batches: list[dict[str, Any]] | None = None) -> None:
        self.batches = list(batches or [])
        #: Какие по счёту POST публикации роняются на чтении ответа.
        self.slow_loads: set[int] = {1}
        #: Ответ страховочного POST (успех по умолчанию — идемпотентный `200`).
        self.load_status: int = 200
        self.load_body: dict[str, Any] | None = None
        #: HTTP-коды первых GET /batches по счёту (для сценария 401-истёкшего токена).
        self.batches_status: list[int] = []
        #: Какие по счёту GET /batches роняются транспортом (сбой одиночного цикла).
        self.failing_gets: set[int] = set()
        #: Не-None → GET /batches отдаёт это тело вместо списка (сломанная форма ответа).
        self.broken_batches_body: Any = None
        self.load_calls = 0
        self.get_calls = 0
        self.login_calls = 0
        self.served_offsets: list[int] = []
        #: Проба healthz (окно 162): счётчик, ответ (status) либо транспортный сбой (`error`).
        self.healthz_calls = 0
        self.healthz_status: int = 200
        self.healthz_error: Exception | None = None
        #: Какие по счёту POST публикации не доставлены (`ConnectError` — сбой ДО доставки).
        self.undelivered_loads: set[int] = set()

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == LOGIN:
            self.login_calls += 1
            return httpx.Response(200, json={"access_token": _STUB_JWT, "expires_in": 3600})
        if path == BATCHES:
            return self._batches(request)
        if path == HEALTHZ:
            self.healthz_calls += 1
            if self.healthz_error is not None:
                raise self.healthz_error
            return httpx.Response(self.healthz_status, json={"status": "ok"})
        assert path == LOAD, f"неожидаемый путь запроса: {path}"
        self.load_calls += 1
        if self.load_calls in self.undelivered_loads:
            raise httpx.ConnectError("соединение не установлено")
        if self.load_calls in self.slow_loads:
            raise httpx.ReadTimeout("ответ публикации не пришёл за read-timeout")
        body = self.load_body or {"capture_id": 101}
        return httpx.Response(self.load_status, json=body)

    def _batches(self, request: httpx.Request) -> httpx.Response:
        self.get_calls += 1
        # Страховка от бесконечного опроса (research D12/M4): бюджет обязан остановить цикл
        # за единицы циклов; тысяча GET — это зависший прогон, а не медленный тест.
        assert self.get_calls < 1000, "опрос регистра не остановился — бесконечный цикл"
        if self.get_calls in self.failing_gets:
            raise httpx.ReadError("сеть дрогнула на чтении регистра")
        if self.get_calls <= len(self.batches_status):
            return httpx.Response(self.batches_status[self.get_calls - 1], json={})
        if self.broken_batches_body is not None:
            return httpx.Response(200, json=self.broken_batches_body)
        offset = int(request.url.params["offset"])
        self.served_offsets.append(offset)
        page = self.batches[offset : offset + 50]
        return httpx.Response(200, json=page)


def publisher_over(handler: Any) -> CapturePublisher:
    client = httpx.Client(
        base_url=SETTINGS.base_url, transport=httpx.MockTransport(handler), timeout=5.0
    )
    return CapturePublisher(SETTINGS, client=client)


def publish_over(service: DelayedService) -> Any:
    with publisher_over(service.handle) as publisher:
        return publisher.publish(meta_for("summary"), [summary_row()])


# ── US1: транспортный сбой POST → подтверждение по регистру ──────────────────────────────────


def test_read_timeout_is_confirmed_by_the_register_without_a_repeat_post() -> None:
    """Сбой чтения ответа + версия в регистре → успех из регистра, повтор POST не отправлялся.

    Модель поезда 9.12: запись стоит в регистре, ответ не пришёл. Успех обязан определяться
    фактом записи (контракт §1), а не тратой страховки на повтор уже доведённого POST.
    """
    service = DelayedService(batches=[our_version()])
    result = publish_over(service)
    assert result.confirmed_via == "register"
    assert result.capture_id == 101
    assert result.created is True
    assert "подтверждено регистром" in result.status_word
    assert service.load_calls == 1, "после подтверждения регистром повтор POST не нужен"
    assert service.healthz_calls == 0, "живой опрос регистра healthz не дёргает"


def test_foreign_fingerprint_in_the_register_is_a_conflict_with_both_prints() -> None:
    """Чужой отпечаток того же момента — конфликт: в диагностике ОБА отпечатка, регистр не тронут.

    Семантика HTTP 409, найденная опросом (контракт §1): решать, что из двух версий верно,
    обязан человек, и без отправленного отпечатка он этого не сделает.
    """
    service = DelayedService(batches=[our_version(fingerprint="b" * 64, capture_id=555)])
    with pytest.raises(PublishConflictError) as raised:
        publish_over(service)
    message = str(raised.value)
    assert "a" * 64 in message, "в диагностике нет отправленного отпечатка"
    assert "b" * 64 in message, "в диагностике нет отпечатка из регистра"
    assert service.load_calls == 1, "конфликт решён регистром — повтор POST не отправлялся"


def test_budget_miss_falls_back_to_the_insurance_post_200(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Версии нет за бюджет опроса — страховочный POST: идемпотентный `200` — прежний успех.

    Промах бюджета обязан быть виден в журнале предупреждением («за бюджет опроса»), а не
    превратиться в аварийный ERROR: иначе сломанная стена бюджета маскировалась бы под
    «нечитаемый регистр» с тем же исходом — страховкой.
    """
    service = DelayedService()  # регистр пуст: мир «коммит в конце», строка ещё невидима
    with caplog.at_level("INFO", logger="finplan"):
        result = publish_over(service)
    assert result.confirmed_via == "response"
    assert result.created is False
    assert "уже существовала" in result.status_word
    assert service.load_calls == 2, "попытка №0 + один страховочный POST"
    assert service.get_calls < 100, "бюджет опроса обязан остановить цикл за единицы циклов"
    assert "за бюджет опроса" in caplog.text, "промах бюджета не виден в журнале"


def test_budget_miss_falls_back_to_the_insurance_post_409() -> None:
    """Страховка может получить и `409`: класс ошибки прежний, опрос уже закончился."""
    service = DelayedService()
    service.load_status = 409
    service.load_body = {
        "detail": {
            "error": "capture_exists",
            "message": "момент занят версией с другим содержимым",
            "stored_fingerprint": "c" * 64,
        }
    }
    with pytest.raises(PublishConflictError) as raised:
        publish_over(service)
    assert "c" * 64 in str(raised.value)
    assert service.load_calls == 2


def test_all_attempts_exhausted_raise_code_19() -> None:
    """Все попытки упали (транспортный сбой и до, и после опроса) — код возврата 19, как прежде.

    Суммарное число POST равно `attempts` (инвариант страховки): попытка №0 + оставшиеся.
    """
    service = DelayedService()
    service.slow_loads = {1, 2, 3}  # и страховка не отвечает
    with pytest.raises(PublishUnknownOutcomeError) as raised:
        publish_over(service)
    assert isinstance(raised.value, FinplanRunError)
    assert raised.value.exit_code == 19
    assert "НЕИЗВЕСТЕН" in str(raised.value)
    assert service.load_calls == SETTINGS.attempts


def test_pagination_walks_to_the_found_version() -> None:
    """Наша версия не обязана лежать на первой странице: скан доходит до конца списка.

    Наполнители — тот же отпечаток и зерно, другой момент: матчит только `as_of`
    (исследовательский критерий D4), иначе опрос «находил» бы чужой момент.
    """
    fillers = [
        our_version(
            capture_id=500 + i,
            as_of=f"2026-08-1{3 if i < 5 else 1}T08:00:{i:02d}.000000",
        )
        for i in range(50)
    ]
    service = DelayedService(batches=fillers + [our_version()])
    result = publish_over(service)
    assert result.confirmed_via == "register"
    assert result.capture_id == 101
    assert service.served_offsets == [0, 50]


def test_not_accepted_status_is_not_a_success() -> None:
    """Наш момент и отпечаток, но статус не `accepted` — успехом НЕ считать: страховка решит.

    В мире «коммит в конце» строка вставляется раньше статуса; финальную истину даёт ответ
    страховки, а опрос просто продолжает ждать (research D4).
    """
    service = DelayedService(batches=[our_version(status="rejected", capture_id=555)])
    result = publish_over(service)
    assert result.confirmed_via == "response", "не-accepted подтверждён регистром как успех"
    assert service.load_calls == 2, "истраченный бюджет обязан привести к страховочному POST"


def test_single_get_failure_does_not_abort_the_poll() -> None:
    """Одиночный транспортный сбой цикла опроса — не провал опроса: исход решает бюджет."""
    service = DelayedService(batches=[our_version()])
    service.failing_gets = {1}
    result = publish_over(service)
    assert result.confirmed_via == "register"
    assert service.get_calls >= 2, "первый упавший GET обязан привести к новому циклу"
    assert service.load_calls == 1


def test_poll_401_relogins_and_confirms() -> None:
    """Токен истёк за длинный бюджет опроса: 401 → сброс токена → повторный вход → находка.

    (окно 163, review 162 nit) Проба healthz не зовётся на HTTP-статус `/batches`: 401 — ответ
    регистра, а не сбой транспорта, класс сбоя по пробе здесь не нужен. Мутация «проба зовётся и на
    статус» обязана краснеть."""
    service = DelayedService(batches=[our_version()])
    service.batches_status = [401]
    result = publish_over(service)
    assert result.confirmed_via == "register"
    assert service.login_calls == 2, "после 401 опроса обязан быть повторный вход по логину"
    assert service.healthz_calls == 0, "проба healthz не зовётся на HTTP-статус /batches"


def test_broken_register_shape_falls_back_to_the_insurance(caplog: pytest.LogCaptureFixture) -> None:
    """Нечитаемый регистр — не тихое «не найдено»: ERROR в журнал и страховочный POST.

    Параметры — классы поломок формы: чужая обёртка, элемент без `as_of`, без отпечатка,
    без `capture_id` (последний ломается уже на этапе сборки результата).

    (окно 163, review 162 nit) Сломанная форма — HTTP 200 с непонятным телом, транспорта это не
    касается: проба healthz не зовётся. Мутация «проба зовётся и на сбой разбора» краснеет.
    """
    broken_bodies = [
        {"result": "ok"},  # незнакомая обёртка без items/batches
        [{"grain": "summary", "fingerprint": "a" * 64, "status": "accepted"}],  # без as_of
        [{"as_of": AS_OF_WIRE, "grain": "summary", "status": "accepted"}],  # без отпечатка
        [
            {
                "as_of": AS_OF_WIRE,
                "grain": "summary",
                "fingerprint": "a" * 64,
                "status": "accepted",
            }
        ],  # без capture_id
    ]
    for body in broken_bodies:
        service = DelayedService()
        service.broken_batches_body = body
        with caplog.at_level("ERROR", logger="finplan"):
            result = publish_over(service)
        assert result.confirmed_via == "response", f"сломанная форма {body} не ушла в страховку"
        assert service.load_calls == 2
        assert service.healthz_calls == 0, f"проба healthz не зовётся на сломанную форму {body}"
    assert "Опрос регистра не состоялся" in caplog.text


def test_zero_budget_disables_the_poll_entirely() -> None:
    """`poll_budget=0` — опрос выключен: откат к поведению до фичи, ни одного GET."""
    service = DelayedService(batches=[our_version()])
    settings = replace(SETTINGS, poll_budget_seconds=0.0)
    client = httpx.Client(
        base_url=settings.base_url, transport=httpx.MockTransport(service.handle), timeout=5.0
    )
    with CapturePublisher(settings, client=client) as publisher:
        result = publisher.publish(meta_for("summary"), [summary_row()])
    assert result.confirmed_via == "response"
    assert service.get_calls == 0
    assert service.load_calls == 2


def test_attempt_zero_post_timeout_is_the_short_one() -> None:
    """Попытка №0 уходит с коротким `post_timeout_seconds`, страховка — с полным таймаутом.

    Шпион-клиент фиксирует kwarg `timeout` каждого POST (research D12/M8): умолчание клиента
    (5.0) не должно просочиться ни в одну попытку.
    """

    class PostTimeoutSpy(httpx.Client):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.post_timeouts: list[Any] = []

        def post(self, *args: Any, **kwargs: Any) -> httpx.Response:
            self.post_timeouts.append(kwargs.get("timeout"))
            return super().post(*args, **kwargs)

    service = DelayedService()  # бюджет промахивается, страховка отвечает
    settings = replace(SETTINGS, token=_STUB_JWT)  # без логина: список таймаутов — только POST
    client = PostTimeoutSpy(
        base_url=settings.base_url, transport=httpx.MockTransport(service.handle), timeout=5.0
    )
    with CapturePublisher(settings, client=client) as publisher:
        publisher.publish(meta_for("summary"), [summary_row()])
    assert client.post_timeouts == [SETTINGS.post_timeout_seconds, SETTINGS.timeout_seconds]


def test_version_of_another_moment_with_our_fingerprint_is_not_a_find() -> None:
    """Критерий находки — тройка (`as_of`, `grain`, отпечаток): чужой момент не подтверждает нас."""
    service = DelayedService(
        batches=[our_version(as_of="2026-08-13T09:00:42.000000", capture_id=555)]
    )
    result = publish_over(service)
    assert result.confirmed_via == "response", "версия другого момента принята за нашу"
    assert result.capture_id == 101


def test_register_as_of_with_seven_fractional_digits_matches() -> None:
    """`datetime2` хранит до 7 знаков: сравнение по усечению к микросекундам (research D8)."""
    meta = meta_for("summary")
    shifted = replace(meta, as_of=datetime(2026, 8, 14, 9, 0, 42, 123456))
    service = DelayedService(batches=[our_version(as_of="2026-08-14T09:00:42.1234567")])
    with publisher_over(service.handle) as publisher:
        result = publisher.publish(shifted, [summary_row()])
    assert result.confirmed_via == "register"


# ── US2: живой ответ — путь без изменений ─────────────────────────────────────────────────────


def test_live_201_response_goes_without_any_register_poll() -> None:
    """Живой ответ раньше короткого таймаута — прежний путь: ни одного `GET /batches`."""
    service = DelayedService(batches=[our_version()])
    service.slow_loads = set()
    service.load_status = 201
    result = publish_over(service)
    assert result.confirmed_via == "response"
    assert result.created is True
    assert result.status_word == "создана"
    assert service.get_calls == 0, "быстрый ответ не должен включать опрос регистра"


def test_live_409_before_timeout_is_the_former_conflict() -> None:
    """`409`, полученный вовремя, — прежний класс ошибки, опрос не включается."""
    service = DelayedService()
    service.slow_loads = set()
    service.load_status = 409
    service.load_body = {
        "detail": {"error": "capture_exists", "message": "момент занят другой версией"}
    }
    with pytest.raises(PublishConflictError):
        publish_over(service)
    assert service.get_calls == 0


def test_live_422_before_timeout_is_the_former_rejection() -> None:
    """`422` — прежний отказ содержимого, без опроса и без повторов."""
    service = DelayedService()
    service.slow_loads = set()
    service.load_status = 422
    service.load_body = {
        "detail": {"error": "meta_invalid", "message": "нет grain"}
    }
    with pytest.raises(PublishRejectedError):
        publish_over(service)
    assert service.get_calls == 0


# ── US3: данные подтверждения идентичны обоим каналам ────────────────────────────────────────


def cli_report_of(result: Any) -> dict[str, Any]:
    """Ровно тот словарь, который CLI кладёт в отчёт прогона (src/cli.py, publish-блоки).

    Форма отчёта обязана не зависеть от канала подтверждения (контракт §3): «паспорт версии и
    stdout-отчёт CLI — форма прежняя».
    """
    return {
        "capture_id": result.capture_id,
        "created": result.created,
        "unknown_group_codes": list(result.unknown_group_codes),
    }


def test_register_path_carries_the_same_report_as_the_http_path() -> None:
    """Одна и та же версия двумя каналами: числа и коды в отчёте CLI совпадают бит-в-бит.

    Различается только служебное: `confirmed_via` и `status_word` (канал подтверждения) —
    это журнал, а не отчёт.
    """
    codes = ["00099"]
    # HTTP-мир: живой ответ 201 с теми же незнакомыми кодами
    http_service = DelayedService()
    http_service.slow_loads = set()
    http_service.load_status = 201
    http_service.load_body = {"capture_id": 101, "unknown_analytic_group_codes": codes}
    via_http = publish_over(http_service)
    # Мир поезда: ответ не пришёл, подтверждение регистром
    register_service = DelayedService(batches=[our_version(unknown_group_codes=codes)])
    via_register = publish_over(register_service)
    assert cli_report_of(via_http) == cli_report_of(via_register)
    assert via_http.confirmed_via == "response"
    assert via_register.confirmed_via == "register"
    assert via_http.status_word != via_register.status_word


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (["00099"], ("00099",)),  # список — как в ответе POST
        ('["00099"]', ("00099",)),  # JSON-строка со списком
        (None, ()),  # ключа нет — нет и предупреждения
        ("не JSON", ()),  # мусорная строка — предупреждение и пусто
        ({"код": 1}, ()),  # не список — предупреждение и пусто
        (["00000"], ()),  # сентинел вычитается (симметрия HTTP-пути, контракт §4.4)
        (["00000", "00099"], ("00099",)),  # настоящий сигнал переживает вычитание
        ('["00000", "00099"]', ("00099",)),  # вычитание и в JSON-строке
    ],
)
def test_unknown_group_codes_from_the_register_are_parsed_robustly(
    raw: Any, expected: tuple[str, ...]
) -> None:
    """Поле регистра живым замером не подтверждено: список / JSON-строка / отсутствие / мусор.

    Версия подтверждена регистром — неразбираемый список кодов не отказ, а пусто с
    предупреждением; сентинел `EMPTY_GROUP_CODE` вычитается тем же правилом, что в HTTP-пути.
    """
    service = DelayedService(batches=[our_version(unknown_group_codes=raw)])
    result = publish_over(service)
    assert result.confirmed_via == "register"
    assert result.unknown_group_codes == expected


def test_register_result_exposes_the_item_as_the_response() -> None:
    """`response` в пути регистра — сам элемент списка: числа версии читаются из него."""
    item = our_version(
        capture_id=777, row_count=143977, loaded_at="2026-12-09T09:12:33.000000"
    )
    service = DelayedService(batches=[item])
    result = publish_over(service)
    assert result.response == item
    assert result.capture_id == 777


# ── окно 162: healthz-проба и ветка «сбой до доставки» (review 159/161; backlog 15.12) ────────


def _register_always_fails(service: DelayedService) -> None:
    """Регистр отвечает транспортным сбоем каждый цикл — опрос работает до стены бюджета."""
    service.failing_gets = set(range(1, 1000))


def test_transport_failure_of_the_poll_probes_healthz_once_per_cycle(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """(окно 162) «Запрос не прошёл» в опросе регистра → ровно один GET /healthz на цикл, не
    больше; healthz недоступен транспортом — в журнале «сервис недоступен (healthz …)». Исход
    опроса проба не меняет: страховочный POST — как прежде. Мутации «пробы нет» и «проба на
    каждый GET» обязаны краснеть."""
    service = DelayedService()
    _register_always_fails(service)
    service.healthz_error = httpx.ConnectError("соединение не установлено")
    with caplog.at_level("INFO", logger="finplan"):
        result = publish_over(service)
    assert result.confirmed_via == "response", "проба — только строка в журнал, исход прежний"
    assert service.get_calls >= 2, "циклов опроса больше одного — есть что ограничивать"
    assert service.healthz_calls == service.get_calls, "ровно одна проба на цикл опроса"
    assert "недоступен (healthz" in caplog.text and "ConnectError" in caplog.text
    # (review 162, nit 3) «недоступен» — именно WARNING: мутация «warning → debug» краснеет
    unavailable = [r for r in caplog.records if "недоступен (healthz" in r.getMessage()]
    assert unavailable and all(r.levelno == logging.WARNING for r in unavailable)


@pytest.mark.parametrize(
    "probe",
    [httpx.ReadTimeout("healthz не ответил"), httpx.ConnectTimeout("healthz не соединился")],
    ids=["read-timeout", "connect-timeout"],
)
def test_healthz_timeout_counts_as_unavailable(
    probe: Exception, caplog: pytest.LogCaptureFixture,
) -> None:
    """(окно 162) Таймаут самой пробы — «недоступен», а не «сервис отвечает»."""
    service = DelayedService()
    _register_always_fails(service)
    service.healthz_error = probe
    with caplog.at_level("INFO", logger="finplan"):
        publish_over(service)
    assert "недоступен (healthz" in caplog.text
    assert "Сервис отвечает" not in caplog.text


def test_healthz_probe_error_outside_transport_error_does_not_break_the_publish(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """(окно 162, review 162 nit 1) Сбой самой пробы вне `TransportError` (`DecodingError` —
    `RequestError`: тело healthz не разобрано) читается как «недоступен» и не роняет публикацию:
    опрос идёт дальше по прежнему сценарию (бюджет → страховочный POST). Мутация «ловим только
    `TransportError`» обязана краснеть."""
    assert not isinstance(httpx.DecodingError("x"), httpx.TransportError)  # сам предмет nit
    service = DelayedService()
    _register_always_fails(service)
    service.healthz_error = httpx.DecodingError("тело healthz не разобрано")
    with caplog.at_level("INFO", logger="finplan"):
        result = publish_over(service)
    assert result.confirmed_via == "response"
    assert "недоступен (healthz: DecodingError)" in caplog.text
    assert service.load_calls == 2, "попытка №0 + страховочный POST — сценарий прежний"


# A: 1xx/3xx/4xx — нейтральное предупреждение. 1xx (100, 101) назван явно: информационный класс
#    живость сервиса не доказывает так же, как 3xx/4xx, и нижняя граница «отвечает» — 200.
@pytest.mark.parametrize(
    "status",
    [404, 302, 100, 101],
    ids=["404-not-routed", "302-redirect", "100-continue", "101-switching"],
)
def test_healthz_3xx_4xx_is_a_neutral_warning(status: int, caplog: pytest.LogCaptureFixture) -> None:
    """(окно 162, review 162 should_fix 1) 3xx/4xx от healthz — ни «отвечает» (404 от прокси на
    нероутенный `/healthz` и redirect живость сервиса не доказывают), ни «недоступен»: класс сбоя
    по такой пробе не определён — нейтральное WARNING «маршрут пробы не подтверждён». Исход опроса
    прежний (страховочный POST). Мутация «всё, что не 5xx, — отвечает» обязана краснеть.

    1xx (окно 163, review 162 nit) идёт той же нейтральной веткой: мутация нижней границы
    «отвечает» (`200 <= status < 300` → `100 <= status < 300`) обязана краснеть на 100/101."""
    service = DelayedService()
    _register_always_fails(service)
    service.healthz_status = status
    with caplog.at_level("INFO", logger="finplan"):
        result = publish_over(service)
    assert result.confirmed_via == "response", "проба — только строка в журнал, исход прежний"
    assert f"healthz: HTTP {status} — маршрут пробы не подтверждён, класс сбоя не определён" in caplog.text
    assert "Сервис отвечает" not in caplog.text and "Сервис недоступен" not in caplog.text
    neutral = [r for r in caplog.records if "маршрут пробы не подтверждён" in r.getMessage()]
    assert neutral and all(r.levelno == logging.WARNING for r in neutral)


def test_healthz_5xx_counts_as_unavailable(caplog: pytest.LogCaptureFixture) -> None:
    """(окно 162) 5xx от healthz — прокси перед лежащим бэкендом (кейс 502-деплоя соседа 15.12):
    «недоступен», а не «сервис отвечает — идёт вставка»."""
    service = DelayedService()
    _register_always_fails(service)
    service.healthz_status = 502
    with caplog.at_level("INFO", logger="finplan"):
        publish_over(service)
    assert "недоступен (healthz HTTP 502)" in caplog.text
    assert "Сервис отвечает" not in caplog.text


def test_healthz_up_means_the_insert_is_going(caplog: pytest.LogCaptureFixture) -> None:
    """(окно 162) Регистр «не прошёл», а healthz отвечает: сервис жив — идёт вставка (версия ещё
    не видна), опрос работает дальше по бюджету и подтверждает регистром. Мутация «классы
    перепутаны» (живой healthz читается как «недоступен») обязана краснеть."""
    service = DelayedService(batches=[our_version()])
    service.failing_gets = {1}  # первый цикл — сбой, второй — версия видна
    with caplog.at_level("INFO", logger="finplan"):
        result = publish_over(service)
    assert result.confirmed_via == "register"
    assert service.healthz_calls == 1
    assert "Сервис отвечает — идёт вставка" in caplog.text
    assert "Сервис недоступен" not in caplog.text
    # (review 162, should_fix 1) 2xx — «отвечает» уровнем INFO, не предупреждением
    assert any(r.levelno == logging.INFO and "Сервис отвечает" in r.getMessage() for r in caplog.records)


def test_connect_error_skips_the_register_poll_and_goes_straight_to_insurance(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """(окно 162, review 159 should_fix) Сбой ДО доставки (`ConnectError`): версии в регистре
    быть не может — опроса нет вовсе (get_calls == 0), страховочный POST повторяет попытку №0
    (load_calls == 2), даже если регистр уже «знает» нашу версию. Мутация «ветка
    `_UNDELIVERED_ERRORS` удалена» (ConnectError уходит в опрос → get_calls > 0) краснеет."""
    service = DelayedService(batches=[our_version()])  # регистр подтвердил бы — но опроса не будет
    service.undelivered_loads = {1}
    with caplog.at_level("INFO", logger="finplan"):
        result = publish_over(service)
    assert service.get_calls == 0, "запрос не доставлен — опрос регистра впустую сжёг бы бюджет"
    assert service.load_calls == 2, "попытка №0 + страховочный POST"
    assert result.confirmed_via == "response" and result.created is False
    assert "запрос не доставлен" in caplog.text


def test_confirmed_via_is_a_closed_literal() -> None:
    """(окно 162, review 159 nit) Канал подтверждения — замкнутый `Literal["response", "register"]`,
    а не `str`: третий канал неочередным значением не завести. Мутация «назад в str» (get_args
    пуст) обязана краснеть."""
    hints = get_type_hints(PublishResult)
    assert get_args(hints["confirmed_via"]) == ("response", "register")
