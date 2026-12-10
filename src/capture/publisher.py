"""Публикация версии захвата через сервис `fin-plan` (FR-023…FR-026, T042–T044).

## Источник истины — реализация сервиса, а не наш контракт

`contracts/capture-publish.md` писался до того, как эндпоинт был сдан, и **расходится** с
реализацией. Здесь зафиксирована форма, снятая с боевого контура 2026-08-18 (OpenAPI + прямая
разведка 422-диагностики; регистр при отказе любого кода не меняется, поэтому разведка безопасна).
Расхождения, каждое из которых меняло бы код:

| Наш контракт | Реализация сервиса |
|---|---|
| разделитель `;` | **запятая**; `;` даёт `header_mismatch` |
| один заголовок из 17 колонок для обеих гранулярностей | заголовок **по гранулярности**: `summary` — 9 колонок, `detail` — 17 |
| уникальность по (`as_of`, `grain`, отпечаток) | уникальность по (**`as_of`, `grain`**) — отпечаток в ключ не входит |
| `checksums` — по каждому источнику | `checksums` — **итоговый** объект `{qty_pcs, mass_g}`, значения **строками** |
| незнакомый код группы — отказ захвата | сервис **принимает** и возвращает списком в ответе |
| авторизация — токен сервиса | логин/пароль → JWT (решение владельца) |
| хвостовые пробелы в тексте сохраняются | сервис **обрезает** их на записи (`RTRIM`) |

## Почему заголовок зависит от гранулярности

В `summary` дополнительных измерений **нет вовсе**, в `detail` они есть и могут быть пустой ссылкой
(`0x00…00`). В CSV «нет измерения» и «измерение есть, значение пустое» выглядят одинаково — пустой
ячейкой, — и различить их можно только составом заголовка. Поэтому `summary` едет девятью колонками, а
не семнадцатью с пустым хвостом: иначе пустая ссылка и отсутствие измерения слились бы в одно, а в
`capture_row` это разные значения (`0x00…00` против `NULL`, контракт v1 §4.4).

## Почему сериализация своя, а не файл локального хранилища

Локальный формат (`store.write_rows_csv_gz`) — наш архив: все 17 колонок и BOM, чтобы версию можно
было открыть руками при разборе расхождений. Формат провода задаёт сервис. Едиными остаются
**канонический порядок строк** (`sort_canonically`) и **нормализация значений** (`fingerprint.normalize`) —
именно они определяют отпечаток, и расщепить их означало бы получить два разных отпечатка на одних
данных.

## Ретраи

`tenacity` — на сетевых сбоях и `5xx`, где исход неизвестен. Повтор безопасен, потому что
идемпотентность серверная: тот же (`as_of`, `grain`) с тем же отпечатком вернёт `200` и существующий
`capture_id`, а не создаст вторую версию. На `4xx` повторов нет: содержимое от повтора не изменится.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from src.capture import model
from src.capture.fingerprint import _FIELDS, fields_for, normalize, wire_value
from src.capture.grains import sort_canonically
from src.capture.model import EMPTY_GROUP_CODE, CaptureMeta, CaptureRow, Grain
from src.config.settings import PublisherSettings
from src.models.errors import FinplanRunError

logger = logging.getLogger("finplan")

_LOGIN_PATH = "/api/v1/fin-plan/auth/login"
_LOAD_PATH = "/api/v1/fin-plan/capture/load"
_ROWS_PATH = "/api/v1/fin-plan/capture/batches/rows"

#: Список версий регистра. Единственный источник константы и разбора формы ответа этого эндпоинта —
#: здесь (фича 010, research D7): его читают и сторож моментов (`scheduled.fetch_accepted_as_of`),
#: и опрос подтверждения публикации (`CapturePublisher`). Две копии разбора одного ответа — тот
#: класс дублирования, который T081 убрал у `_json_body` (конституция X, симметрия).
_BATCHES_PATH = "/api/v1/fin-plan/capture/batches"

#: Максимум `limit` эндпоинта — 50 (OpenAPI 2026-11-02); регистр мал (ретенция ≈ неделя), но
#: пагинация обрабатывается до конца, чтобы рост регистра не сделал чтение молча неполным.
_BATCHES_PAGE = 50

#: Разделитель провода — запятая (замер: `;` даёт `header_mismatch`).
_DELIMITER = ","

#: Сколько первых полей общи обеим гранулярностям. Было 9 (замер: сервис ждал ровно 9 колонок в
#: `summary`); окно 110 (Э1-Б) добавляет `mass_fine_g` десятым общим полем — соседи приняли эту меру
#: «в той же строке, что лигатурная масса» для ОБЕИХ гранулярностей (F8.4,
#: docs/issues/draft-f8-3-otvet-i-f8-4.md), не только для `detail`.
_SHARED_COLUMN_COUNT = 10

#: Колонки провода **выведены** из `_FIELDS`, а не переписаны рядом: по `_FIELDS` считается отпечаток,
#: и два независимых списка разъехались бы молча — тело уехало бы в одном порядке, а отпечаток был бы
#: посчитан в другом, то есть сервер не смог бы подтвердить содержимое (найдено на code-review).
SUMMARY_COLUMNS: tuple[str, ...] = _FIELDS[:_SHARED_COLUMN_COUNT]

#: Дополнительные измерения `detail` — их отсутствие в заголовке `summary` и означает «измерения нет».
DETAIL_ONLY_COLUMNS: tuple[str, ...] = _FIELDS[_SHARED_COLUMN_COUNT:]

DETAIL_COLUMNS: tuple[str, ...] = _FIELDS


def columns_for(grain: Grain) -> tuple[str, ...]:
    """Колонки провода для гранулярности."""
    if grain == "balances":
        # Фича 007 (§4.6): свой набор колонок — из единого источника `fingerprint.fields_for`
        # (тот же довод, что у SUMMARY/DETAIL: два списка разъехались бы молча).
        return fields_for("balances")
    if grain == "sales":
        # Фича 008 (§4.7): свой набор колонок — из единственного источника
        # `fingerprint.fields_for` (тот же довод, что у balances: два списка разошлись бы молча).
        return fields_for("sales")
    return SUMMARY_COLUMNS if grain == "summary" else DETAIL_COLUMNS


class PublishError(FinplanRunError):
    """Публикация или чтение регистра не состоялись.

    Гарантия «регистр не изменён» здесь НЕ объявляется: она верна для `409`/`422`, где сервис успел
    ответить, но неверна для `PublishUnknownOutcomeError`. Обещать её в базовом классе значило бы
    объявлять её и там, где исход неизвестен.
    """

    exit_code = 19


class PublishConflictError(PublishError):
    """`409` — момент (`as_of`, `grain`) занят версией с другим содержимым. Регистр не изменён.

    Не перезаписывается и не повторяется: одинаковый объявленный момент при разошедшемся содержимом —
    это либо переписанные в BI значения (конституция 1.3.0), либо дефект расчёта, и решать, что из
    двух, обязан человек. Диагностика поэтому несёт **оба** отпечатка.
    """


class PublishRejectedError(PublishError):
    """`422` — дефект содержимого: сервис назвал код ошибки и координаты. Регистр не изменён."""


class PublishUnknownOutcomeError(PublishError):
    """Сеть или нечитаемый ответ: **исход неизвестен**, и утверждать «регистр не изменён» нельзя.

    Отдельный класс, а не общий `PublishError`, именно из-за этого различия. При `409`/`422` сервис
    успел ответить, то есть точно ничего не записал. При обрыве или таймауте запрос мог дойти и
    завершиться успешно — клиент просто не узнал ответа. Повтор безопасен (идемпотентность серверная),
    но состояние регистра до повтора неизвестно, и путать эти два исхода в диагностике значило бы
    сообщать оператору то, чего мы не проверяли (принцип I; найдено на code-review).
    """


@dataclass(frozen=True)
class PublishResult:
    """Итог публикации.

    `created` различает `201` и `200`: оба — успех, но «версия создана» и «версия уже была» — разные
    факты для журнала, и склеивать их значило бы потерять единственный признак того, что повтор
    действительно сработал как повтор.
    """

    capture_id: int
    created: bool
    unknown_group_codes: tuple[str, ...]
    response: dict[str, Any]

    @property
    def status_word(self) -> str:
        return "создана" if self.created else "уже существовала (идемпотентный повтор)"


def rows_csv(rows: list[CaptureRow], grain: Grain) -> str:
    """Строки захвата → CSV провода: заголовок по гранулярности, канонический порядок.

    Без BOM: BOM нужен человеку, открывающему архив руками, а на проводе он лишний байт в начале
    первой колонки заголовка. Сервис его терпит (замерено), но полагаться на терпимость там, где можно
    не создавать проблему, незачем.
    """
    columns = columns_for(grain)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=_DELIMITER, lineterminator="\n")
    writer.writerow(columns)
    for row in sort_canonically(rows, grain):
        # Окно 140: у balances mass_fine_g — пустая ячейка (мера не объявлена, мандат 121/ТЗ §8.2);
        # у summary/detail значение едет как есть.
        writer.writerow([normalize(wire_value(row, name, grain)) for name in columns])
    return buffer.getvalue()


def rows_csv_gz(rows: list[CaptureRow], grain: Grain) -> bytes:
    """Тело части `rows`: CSV провода, сжатый gzip.

    `mtime=0`: gzip по умолчанию пишет в заголовок время сжатия, из-за чего один и тот же захват давал
    бы разные байты от прогона к прогону. Для идемпотентности это безразлично (ключ считается по
    содержимому), а вот для сравнения «отправили то же самое» — нет.
    """
    return gzip.compress(rows_csv(rows, grain).encode("utf-8"), mtime=0)


def meta_payload(meta: CaptureMeta) -> dict[str, Any]:
    """`CaptureMeta` → JSON части `meta` в форме, которую требует сервис.

    Обязательные поля — `as_of`, `grain`, `fingerprint`, `row_count`, `checksums` (замер разведки).
    Меры передаются **строками**: числовой литерал JSON — двоичный `float`, и `1234.567` в нём
    представимо лишь приближённо, из-за чего объявленная контрольная сумма разошлась бы с посчитанной
    сервером по `numeric(18,3)`. Сервис это требование проверяет явно.

    Остальное — наши поля аудита. Сервис лишние ключи принимает (замерено) и складывает диагностику в
    `capture_batch.source_diagnostics`, поэтому паспорта источников и вердикт готовности едут вместе с
    версией, а не остаются только в локальном архиве: ответ на вопрос «на каких входах» должен жить
    там же, где данные (принцип III).
    """
    total_qty = sum((c.sum_qty_pcs for c in meta.checksums.values()), Decimal(0))
    total_mass = sum((c.sum_mass_g for c in meta.checksums.values()), Decimal(0))
    # Окно 110 (Э1-Б, F8.4): контрольная сумма по mass_fine_g — рядом с существующими, тем же путём.
    total_mass_fine = sum((c.sum_mass_fine_g for c in meta.checksums.values()), Decimal(0))
    # Фича 008 (§4.7): руб-мера — только для grain sales; None = «мера не объявлена» (ключ в
    # checksums не едет — та же семантика, что у mass_fine_g у balances, ТЗ §8.2).
    total_rub = (
        sum((c.sum_rub for c in meta.checksums.values() if c.sum_rub is not None), Decimal(0))
        if any(c.sum_rub is not None for c in meta.checksums.values())
        else None
    )
    return {
        "as_of": meta.as_of.isoformat(timespec="microseconds"),
        "grain": meta.grain,
        "fingerprint": meta.fingerprint,
        "row_count": meta.row_count,
        "checksums": {
            "qty_pcs": normalize(total_qty), "mass_g": normalize(total_mass),
            # Окно 140 (ТЗ §8.2): у balances мера чистоты не объявлена — ключа в checksums НЕТ
            # (= NULL у приёмника); «0.000» их CHECK отвергает (§6.2). Та же семантика, что у
            # локального архива (`store`: ключ выпадает при `mass_fine_declared=False`).
            **(
                {"mass_fine_g": normalize(total_mass_fine)}
                if meta.grain not in ("balances", "sales")
                else {}
            ),
            **(
                {"cost_rub": normalize(total_rub)}
                if total_rub is not None
                else {}
            ),
        },
        "loaded_by": meta.created_by,
        "source_diagnostics": {
            "as_of_source": meta.as_of_source,
            # Наша сторона проверки кодов: сервис вернёт свой список незнакомых, но наш снят на
            # момент захвата и против нашего зеркала, и эти два списка могут не совпасть.
            "unresolved_group_codes": model.sorted_group_codes(meta.unknown_group_codes),
            "empty_group_rows": meta.empty_group_rows,
            "period_from_plan_rows": meta.period_from_plan_rows,
            "unresolved_period_rows": meta.unresolved_period_rows,
        "period_unresolved_zeroed_rows": meta.period_unresolved_zeroed_rows,
        # А1 (окно 131): счётчик битой группы — металл fallback из `ОсновнойМеталл`. Для версий до
        # окна ключа нет — читается нулём той же конвенцией, что и остальные счётчики.
        "metal_from_main_metal_rows": meta.metal_from_main_metal_rows,
        "null_rub_rows": meta.null_rub_rows,
        "future_period_cut_rows": meta.future_period_cut_rows,
        "unrecognized_registrar_rows": meta.unrecognized_registrar_rows,
        "adm_deleted_rows": meta.adm_deleted_rows,
        "period_from": meta.period_from.isoformat() if meta.period_from else None,
        "period_to": meta.period_to.isoformat() if meta.period_to else None,
            "tool_version": meta.tool_version,
            "created_at": meta.created_at.isoformat(),
            "readiness": {
                "overall": meta.readiness.overall,
                "decided_at": meta.readiness.decided_at.isoformat(),
                "checks": {c.name: {"status": c.status, "detail": c.detail} for c in meta.readiness.checks},
            },
            "sources": [
                {
                    "source_code": s.source_code,
                    # `tables` и `threshold_seconds` отправляются тоже: без них версия, прочитанная из
                    # регистра, оказывалась беднее локального `meta.json`, а ответ «на каких входах»
                    # должен жить рядом с данными (принцип III; найдено на code-review).
                    "tables": list(s.tables),
                    "load_class": s.load_class,
                    "vintage": s.vintage.isoformat() if s.vintage else None,
                    "residual_gap_seconds": s.residual_gap_seconds,
                    "cutoff_applied": s.cutoff_applied,
                    "threshold_seconds": s.threshold_seconds,
                }
                for s in meta.sources
            ],
            "checksums_by_source": {
                source: {
                    "row_count": c.row_count,
                    "qty_pcs": normalize(c.sum_qty_pcs),
                    "mass_g": normalize(c.sum_mass_g),
                    # Окно 140: ключ суммы чистоты — только у версий с объявленной мерой
                    # (семантика окна 121, прецедент `store.py` meta.json).
                    **(
                        {"mass_fine_g": normalize(c.sum_mass_fine_g)}
                        if c.mass_fine_declared
                        else {}
                    ),
                }
                for source, c in sorted(meta.checksums.items())
            },
        },
    }


def _json_body(
    response: httpx.Response, *, what: str, error: type[PublishError] = PublishError
) -> Any:
    """Тело ответа как JSON. **Единственная копия** этого разбора (задача П1, долг T081).

    До П1 копий было ТРИ — `_authorize`, `_interpret`, `read_rows` — и различались они только тем,
    что писали в сообщение и какой класс ошибки поднимали. Мутации закрывали их по одной: правка,
    внесённая в одну копию, краснела по построению и ничего не доказывала (конституция 1.6.0,
    принцип X). Свести их в одну — законно именно потому, что независимого пересчёта здесь не было:
    три копии не сверяли друг друга, они просто повторялись.

    `error` — параметр, а не ветвление внутри: разница между «отказ» и «исход неизвестен» реальна и
    обязана остаться. Успешный код с не-JSON телом означает, что версия МОГЛА быть создана
    (так отвечает промежуточный прокси, а не сервис), и повторять публикацию слепо нельзя.
    """
    try:
        return response.json()
    except ValueError as exc:
        raise error(
            f"{what}: тело ответа не разбирается как JSON ({exc}); "
            f"первые 200 байт: {response.text[:200]!r}"
        ) from exc


def _extract_batches(payload: Any) -> list[dict[str, Any]]:
    """Достать элементы списка из ответа `GET /batches`.

    Перенесено из `scheduled.py` без изменения поведения (фича 010, research D7): эндпоинт один,
    его читают сторож моментов и опрос подтверждения публикации, и две копии разбора формы
    ответа разошлись бы молча. OpenAPI не фиксирует форму ответа (generic object); таблица
    регистра (`capture_batch`) даёт поля `as_of`/`grain`/`status`. Допускаются обе естественные
    формы: голый список и обёртка со списком (`items`/`batches`). Незнакомая форма — исключение:
    наблюдатель обязан упасть громко, а не прочитать пустоту как «слепков нет».
    """
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        for key in ("items", "batches"):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
        else:
            raise ValueError(f"неожиданная форма ответа GET /batches: ключи {sorted(payload)}")
    else:
        raise ValueError(f"неожиданная форма ответа GET /batches: {type(payload).__name__}")
    if not all(isinstance(i, dict) for i in items):
        raise ValueError("GET /batches вернул не-объектные элементы")
    return items


def _diagnostics(response: httpx.Response) -> tuple[str, str, dict[str, Any]]:
    """Ответ об отказе → (код ошибки, сообщение, тело). Форма: `{"detail": {"error", "message"}}`.

    `_json_body` здесь СОЗНАТЕЛЬНО не используется, и это не забытая четвёртая копия. Контракт
    другой: диагностика отказа не имеет права падать сама — она вызывается уже внутри обработки
    ошибки, и исключение отсюда затёрло бы исходную причину своим стеком. Поэтому неразбираемое
    тело здесь не ошибка, а ответ `("unparseable", <первые 500 байт>, {})`.
    """
    try:
        body = response.json()
    except ValueError:
        return ("unparseable", response.text[:500], {})
    detail = body.get("detail", body) if isinstance(body, dict) else body
    if isinstance(detail, dict):
        return (str(detail.get("error", "?")), str(detail.get("message", detail)), body)
    if isinstance(detail, list):
        # Валидация самого FastAPI (а не наша ветка сервиса) отдаёт `detail` СПИСКОМ ошибок. Без этой
        # ветки такой ответ давал бы `error = "?"` и пустое сообщение — то есть отказ без причины.
        return ("validation_error", json.dumps(detail, ensure_ascii=False), {"detail": detail})
    return ("?", str(detail), body if isinstance(body, dict) else {})


class _RetryableUpstream(Exception):
    """Исход неизвестен (сеть или `5xx`) — повтор безопасен благодаря серверной идемпотентности."""


def _log_retry(state: RetryCallState) -> None:
    logger.warning(
        "Публикация: попытка %d не удалась (%s) — повтор",
        state.attempt_number,
        state.outcome.exception() if state.outcome else "?",
    )


class CapturePublisher:
    """Клиент публикации захвата.

    Токен берётся из настроек, если он выдан заранее, иначе добывается логином. Хранится только в
    памяти процесса и в журнал не попадает.
    """

    def __init__(self, settings: PublisherSettings, client: httpx.Client | None = None) -> None:
        self._settings = settings
        # Владение клиентом: переданный извне закрывает вызывающий. Закрывать чужой объект в `__exit__`
        # значило бы ломать его дальнейшее использование — например, в тесте, где один клиент обслуживает
        # несколько публикаций (найдено на code-review).
        self._owns_client = client is None
        #: Последняя попытка упала на 401 — различает «исход неизвестен» и «дело в авторизации».
        self._last_was_unauthorised = False
        self._client = client or httpx.Client(
            base_url=settings.base_url, timeout=settings.timeout_seconds
        )
        self._token = settings.token

    def __enter__(self) -> CapturePublisher:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _authorize(self) -> dict[str, str]:
        if self._token is None:
            response = self._client.post(
                _LOGIN_PATH,
                json={"email": self._settings.user, "password": self._settings.password},
            )
            if response.status_code != 200:
                code, message, _ = _diagnostics(response)
                raise PublishError(
                    f"вход в сервис не выполнен (HTTP {response.status_code}, {code}): {message}"
                )
            token = _json_body(response, what="вход в сервис").get("access_token")
            if not token:
                raise PublishError("сервис не вернул access_token — публиковать нечем")
            self._token = str(token)
            logger.info("Вход в сервис выполнен, токен получен")
        return {"Authorization": f"Bearer {self._token}"}

    def publish(self, meta: CaptureMeta, rows: list[CaptureRow]) -> PublishResult:
        """Опубликовать версию: `201` / `200` — успех, `409` / `422` — отказ (T043).

        Тело собирается до первой попытки: `multipart` со сжатой частью пересылается при повторе
        побайтово тем же, иначе повтор отправил бы другие данные под тем же ключом идемпотентности.
        """
        payload = meta_payload(meta)
        body = rows_csv_gz(rows, meta.grain)
        logger.info(
            "Публикация захвата: as_of=%s, grain=%s, строк=%d, тело %.1f КиБ",
            meta.as_of, meta.grain, meta.row_count, len(body) / 1024,
        )
        response = self._post_with_retries(payload, body)
        return self._interpret(response, meta)

    def _post_once(
        self, payload: dict[str, Any], body: bytes, *, timeout: float
    ) -> httpx.Response:
        """Одна попытка POST публикации: запрос + ветки `5xx`/`401-истёк`.

        Тело извлечено из tenacity-попытки (фича 010, research D2): тот же POST нужен и «попытке
        №0» с коротким read-timeout (`post_timeout_seconds`), и страховке с полным — иначе ветки
        401/5xx размножились бы второй копией (прецедент T081 у `_json_body`). `timeout` задаётся
        явно всегда (скаляр httpx: все виды таймаута равны), чтобы вызов не зависел от умолчания
        клиента: страховка ждёт ответ полный `timeout_seconds`, попытка №0 — короткий.

        Тело собирается один раз и пересылается побайтово тем же — идемпотентность повторов
        (см. `publish`).
        """
        response = self._client.post(
            _LOAD_PATH,
            headers=self._authorize(),
            data={"meta": json.dumps(payload, ensure_ascii=False)},
            files={"rows": ("rows.csv.gz", body, "application/gzip")},
            timeout=timeout,
        )
        if response.status_code >= 500:
            raise _RetryableUpstream(f"HTTP {response.status_code}")
        if response.status_code == 401 and self._token is not None:
            # Токен истёк. Перелогин возможен ТОЛЬКО если есть логин и пароль: при
            # `FINPLAN_SERVICE_TOKEN` они не обязательны и обычно пусты, и притворяться, что мы
            # умеем обновить такой токен, значило бы уводить диагностику в ложную сторону.
            if self._settings.user and self._settings.password:
                logger.info("Сервис ответил 401 — токен истёк, повторный вход по логину")
                self._token = None
                self._last_was_unauthorised = True
                raise _RetryableUpstream("HTTP 401, токен истёк")
            raise PublishError(
                "сервис ответил 401: токен из FINPLAN_SERVICE_TOKEN истёк или отозван, а логина "
                "и пароля для повторного входа нет — задайте FINPLAN_SERVICE_USER/PASSWORD либо "
                "обновите токен"
            )
        return response

    def _post_with_retries(self, payload: dict[str, Any], body: bytes) -> httpx.Response:
        settings = self._settings

        @retry(
            retry=retry_if_exception_type((_RetryableUpstream, httpx.TransportError)),
            stop=stop_after_attempt(settings.attempts),
            wait=wait_exponential(multiplier=settings.backoff_seconds),
            before_sleep=_log_retry,
            reraise=True,
        )
        def attempt() -> httpx.Response:
            return self._post_once(payload, body, timeout=settings.timeout_seconds)

        self._last_was_unauthorised = False
        try:
            return attempt()
        except (httpx.HTTPError, _RetryableUpstream) as exc:
            if self._last_was_unauthorised:
                # Здесь исход как раз ИЗВЕСТЕН: сервис ответил, значит регистр не тронут, а причина —
                # авторизация, а не сеть. Сказать «исход неизвестен, проверьте регистр» значило бы и
                # сообщить непроверенное, и спрятать настоящую причину (принцип I).
                raise PublishError(
                    f"публикация не выполнена: сервис отвечает 401 после {settings.attempts} попыток "
                    "с повторным входом — учётные данные отозваны или изменены. Регистр не изменён"
                ) from exc
            # Попытки исчерпаны. Наружу это обязано выйти ошибкой прогона с кодом возврата, а не
            # трейсбеком `httpx`: планировщик иначе не отличит «сервис недоступен» от «опечатка в
            # аргументе» (обе дали бы код 1).
            raise PublishUnknownOutcomeError(
                f"публикация не подтверждена после {settings.attempts} попыток: "
                f"{type(exc).__name__}: {exc}. Исход НЕИЗВЕСТЕН — запрос мог дойти; повтор безопасен "
                "благодаря серверной идемпотентности, но состояние регистра нужно проверить через "
                "GET /capture/batches"
            ) from exc

    def _interpret(self, response: httpx.Response, meta: CaptureMeta) -> PublishResult:
        if response.status_code in (200, 201):
            # Успешный код с не-JSON телом: так отвечает промежуточный прокси, а не сервис. Версия
            # могла быть создана, поэтому исход НЕИЗВЕСТЕН, а не «отказ».
            body = _json_body(
                response,
                what=f"публикация (HTTP {response.status_code})",
                error=PublishUnknownOutcomeError,
            )
            capture_id = body.get("capture_id")
            if capture_id is None:
                raise PublishError(
                    f"сервис вернул HTTP {response.status_code} без capture_id: {body}"
                )
            # Сервис называет поле `unknown_analytic_group_codes` (замер по реальному ответу
            # 2026-08-19), а не `unknown_group_codes`, как называется колонка в таблице. Прежний клиент
            # читал имя колонки и молча получал пустой список: обработка «сервис принимает незнакомые
            # коды и возвращает их списком» ни разу не срабатывала. Оба имени принимаются — второе как
            # резерв, если форма ответа однажды догонит имя колонки.
            reported = (
                body.get("unknown_analytic_group_codes")
                or body.get("unknown_group_codes")
                or ()
            )
            # Наш сентинел из списка вычитается: сервис его знать не обязан и честно возвращает как
            # незнакомый, но у НАС он свой по построению. Оставить его — значит получать предупреждение
            # в каждом захвате и утопить сигнал «в BI появилась новая группа» (контракт §4.4).
            unknown = tuple(
                str(c) for c in reported if str(c) != EMPTY_GROUP_CODE
            )
            if unknown:
                # Не отказ: наш справочник — зеркало, и его несвежесть не делает данные BI неверными.
                # Молчать тоже нельзя — код придётся завести в `dict_analytic_group` до записи выхода.
                logger.warning(
                    "Сервис принял %d незнакомых кодов аналитических групп: %s — завести в "
                    "dict_analytic_group до записи оперативного плана",
                    len(unknown), ", ".join(unknown),
                )
            return PublishResult(
                capture_id=int(capture_id),
                created=response.status_code == 201,
                unknown_group_codes=unknown,
                response=body,
            )

        code, message, body = _diagnostics(response)
        if response.status_code == 409:
            raise PublishConflictError(
                f"момент занят другой версией (HTTP 409, {code}): {message}. "
                f"Отправленный отпечаток: {meta.fingerprint}. "
                f"Диагностика сервиса: {json.dumps(body, ensure_ascii=False)}. "
                "Версия не публикуется: одинаковый as_of при разошедшемся содержимом разбирают, а не "
                "перезаписывают"
            )
        if response.status_code == 422:
            raise PublishRejectedError(
                f"состав захвата отклонён сервисом (HTTP 422, {code}): {message}. "
                f"Диагностика сервиса: {json.dumps(body, ensure_ascii=False)}"
            )
        raise PublishError(f"неожиданный ответ сервиса HTTP {response.status_code} ({code}): {message}")

    def read_rows(self, capture_id: int, page_size: int = 1000) -> list[dict[str, Any]]:
        """Все строки версии постранично — для сверки «что отправили == что записано» (T058).

        `capture_id` передаётся всегда, в том числе на первой странице: без него сервис разрешает
        «последнюю», и приземлившаяся между страницами публикация склеила бы страницы разных версий
        (предупреждение в описании эндпоинта).

        Единственный потребитель — приёмочная сверка после снятия блокировки T058; в суточном прогоне
        чтение не нужно, потому что идемпотентность серверная и смотреть регистр перед отправкой не
        требуется.
        """
        collected: list[dict[str, Any]] = []
        offset = 0
        while True:
            try:
                response = self._client.get(
                    _ROWS_PATH,
                    headers=self._authorize(),
                    params={"capture_id": capture_id, "limit": page_size, "offset": offset},
                )
            except httpx.HTTPError as exc:
                # Чтение — не публикация, и трейсбек `httpx` наружу не выпускаем: сверка идёт тем же
                # прогоном, и её отказ обязан быть кодом возврата. Про состояние регистра здесь ничего
                # не утверждаем и утверждать не нужно: чтение его не меняет — не удалось именно прочитать.
                raise PublishError(
                    f"прочитать строки версии {capture_id} не удалось (смещение {offset}): "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
            if response.status_code != 200:
                raise PublishError(
                    f"чтение строк версии {capture_id} не удалось: HTTP {response.status_code} "
                    f"{response.text[:200]!r}"
                )
            body = _json_body(response, what=f"чтение строк версии {capture_id}")
            page = body.get("items") or []
            collected.extend(page)
            if len(page) < page_size:
                return collected
            offset += page_size
