"""Три проверки завершённости синхронизации BI — FR-001, FR-002, SC-003.

Проба стабильности проверяется на подставном соединении: реальное ожидание 45 минут сделало бы
проверку исчерпания дедлайна невыполнимой, а без неё главный сценарий («батч так и не закончился»)
остался бы непокрытым.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from src.capture.model import CheckResult
from src.capture.readiness import (
    PROBE_WINDOW_HOURS,
    Probe,
    _stability_tables,
    propagation_result,
    stability_probe,
    take_probe,
    threshold_result,
    verdict,
)
from src.config.settings import CaptureProbeSettings, load_as_of_thresholds
from src.config.source_registry import (
    BY_NAME,
    TABLE_REQUEST_BALANCES_TOTALS,
    non_rollbackable_tables,
)
from src.models.freshness import AsOfDecision, PropagationResult, SourceFreshness, SourceGap

#: Столбец проб в моках — таблица as_of-ядра (окно 138): проба стабильности опрашивает только
#: не-откатываемые, поэтому и мокнутая проба обязана жить на такой же таблице.
TABLE = BY_NAME[TABLE_REQUEST_BALANCES_TOTALS]
NOW = datetime(2026, 8, 14, 9, 0, 0)


class FakeConnection:
    """Соединение, отдающее заранее заданную последовательность состояний источника."""

    def __init__(self, states: list[tuple[datetime | None, int]]) -> None:
        self.states = states
        self.calls = 0

    def next_state(self) -> tuple[datetime | None, int]:
        state = self.states[min(self.calls, len(self.states) - 1)]
        self.calls += 1
        return state


@pytest.fixture
def patched_probe(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Подменяет обращение к БД: `take_probe` берёт состояние из последовательности."""

    def _install(conn: FakeConnection) -> None:
        def fake_take_probe(
            _conn: Any, _tables: Any = None, _window_start: Any = None
        ) -> Probe:
            vintage, rows = conn.next_state()
            return Probe(
                taken_at=NOW,
                vintages={TABLE.name: vintage},
                row_counts={TABLE.name: rows},
            )

        monkeypatch.setattr("src.capture.readiness.take_probe", fake_take_probe)
        # Граница окна берётся с сервера; на подставном соединении её надо подменить — сама по себе она
        # проверяется отдельным тестом ниже.
        monkeypatch.setattr(
            "src.capture.readiness._window_start", lambda _conn: NOW - timedelta(hours=24)
        )

    return _install


def _settings(attempts: int = 3, deadline_minutes: float = 45.0) -> CaptureProbeSettings:
    return CaptureProbeSettings(
        interval_seconds=0.001, attempts=attempts, deadline_minutes=deadline_minutes
    )


# --- Проба стабильности ----------------------------------------------------------------------------

def test_two_identical_probes_pass(patched_probe: Any) -> None:
    conn = FakeConnection([(NOW, 100), (NOW, 100)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "passed"
    assert result.facts["probes_taken"] == 2


def test_changing_vintage_means_the_batch_is_still_running(patched_probe: Any) -> None:
    conn = FakeConnection([(NOW, 100), (datetime(2026, 8, 14, 9, 1), 100)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(attempts=2), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert "свежесть" in str(result.facts["changed_tables"])


def test_changing_row_count_alone_is_enough_to_fail(patched_probe: Any) -> None:
    """Ключевой сценарий: метка перестала расти, а строки той же меткой ещё дописываются.

    Замер: 8 377 строк `.Обороты` лежат ровно на одном значении `AdmInserted`. Проба по одной свежести
    объявила бы батч законченным в середине — именно поэтому счётчики входят в пробу.
    """
    conn = FakeConnection([(NOW, 100), (NOW, 108)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(attempts=2), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert "число строк" in str(result.facts["changed_tables"])


def test_attempts_are_exhausted_without_stabilization(patched_probe: Any) -> None:
    conn = FakeConnection([(NOW, 100), (NOW, 101), (NOW, 102), (NOW, 103)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(attempts=3), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert result.facts["reason"] == "attempts"


def test_deadline_stops_waiting(patched_probe: Any) -> None:
    """Дедлайн обязан прерывать ожидание, даже если попытки ещё остались."""
    conn = FakeConnection([(NOW, 100), (NOW, 101), (NOW, 102)])
    patched_probe(conn)
    settings = CaptureProbeSettings(
        interval_seconds=3600.0, attempts=10, deadline_minutes=1.0
    )
    result = stability_probe(conn, settings, sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert result.facts["reason"] == "deadline"


def test_probe_reports_success_facts(patched_probe: Any) -> None:
    """Успешная проверка тоже сохраняется: «не проводилась» и «прошла» обязаны различаться."""
    conn = FakeConnection([(NOW, 100), (NOW, 100)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.facts["first_probe_at"] == NOW.isoformat()
    assert result.facts["changed_tables"] == []


# --- Доезд движений --------------------------------------------------------------------------------

def test_propagation_all_ok_passes() -> None:
    results = (PropagationResult("Документы.Заявка", "РН.ОстаткиЗаявок", 20, 20),)
    assert propagation_result(results).status == "passed"


def test_propagation_partial_lag_is_disclosed_not_blocking() -> None:
    """Частичный лаг раскрывается, но не отменяет версию.

    У пары `УстановкаМестаХранения → Резервирование` лаг измерен многократно (9/20 и 2026-08-04, и
    2026-08-14) и открыт у владельца BI (протокол приёмки, пункт 5). Требование «20 из 20» означало
    бы, что захват не состоится никогда — по причине, не связанной с качеством сегодняшних данных.
    """
    results = (PropagationResult("Документы.УстановкаМестаХранения", "РН.Резервирование", 20, 9),)
    result = propagation_result(results)
    assert result.status == "passed"
    assert "9/20" in result.detail, "лаг обязан быть назван, а не проглочен"


def test_propagation_full_stall_blocks_the_capture() -> None:
    """Ноль доехавших — ровно тот отказ, ради которого проверка вводилась (правило 9)."""
    results = (PropagationResult("Документы.План", "РН.РазмещениеВПланы.Обороты", 20, 0),)
    assert propagation_result(results).status == "failed"


def test_propagation_empty_probe_does_not_block() -> None:
    """«Свежих документов не нашлось» — не отказ (окно 106, `REQ-3`).

    **Обоснование переписано (окно 107, deferred 5 `docs/gates/106-review.md`): прежняя редакция
    опровергнута волной.** Она объясняла пустоту через окно «уже обязаны были доехать»
    (`propagation_due_by`) — но эта проверка (`propagation_result`) кормится пробой ЖИВОСТИ
    (`propagation_check`), у которой такого окна нет вовсе: население — передний край загрузки, без
    нижней границы. На живой таблице документов `documents_checked == 0` практически недостижимо
    (замер `docs/gates/106-review.md`, should_fix 1: от 140 116 до 2 140 376 подходящих строк по
    каждой из четырёх таблиц) — эта ветка сегодня КАНАРЕЙКА нерабочего состояния пробы
    (переименованная колонка, сменившийся `Проведен`, промах отсечки), а не рабочий режим низкой
    частоты документов. Ветвление при этом не блокирует захват по такому входу: «нечего проверять» —
    не то же самое, что «загрузка встала», и объявлять отказом факт, к доезду отношения не имеющий,
    значило бы останавливать конвейер по причине, к доезду не относящейся. **Раньше этот же вход
    считался отказом** — фикс намеренный (было `assert ... == "failed"`), а не ослабление: пустота не
    растворяется в «всё доехало», она видна в `status == "no_data"` и в тексте детали, и уходит в
    `logger.warning`, а не в `info`, — именно потому, что на практике это сигнал поломки, а не норма.
    """
    results = (PropagationResult("Документы.План", "РН.ОстаткиПланов.Итоги", 0, 0),)
    result = propagation_result(results)
    assert result.status == "passed", "пустая проба не подтверждает и не опровергает доезд — не отказ"
    assert result.facts["pairs"][0]["status"] == "no_data", "пустота обязана остаться видна в фактах"  # type: ignore[index]
    assert "пуст" in result.detail, "пустота обязана быть названа в detail, а не проглочена"


def test_propagation_zero_arrived_out_of_checked_still_blocks() -> None:
    """Пустая проба (окно 106) не должна маскировать НАСТОЯЩИЙ ноль доехавших из проверенных.

    Отличает `documents_checked == 0` (нечего проверять) от `documents_checked > 0, arrived == 0`
    (проверили и ничего не доехало) — второе обязано остаться отказом.
    """
    results = (PropagationResult("Документы.План", "РН.РазмещениеВПланы.Обороты", 20, 0),)
    result = propagation_result(results)
    assert result.status == "failed", "ноль доехавших ИЗ ПРОВЕРЕННЫХ — ровно тот отказ, ради которого проверка введена"


def test_propagation_without_pairs_fails() -> None:
    assert propagation_result(()).status == "failed"


# --- Пороги свежести -------------------------------------------------------------------------------

def _decision(
    warnings: tuple[str, ...] = (),
    as_of: datetime | None = NOW,
    measured_at: datetime = NOW,
) -> AsOfDecision:
    freshness = (
        SourceFreshness(table=TABLE.name, kind="fact", vintage=NOW, measured_at=measured_at),
    )
    return AsOfDecision(
        policy="strict",
        as_of=as_of,
        source="max_non_rollbackable",
        measured_at=measured_at,
        freshness=freshness,
        limiting_tables=(TABLE.name,),
        warnings=warnings,
        residual_gaps=(SourceGap(TABLE.name, "snapshot", 7),),
    )


def test_thresholds_pass_without_warnings() -> None:
    result = threshold_result(_decision(), load_as_of_thresholds(24, 12))
    assert result.status == "passed"
    assert result.facts["max_gap_seconds"] == 7


def test_staleness_warning_blocks_the_capture() -> None:
    """Версия, собранная на устаревших данных, объявляла бы момент, которому не соответствует."""
    result = threshold_result(_decision(measured_at=datetime(2026, 8, 15, 0, 0)), load_as_of_thresholds(24, 12))
    assert result.status == "failed"


def test_residual_gap_warning_does_not_block() -> None:
    """Остаточный разрыв неустраним по принципу IX: его измеряют и печатают, а не считают отказом.

    Замер 2026-08-14: 3 отставших источника, максимум 13 мин 43 с. Блокируй он захват — версия не
    собралась бы ни в один наблюдавшийся день.
    """
    warning = "ОСТАТОЧНАЯ НЕСОГЛАСОВАННОСТЬ: источников, отставших от as_of — 3, максимум 13 мин 43 с"
    result = threshold_result(_decision(warnings=(warning,)), load_as_of_thresholds(24, 12))
    assert result.status == "passed"
    assert result.facts["warnings"] == [warning], "разрыв обязан остаться в метаданных"


def test_missing_as_of_blocks_the_capture() -> None:
    assert threshold_result(_decision(as_of=None), load_as_of_thresholds(24, 12)).status == "failed"


# --- Вердикт ---------------------------------------------------------------------------------------

def _check(status: str) -> CheckResult:
    return CheckResult(name="x", status=status, detail="")  # type: ignore[arg-type]


def test_verdict_requires_all_three() -> None:
    assert verdict(_check("passed"), _check("passed"), _check("passed"), NOW).overall == "passed"
    assert verdict(_check("failed"), _check("passed"), _check("passed"), NOW).overall == "failed"
    assert verdict(_check("passed"), _check("failed"), _check("passed"), NOW).overall == "failed"
    assert verdict(_check("passed"), _check("passed"), _check("failed"), NOW).overall == "failed"


def test_timeliness_can_never_block_the_capture() -> None:
    """Проба своевременности — раскрытие, а не гейт (решение по кругу 1 окна 106).

    Право остановить прогон осталось только у трёх проверок. Зонд: внести `timeliness` в
    `ReadinessVerdict.checks` — краснеет здесь. Проверяется на `failed`, потому что именно этот вход
    отличает «не входит в вердикт» от «входит, но сегодня зелёная»: на `passed` тест прошёл бы и в
    том случае, если бы проба блокировала.
    """
    result = verdict(
        _check("passed"), _check("passed"), _check("passed"), NOW,
        timeliness=CheckResult("timeliness", "failed", "просрочка сверх допуска"),  # type: ignore[arg-type]
    )
    assert result.overall == "passed", (
        "своевременность попала в блокирующий вердикт — это ровно тот ложный отказ на здоровых "
        "данных, из-за которого круг 1 окна 106 дал FAIL"
    )
    assert len(result.checks) == 3, "в блокирующем вердикте обязаны быть ровно три проверки"
    assert result.failures == (), "своевременность не может быть причиной отказа"
    assert result.timeliness is not None, "но сама проба обязана сохраниться в аудите"


def test_verdict_lists_only_failures() -> None:
    result = verdict(_check("failed"), _check("passed"), _check("failed"), NOW)
    assert len(result.failures) == 2
    assert len(result.checks) == 3, "успешные проверки тоже сохраняются в аудите"


# --- Неподвижность окна наблюдения (находка code-review) -------------------------------------------

def test_probe_window_is_fixed_for_the_whole_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Граница окна вычисляется ОДИН раз и передаётся в обе пробы одним значением.

    Подвижная граница (`DATEADD(hour, -24, SYSDATETIME())` в каждом запросе) уменьшала бы счётчики сама
    собой: строки вчерашнего батча выпадали бы из окна между пробами. А поскольку вчерашний батч шёл в
    те же часы, что и сегодняшняя проба, выпадение приходилось бы ровно на окно наблюдения — захват
    отклонялся бы каждый день с «батч не стабилизировался».
    """
    seen: list[Any] = []

    def fake_take_probe(_conn: Any, _tables: Any = None, window_start: Any = None) -> Probe:
        seen.append(window_start)
        return Probe(taken_at=NOW, vintages={TABLE.name: NOW}, row_counts={TABLE.name: 100})

    monkeypatch.setattr("src.capture.readiness.take_probe", fake_take_probe)
    monkeypatch.setattr(
        "src.capture.readiness._window_start", lambda _conn: NOW - timedelta(hours=24)
    )
    stability_probe(object(), _settings(), sleep=lambda _s: None)  # type: ignore[arg-type]

    assert len(seen) == 2, "должно быть ровно две пробы"
    assert seen[0] == seen[1] is not None, "обе пробы обязаны смотреть в одно и то же окно"


class _ProbeRow:
    """Строка ответа пробы: `MAX(AdmInserted)` и число строк в окне."""

    def __init__(self, vintage: datetime, rows_recent: int) -> None:
        self.vintage = vintage
        self.rows_recent = rows_recent


def test_take_probe_uses_the_window_boundary_it_was_given(monkeypatch: pytest.MonkeyPatch) -> None:
    """Граница окна доезжает до SQL **параметром**, одна и та же в обеих пробах.

    Тест выше подменяет и `_window_start`, и сам `take_probe`, поэтому проверяет договорённость между
    двумя моками, а не код: обе мутации проходили зелёными — (A1) `take_probe` игнорирует переданный
    `window_start` и считает границу сам, (A3) граница считается в SQL как
    `DATEADD(hour, -24, SYSDATETIME())`. Обе возвращают ровно тот дефект, ради которого параметр
    вводился: подвижная граница уменьшает счётчики сама собой, и захват отклоняется каждый день.

    Поэтому здесь работает **настоящий** `take_probe`, а подставлены только выходы за границу модуля —
    `fetch_all`, `server_now`, `soft_delete_tables`. Часы **идут**: если бы граница считалась заново,
    пробы получили бы разные значения, и это видно (конституция 1.5.0, принцип X).
    """
    queries: list[tuple[str, tuple[object, ...]]] = []
    ticks = iter(NOW + timedelta(minutes=i) for i in range(10))

    def fake_fetch_all(_conn: Any, query: str, params: tuple[object, ...] = ()) -> list[Any]:
        queries.append((query, params))
        return [_ProbeRow(NOW, 100)]

    monkeypatch.setattr("src.capture.readiness.fetch_all", fake_fetch_all)
    monkeypatch.setattr("src.capture.readiness.server_now", lambda _conn: next(ticks))
    monkeypatch.setattr("src.capture.readiness.soft_delete_tables", lambda _conn: frozenset())

    result = stability_probe(
        object(), _settings(), sleep=lambda _s: None, tables=(TABLE,)  # type: ignore[arg-type]
    )
    assert result.status == "passed"

    assert len(queries) == 2, f"ожидались две пробы по одной таблице, а было {len(queries)}"
    starts = [params[0] for _, params in queries]
    assert starts[0] == starts[1], (
        f"пробы посмотрели в разные окна ({starts[0]} и {starts[1]}) — граница пересчитывается "
        "внутри пробы, а не передаётся; счётчики уменьшались бы сами собой"
    )
    assert starts[0] == NOW - timedelta(hours=PROBE_WINDOW_HOURS), (
        "граница обязана быть посчитана от серверного «сейчас» ПЕРВОГО обращения, а не от более "
        "позднего момента"
    )

    for query, params in queries:
        assert "SYSDATETIME" not in query.upper(), (
            "граница окна вычисляется внутри запроса — значит, она подвижна между пробами: "
            f"{query}"
        )
        assert "AdmInserted >= ?" in query, "окно обязано задаваться параметром запроса"
        assert isinstance(params[0], datetime), "в запрос уходит момент, а не выражение сервера"


def test_take_probe_axis_follows_source_class(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ось пробы выбирает КЛАСС источника (FR-032w, окно 137): upsert-агрегат — касание, снимок — вставка.

    `ТоварыНаСкладах2.Итоги` — upsert-агрегат: строки переписываются на месте, `AdmInserted` навсегда
    стоит на перевыгрузке 14.10, при этом касание живое (10.11 04:27). Проба по вставке никогда не
    увидела бы «батч пришёл», хотя `as_of` этой же таблицы идёт по `watermark = last_touch or
    vintage` — ожидание обязано мерять той же осью, что и `as_of`. Снимок (single-vintage) остаётся
    на вставке: у всей таблицы одна метка `AdmInserted`, вставка и есть момент снимка.
    """
    # Классификация — боевая, из реестра: если реестр переклассифицирует источник, тест упадёт
    # здесь, а не будет зелёным, меряя собственную литеральную классификацию.
    upsert = BY_NAME["РегистрыНакопления.ТоварыНаСкладах2.Итоги"]
    snap = BY_NAME[TABLE_REQUEST_BALANCES_TOTALS]
    assert upsert.load_mode == "upsert_aggregate" and snap.load_mode == "snapshot", (
        "реестр переклассифицировал источник — ось пробы (take_probe) и этот тест разъехались"
    )
    day_start = datetime(2026, 11, 10)
    touch_today = datetime(2026, 11, 10, 4, 27, 35)
    queries: list[str] = []

    def fake_fetch_all(_conn: Any, query: str, params: tuple[object, ...] = ()) -> list[Any]:
        queries.append(query)
        # Ответ БД для заданного состояния: касание upsert-агрегата сегодня (вставка — давно);
        # у снимка со вчерашним vintage фильтр оси вставки пуст — MAX = NULL.
        vintage = touch_today if "COALESCE" in query else None
        return [_ProbeRow(vintage, 418_325 if "COALESCE" in query else 0)]

    monkeypatch.setattr("src.capture.readiness.fetch_all", fake_fetch_all)
    monkeypatch.setattr("src.capture.readiness.server_now", lambda _conn: NOW)
    monkeypatch.setattr("src.capture.readiness.soft_delete_tables", lambda _conn: frozenset())

    result = take_probe(object(), (upsert, snap), day_start)  # type: ignore[arg-type]

    assert result.vintages[upsert.name] == touch_today, (
        "живое касание не видно пробе — upsert-агрегат со вставкой времён перевыгрузки "
        "остался бы pending навсегда"
    )
    assert result.vintages[snap.name] is None, "снимок со вчерашним vintage обязан ждать"
    by_name = dict(zip((upsert.name, snap.name), queries))
    assert "COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted) >= ?" in by_name[upsert.name]
    assert "AdmInserted >= ?" in by_name[snap.name]


def test_probe_window_covers_yesterdays_batch() -> None:
    """Размер окна — содержательное решение, а не константа удобства (принцип X: «сдвинутый момент»).

    Окно обязано перекрывать вчерашний батч: его часы пересекаются с окном сегодняшней пробы (исторические 08:17…09:02, норма
    после сдвига 11.11 — ~06:00). Окно короче суток отсекало бы его строки, счётчик падал бы сам собой, и
    захват объявлял бы «батч не стабилизировался» по причине, к данным отношения не имеющей. Проверка
    выше сравнивает границу с этой же константой и потому её изменение не заметила бы.
    """
    assert PROBE_WINDOW_HOURS == 24, (
        "размер окна наблюдения меняется только вместе с обоснованием: оно обязано перекрывать "
        "вчерашний батч при любом времени его закрытия"
    )


# --- Днёвная проба: as_of-ядро, а не все фактовые (окно 138, решение владельца 11.11) -------------


class _DaytimeBI:
    """Фейковая BI днём: инкрементальные документы пишутся постоянно, as_of-ядро — тихо.

    Осознанно отвечает ЛЮБОЙ таблице, а не только опрашиваемым: до окна 138 проба ходила по всем
    фактовым таблицам, и именно по инкрементальным (Реализации, Продажи, УстановкиМест) она видела
    вечное движение. Откатись правка к старому набору — класс снова начнёт отдавать меняющиеся
    ответы дефолтному набору пробы, и тест ниже покраснеет (мутационная чувствительность).
    """

    def __init__(self, core_changes: bool = False) -> None:
        self.core_changes = core_changes
        self.core = {t.name for t in non_rollbackable_tables()}
        self.calls: dict[str, int] = {}

    def fetch_all(
        self, _conn: Any, query: str, _params: tuple[object, ...] = ()
    ) -> list[Any]:
        name = query.split("[", 1)[1].split("]", 1)[0]
        n = self.calls.get(name, 0) + 1
        self.calls[name] = n
        if name in self.core:
            rows = 418_325 + n if self.core_changes else 418_325
            return [_ProbeRow(NOW, rows)]
        # Инкрементальные документы: пишутся постоянно, каждая проба видит новые строки и метки.
        return [_ProbeRow(NOW + timedelta(minutes=n), 100 + n)]


def _install_daytime(monkeypatch: pytest.MonkeyPatch, db: _DaytimeBI) -> None:
    """Подменить только выходы за границу модуля: `fetch_all`, `soft_delete_tables`, `server_now`.

    Сам `take_probe` и `stability_probe` — НАСТОЯЩИЕ: проверяется дефолтный набор таблиц пробы,
    который моком `take_probe` (как в `patched_probe`) не проверяется вовсе.
    """
    monkeypatch.setattr("src.capture.readiness.fetch_all", db.fetch_all)
    monkeypatch.setattr("src.capture.readiness.soft_delete_tables", lambda _conn: frozenset())
    ticks = iter(NOW + timedelta(minutes=i) for i in range(50))
    monkeypatch.setattr("src.capture.readiness.server_now", lambda _conn: next(ticks))


def test_daytime_incremental_traffic_does_not_block_the_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """День: инкрементальные меняются между пробами, не-откатываемые тихи → стабильность ПРОЙДЕНА.

    До окна 138 это был отказ: дефолтный набор пробы — все 22 фактовые, и днёвная запись документов
    (Реализации, Продажи, УстановкиМест — затишья по ним не бывает никогда) держала его в вечном
    движении. Но строки инкрементальных с метками ПОСЛЕ `as_of` режутся cutoff'ом и в срез не
    входят: на срез они не влияют (поезд 11.11, решение владельца — снять дневной запрет).
    """
    db = _DaytimeBI()
    _install_daytime(monkeypatch, db)
    # tables НЕ передаётся: проверяется именно ДЕФОЛТНЫЙ набор пробы, как зовёт её `check_readiness`.
    result = stability_probe(object(), _settings(), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "passed", (
        f"днёвный трафик инкрементальных документов не должен блокировать стабильность: {result.detail}"
    )
    assert set(db.calls) <= db.core, (
        "проба опросила таблицы вне as_of-ядра — днёвная запись документов снова блокирует захват"
    )


def test_non_rollbackable_change_between_probes_blocks_the_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Не-откатываемая меняется между пробами → стабильность НЕ пройдена.

    Ядро смысла гейта: не-откатываемые (снимки + upsert-агрегаты) закрывают срез — `as_of` = MAX их
    watermark'ов. Их движение между пробами значит, что ночной батч ещё пишет и срез НЕ закрыт:
    захват обязан ждать. Сужение набора (окно 138) не имеет права ослабить эту защиту.
    """
    db = _DaytimeBI(core_changes=True)
    _install_daytime(monkeypatch, db)
    result = stability_probe(object(), _settings(attempts=2), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert "число строк" in str(result.facts["changed_tables"])


def test_stability_probe_defaults_to_the_as_of_core() -> None:
    """Дефолтный набор пробы — `non_rollbackable_tables()`: ровно то, что задаёт `as_of` (FR-032).

    Тот же список, что у `wait_for_batch_arrival` (окно 137): симметрия «ждали приход — тем же
    ядром мерили тишину». Мок-тесты выше эту связку не видят — здесь она проверена напрямую.
    """
    assert _stability_tables() == non_rollbackable_tables()
    assert all(not t.rollbackable for t in _stability_tables()), (
        "в наборе пробы оказалась откатываемая таблица — её днёвное движение снова заблокирует захват"
    )
