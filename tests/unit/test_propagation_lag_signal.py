"""Недоезд движений перестаёт молчать: порог, сигнал и его место. Окно 105, `REQ-5`/`REQ-6`.

## Что было и чего не было

`propagation_result` возвращает `status="passed"` при частичном лаге и пишет `logger.warning`;
блокирует только полный ноль доехавших. Порога **по времени** не было ни в одной копии:
`PropagationResult.status` булев по составу (`documents_with_movements == documents_checked`).
При этом само время **уже измерялось** — `oldest_missing` уходит в `facts` как `oldest_missing_at`
по каждой паре. То есть величина была снята, а наружу прогона не выходила: в паспорте стояло
`"readiness": "passed"` — одно слово, в котором трёхсуточное отставание регистра размещений
неотличимо от полного доезда.

Наблюдённая величина, ради которой это закрывается: окно 104 нашло семь планов от 07.09.2026,
отсутствующих в `РазмещениеВПланы.Обороты` и `ОстаткиПланов.Итоги` полностью, два из них лежат в BI
с 04.09 10:12:35 — **трое суток**. Следствие содержательное: строки, которые 1С показывает как
`ОстатокПланов`, попадают у нас в `Остатки`.

## Что здесь НЕ проверяется, и почему это правильно

**Не проверяется, что лаг роняет прогон.** Ветка «поднять частичный лаг до отказа» закрыта решением
владельца 2026-08-25 (протокол приёмки этапа 2, п. 5: лаг измеряется и раскрывается по источникам).
Исход один — видимый сигнал в результате успешного прогона.

**Не проверяется слияние ветвей отказа.** Сводка окна 103 (`validate.rejection_summary`) строится
только из `exc.codes` инвариантов и живёт в ветви `CaptureInvalidError` (код возврата **18**), а
доезд — в ветви `CaptureNotReadyError` (код **17**). Сигнал поэтому живёт в паспорте, а не в сводке
отказа; тест это закрепляет, чтобы «улучшение» не свело две ветви в одну молча.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from src.capture.model import CaptureMeta, CheckResult, Checksum, ReadinessVerdict
from src.capture.readiness import PROPAGATION_LAG_LIMIT_HOURS, propagation_lag_report
from src.capture.service import capture_passport
from src.config.settings import AsOfThresholds

#: СРОК доезда (`due_by` пробы своевременности). Просрочка мерится от него, а не от `as_of`
#: (решение по кругу 1, `must_fix` 2): выборка по построению даёт `oldest_missing <= due_by`,
#: поэтому «просрочка сверх срока» начинается с нуля и граница достижима с обеих сторон.
_DUE_BY = datetime(2026, 9, 7, 8, 30, 0)

#: Пара, отставшая на трое суток — ровно то, что замерило окно 104.
_LAGGING = {
    "document": "Документы.План",
    "register": "РегистрыНакопления.РазмещениеВПланы.Обороты",
    "arrived": 19,
    "checked": 20,
    "status": "lag",
    "oldest_missing_at": datetime(2026, 9, 4, 10, 12, 35).isoformat(),
}

#: Пара, отставшая на четыре часа — внутри одной суточной каденции батча, сигналом не является.
_FRESH_LAG = {
    "document": "Документы.Заявка",
    "register": "РегистрыНакопления.ОстаткиЗаявок",
    "arrived": 18,
    "checked": 20,
    "status": "lag",
    "oldest_missing_at": datetime(2026, 9, 7, 4, 30, 0).isoformat(),
}

#: Пара, доехавшая целиком: `oldest_missing_at = None`, отставания измерять нечем.
_ARRIVED = {
    "document": "Документы.РезервированиеТоваровСоСклада",
    "register": "РегистрыНакопления.РезервированиеТоваровСоСклада",
    "arrived": 20,
    "checked": 20,
    "status": "ok",
    "oldest_missing_at": None,
}


def _verdict(*pairs: dict[str, object]) -> ReadinessVerdict:
    """Успешный вердикт готовности с заданными парами СВОЕВРЕМЕННОСТИ.

    Сигнал читает `readiness.timeliness` (не блокирующую пробу), а не `readiness.propagation`
    (блокирующую): «доехало ли то, что уже обязано было доехать» задаётся только там — решение по
    кругу 1 окна 106. Частичная просрочка версию не отменяет (владелец, 2026-08-25).
    """
    return ReadinessVerdict(
        stability=CheckResult("stability", "passed", "две одинаковые пробы подряд"),
        propagation=CheckResult(
            "propagation", "passed", "движения доехали по всем парам",
            facts={"pairs": []},
        ),
        thresholds=CheckResult("thresholds", "passed", "as_of в пределах порогов"),
        decided_at=_DUE_BY,
        timeliness=CheckResult(
            "timeliness", "passed", "просрочка сверх срока раскрыта",
            facts={"due_by": _DUE_BY.isoformat(), "pairs": list(pairs)},
        ),
    )


# --- REQ-5: порог назван числом, обоснован и существует в одной копии -----------------------------

def test_the_limit_is_one_day_in_one_copy() -> None:
    """Порог — сутки, ровно один период суточного утреннего батча BI, и он в одной копии."""
    assert PROPAGATION_LAG_LIMIT_HOURS == 24.0


def test_the_limit_is_not_an_as_of_threshold() -> None:
    """Порог доезда НЕ переиспользует `AsOfThresholds` — там предмет другой.

    `warn_hours`/`error_hours` измеряют возраст самого `as_of`, то есть «данные устарели». Доезд
    измеряет другое: движение по конкретному документу не появилось в регистре. Совпадение чисел
    было бы совпадением, а переиспользование поля связало бы два независимых решения в одно.
    """
    defaults = AsOfThresholds()
    assert PROPAGATION_LAG_LIMIT_HOURS != defaults.warn_hours
    assert (defaults.warn_hours, defaults.error_hours) == (12.0, 24.0), (
        "значения порогов свежести изменились — проверьте, что порог доезда по-прежнему свой, "
        "а не совпал с чужим по случайности"
    )


# --- REQ-5: отставание видно из результата прогона ------------------------------------------------

def test_a_three_day_lag_crosses_the_limit() -> None:
    """Наблюдённое трёхсуточное отставание попадает в `over_limit` с посчитанным числом часов."""
    report = propagation_lag_report(_verdict(_LAGGING))
    over = report["over_limit"]
    assert isinstance(over, list) and len(over) == 1, f"ожидалась одна пара сверх порога, вышло {over}"
    assert over[0]["register"] == "РегистрыНакопления.РазмещениеВПланы.Обороты"
    # 04.09 10:12:35 → 07.09 08:30:00 = 70 ч 17 мин 25 с
    assert over[0]["lag_hours"] == pytest.approx(70.29, abs=0.01)
    assert over[0]["oldest_missing_at"] == _LAGGING["oldest_missing_at"]


def test_the_third_state_is_reachable_pairs_without_over_limit() -> None:
    """**Анти-вырождение (решение по кругу 1, п. 3): вход, при котором `pairs` непусто, а `over_limit` пуст.**

    Именно этого состояния круг 1 лишился молча: пока просрочка мерилась от `as_of`, выборка по
    построению давала `lag >= окно`, порог был равен окну, и `over_limit` совпадал с `pairs` —
    сигнал, звучащий всегда, равен отсутствию сигнала (`docs/gates/106-review.md`, must_fix 2).

    Здесь просрочка мерится **от срока**: документ, не доехавший на 4 ч сверх срока, раскрывается в
    `pairs`, но порога допуска (24 ч) не переходит. Зонды, которые обязаны краснеть здесь: (а) мерить
    просрочку от `as_of` вместо `due_by`; (б) приравнять порог к окну пробы.
    """
    report = propagation_lag_report(_verdict(_FRESH_LAG))
    assert report["over_limit"] == [], (
        "третье состояние недостижимо: любая просрочка сразу считается сверхпороговой — сигнал "
        "выродился в тавтологию"
    )
    pairs = report["pairs"]
    assert isinstance(pairs, list) and len(pairs) == 1, "пара обязана быть РАСКРЫТА, даже не перейдя порог"
    assert pairs[0]["lag_hours"] == pytest.approx(4.0, abs=0.01)


def test_a_fully_arrived_pair_has_nothing_to_measure() -> None:
    """У доехавшей пары `oldest_missing_at` пуст — она не попадает ни в `pairs`, ни в `over_limit`.

    Это важнее, чем выглядит: подстановка нуля вместо «измерять нечего» дала бы пару с нулевым
    отставанием, то есть утверждение о времени там, где времени нет.
    """
    report = propagation_lag_report(_verdict(_ARRIVED))
    assert report["pairs"] == []
    assert report["over_limit"] == []


def test_mixed_pairs_are_separated_by_the_limit() -> None:
    """Три пары разом: раскрываются обе измеримые, порог переходит одна."""
    report = propagation_lag_report(_verdict(_LAGGING, _FRESH_LAG, _ARRIVED))
    pairs = report["pairs"]
    over = report["over_limit"]
    assert isinstance(pairs, list) and isinstance(over, list)
    assert len(pairs) == 2 and len(over) == 1
    assert report["limit_hours"] == PROPAGATION_LAG_LIMIT_HOURS


# --- Окно 106, REQ-4: граница over_limit покрыта ровно на стыке ------------------------------------

def test_the_boundary_uses_the_raw_lag_not_the_rounded_one() -> None:
    """`over_limit` сравнивается по СЫРОМУ значению лага, а не по округлённому (окно 106, `REQ-4`).

    Зонд гейта окна 105 доказал пробел: подмена сравнения на `round(lag, 3) > limit_hours` оставляла
    ВСЕ тесты этого файла зелёными (`docs/gates/105-verify.md`, deferred 2) — границу не проверял
    никто. Здесь — узкий случай ровно на стыке: лаг на 1 секунду больше суток.
    `round(24.000278, 3) == 24.0`, и `24.0 > 24.0` ложно — при сравнении по округлённому значению эта
    пара НЕ попала бы в `over_limit`. При сравнении по сырому значению (как в коде,
    `src/capture/readiness.py::propagation_lag_report`) `24.000278... > 24.0` истинно — попадает.
    """
    oldest = (_DUE_BY - timedelta(hours=24, seconds=1)).isoformat()
    pair = {
        "document": "Документы.План",
        "register": "РегистрыНакопления.РазмещениеВПланы.Обороты",
        "arrived": 19,
        "checked": 20,
        "status": "lag",
        "oldest_missing_at": oldest,
    }
    report = propagation_lag_report(_verdict(pair))
    over = report["over_limit"]
    assert isinstance(over, list) and len(over) == 1, (
        "лаг на 1 секунду больше суток обязан попасть в over_limit по сырому значению; "
        f"вышло {over} — похоже, сравнение вернулось к округлённому"
    )
    # Отображаемое `lag_hours` ОКРУГЛЕНО до 3 знаков (24.000278 → 24.0) — это ожидаемо и не спорится;
    # содержательна именно принадлежность к over_limit при отображаемом значении РОВНО на пороге.
    assert over[0]["lag_hours"] == 24.0


def test_the_boundary_is_strict_lag_exactly_at_the_limit_stays_out() -> None:
    """Просрочка РОВНО на пороге (24 ч) остаётся ВНЕ `over_limit` — сравнение строгое (окно 107, `REQ-3`).

    До сих пор строгость сравнения (`lag > limit_hours`, а не `lag >= limit_hours`,
    `src/capture/readiness.py:473`) не проверял ни один тест: мутант `>=` вместо `>` давал
    **650 passed** (`docs/gates/106-review.md`, deferred 2). Здесь — узкий вход ровно на стыке, без
    "запаса" в секунду, который использует соседний `test_the_boundary_uses_the_raw_lag_...`.
    """
    oldest = (_DUE_BY - timedelta(hours=24)).isoformat()
    pair = {
        "document": "Документы.План",
        "register": "РегистрыНакопления.РазмещениеВПланы.Обороты",
        "arrived": 19,
        "checked": 20,
        "status": "lag",
        "oldest_missing_at": oldest,
    }
    report = propagation_lag_report(_verdict(pair))
    assert report["over_limit"] == [], (
        "просрочка ровно на пороге попала в over_limit — граница обязана быть строгой (>), а не >="
    )
    pairs = report["pairs"]
    assert isinstance(pairs, list) and len(pairs) == 1, "пара обязана быть раскрыта, даже не перейдя порог"
    assert pairs[0]["lag_hours"] == 24.0


def test_timeliness_detail_names_the_actually_overdue_pairs() -> None:
    """`detail` не утверждает «всё доехало», когда `pairs` непусты (окно 107, `REQ-4`).

    Мутант `overdue = []` (`src/capture/readiness.py:369`) не ловился ничем — **650 passed**
    (`docs/gates/106-review.md`, deferred 3): текст детали не сверялся ни с чем, хотя `facts` при этом
    были верны. Здесь утверждение о ТЕКСТЕ привязано к тому, есть ли реально недоехавшая пара.
    """
    from src.capture.readiness import timeliness_result
    from src.db.freshness import TimelinessProbe
    from src.models.freshness import PropagationResult

    overdue_probe = TimelinessProbe(
        due_by=_DUE_BY,
        results=(
            PropagationResult(
                document="Документы.План",
                register="РегистрыНакопления.РазмещениеВПланы.Обороты",
                documents_checked=20,
                documents_with_movements=19,
                oldest_missing=datetime(2026, 9, 4, 10, 12, 35),
            ),
        ),
    )
    overdue_check = timeliness_result(overdue_probe)
    assert "просрочка сверх срока есть" in overdue_check.detail, (
        f"пара реально не доехала, но detail этого не говорит: {overdue_check.detail!r}"
    )
    assert "Документы.План → РегистрыНакопления.РазмещениеВПланы.Обороты: 19/20" in overdue_check.detail, (
        f"detail не называет КОНКРЕТНУЮ недоехавшую пару и её числа: {overdue_check.detail!r}"
    )
    assert "всё, что обязано было доехать, доехало" not in overdue_check.detail

    all_arrived_probe = TimelinessProbe(
        due_by=_DUE_BY,
        results=(
            PropagationResult(
                document="Документы.План",
                register="РегистрыНакопления.РазмещениеВПланы.Обороты",
                documents_checked=20,
                documents_with_movements=20,
                oldest_missing=None,
            ),
        ),
    )
    all_arrived_check = timeliness_result(all_arrived_probe)
    assert "всё, что обязано было доехать, доехало" in all_arrived_check.detail
    assert "просрочка сверх срока есть" not in all_arrived_check.detail


# --- REQ-6: сигнал живёт в паспорте УСПЕШНОГО прогона, на уже снятых полях -------------------------

def _meta(readiness: ReadinessVerdict) -> CaptureMeta:
    return CaptureMeta(
        as_of=_DUE_BY,
        grain="summary",
        as_of_source="max_watermark",
        status="accepted",
        row_count=1,
        fingerprint="0" * 64,
        sources=(),
        checksums={"ФактПлан": Checksum(1, Decimal(1), Decimal("2.5"))},
        readiness=readiness,
        created_at=_DUE_BY,
        created_by="test",
        tool_version="2.5.0",
    )


def test_the_passport_of_a_successful_run_carries_the_signal() -> None:
    """`REQ-6`: паспорт принятой версии несёт `propagation_lag` в машиночитаемой форме.

    Зонд: убрать ключ из `capture_passport` — тест краснеет. Именно этого зонда и не существовало,
    пока паспорт был замыканием внутри команды CLI: единственным способом «проверить» наблюдаемость
    был прогон к живой BI глазами.
    """
    passport = capture_passport(_meta(_verdict(_LAGGING)), published=None)
    assert passport["status"] == "accepted", "предмет — паспорт УСПЕШНОГО прогона"
    assert passport["readiness"] == "passed", "частичный лаг версию не отменяет (владелец, 2026-08-25)"
    lag = passport["propagation_lag"]
    assert isinstance(lag, dict), "сигнал обязан быть машиночитаемым, а не строкой в логе"
    assert lag["limit_hours"] == PROPAGATION_LAG_LIMIT_HOURS
    assert isinstance(lag["over_limit"], list) and len(lag["over_limit"]) == 1


def test_the_signal_reads_the_facts_that_the_real_check_produces() -> None:
    """Потребитель и производитель `facts` связаны не литералами теста, а самой проверкой доезда.

    Остальные тесты этого файла собирают `facts` руками, теми же строковыми ключами, что и
    `timeliness_result`. Такая пара согласована с собой и молча выключилась бы при переименовании
    поля: тест остался бы зелёным на своих литералах, а сигнал перестал бы находить
    `oldest_missing_at` (или `due_by`) в настоящем вердикте. Здесь `CheckResult` строится **самим**
    `timeliness_result` из `TimelinessProbe`, то есть проверяется настоящий контракт двух сторон
    (найдено гейтом `review` окна 105, круг 1; после круга 1 окна 106 производитель — проба
    СВОЕВРЕМЕННОСТИ, а не блокирующая проба живости).
    """
    from src.capture.readiness import timeliness_result
    from src.db.freshness import TimelinessProbe
    from src.models.freshness import PropagationResult

    check = timeliness_result(
        TimelinessProbe(
            due_by=_DUE_BY,
            results=(
                PropagationResult(
                    document="Документы.План",
                    register="РегистрыНакопления.РазмещениеВПланы.Обороты",
                    documents_checked=20,
                    documents_with_movements=19,
                    oldest_missing=datetime(2026, 9, 4, 10, 12, 35),
                ),
            ),
        )
    )
    assert check.status == "passed", "своевременность не блокирует по построению (решение круга 1)"
    verdict = ReadinessVerdict(
        stability=CheckResult("stability", "passed", "две одинаковые пробы подряд"),
        propagation=CheckResult("propagation", "passed", "движения доехали", facts={"pairs": []}),
        thresholds=CheckResult("thresholds", "passed", "as_of в пределах порогов"),
        decided_at=_DUE_BY,
        timeliness=check,
    )
    report = propagation_lag_report(verdict)
    assert report["pairs_checked"] == 1, "сигнал не нашёл пар в НАСТОЯЩИХ facts пробы своевременности"
    assert report["due_by"] == _DUE_BY.isoformat(), "срок взят не из facts пробы — второе измерение"
    over = report["over_limit"]
    assert isinstance(over, list) and len(over) == 1
    # Просрочка сверх срока: 2026-09-07 08:30 − 2026-09-04 10:12:35 = 70 ч 17 мин 25 с.
    assert over[0]["lag_hours"] == pytest.approx(70.29, abs=0.01)


def test_a_missing_facts_payload_is_not_read_as_everything_arrived() -> None:
    """`pairs_checked = 0` отличает «поля пропали» от «всё доехало» — тихого зелёного нет.

    Без этого различия переименование ключа в `facts` выключило бы сигнал молча: `over_limit` стал
    бы пустым, и паспорт читался бы как «отставания нет». Это тот же класс, который у оракула массы
    назван честно (`MassOracleResult.checked`).
    """
    blind = ReadinessVerdict(
        stability=CheckResult("stability", "passed", "две одинаковые пробы подряд"),
        propagation=CheckResult("propagation", "passed", "движения доехали", facts={}),
        thresholds=CheckResult("thresholds", "passed", "as_of в пределах порогов"),
        decided_at=_DUE_BY,
        timeliness=CheckResult(
            "timeliness", "passed", "поля переименованы", facts={"due_by": _DUE_BY.isoformat()}
        ),
    )
    assert propagation_lag_report(blind)["pairs_checked"] == 0
    assert propagation_lag_report(_verdict(_ARRIVED))["pairs_checked"] == 1


def test_a_missing_timeliness_probe_is_not_read_as_everything_arrived() -> None:
    """Проба своевременности не выполнялась (`timeliness is None`) — сигнал ВЫКЛЮЧЕН, и это видно.

    Третье состояние того же класса, что `pairs_checked = 0`: «пробы не было» обязано отличаться от
    «всё доехало». Иначе снятие пробы из `check_readiness` прошло бы молча, а паспорт читался бы как
    подтверждение своевременности.
    """
    without = ReadinessVerdict(
        stability=CheckResult("stability", "passed", "две одинаковые пробы подряд"),
        propagation=CheckResult("propagation", "passed", "движения доехали", facts={"pairs": []}),
        thresholds=CheckResult("thresholds", "passed", "as_of в пределах порогов"),
        decided_at=_DUE_BY,
    )
    report = propagation_lag_report(without)
    assert report["pairs_checked"] == 0, "сигнал обязан сказать «выключен», а не «всё доехало»"
    assert report["due_by"] is None, "срока нет — его нельзя выдумывать"
    assert report["pairs"] == [] and report["over_limit"] == []


def test_the_signal_reads_already_measured_facts_and_does_not_measure_again() -> None:
    """Второго измерения нет: сигнал считается из `facts`, без соединения с БД.

    Проверяется прямым способом — функция вызывается вообще без `pyodbc`: если бы она измеряла лаг
    сама, ей потребовалось бы соединение, и такой вызов был бы невозможен. Второе измерение той же
    величины разошлось бы с первым молча — тот же довод, по которому коды инвариантов берутся из
    `exc.codes`, а не разбором текста сообщения.
    """
    verdict = _verdict(_LAGGING)
    report = propagation_lag_report(verdict)
    assert verdict.timeliness is not None
    facts_pairs = verdict.timeliness.facts["pairs"]
    assert isinstance(facts_pairs, list)
    assert report["pairs"][0]["oldest_missing_at"] == facts_pairs[0]["oldest_missing_at"]  # type: ignore[index]
    # И срок тоже взят из facts, а не пересчитан: второе измерение той же величины разошлось бы молча.
    assert report["due_by"] == verdict.timeliness.facts["due_by"]


def test_the_rejection_summary_stays_out_of_the_lag_branch() -> None:
    """Ветви отказа 17 и 18 не слиты: сводка отказа по-прежнему знает только коды инвариантов.

    Слияние потребовало бы одного кода возврата на два разных смысла — «попробуй позже» и «состав
    недопустим», — и в объём окна 105 оно не входит. Тест стоит здесь, чтобы это решение было видно
    там же, где живёт новый сигнал.
    """
    from src.capture.validate import CaptureValidationError, Violation, rejection_summary

    exc = CaptureValidationError("отклонён", (Violation("INV-9", "период не разрешился"),))
    summary = rejection_summary(exc)
    assert summary["exit_code"] == 18
    assert summary["violated_invariants"] == ["INV-9"]
    assert "propagation_lag" not in summary, (
        "лаг доезда просочился в сводку отказа: это другая ветвь (код 17), и её слияние с 18 — "
        "отдельный предмет со своим гейтом"
    )
