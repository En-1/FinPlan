"""Контроль завершённости синхронизации BI: три проверки перед чтением (FR-001, FR-002).

Отвечают на вопрос «**закончился ли ночной батч**», а не «свежие ли данные». Батч плавает —
норма после сдвига 11.11 ~06:00 МСК, исторические наблюдения 08:17 / 08:29 / 08:34 / 09:02, — поэтому
расписание признаком завершённости не является: решение принимают только проверки. Контракт — `specs/004-registr-vyborki/contracts/capture-readiness.md`.

| Проверка | Что спрашивает | Откуда берётся |
|---|---|---|
| проба стабильности | пишет ли загрузчик прямо сейчас в as_of-ядро | новая, здесь |
| доезд движений | не встала ли загрузка на участке | `freshness.propagation_check` (фича 003) |
| пороги свежести | не слишком ли стар источник | `decide_as_of` (фича 003) |

Вердикт блокирующий и целостный: «частично готов» не бывает — захват либо описывает согласованный
момент, либо не публикуется вовсе.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pyodbc

from src.capture.model import CheckResult, ReadinessVerdict
from src.config.settings import AsOfThresholds, CaptureProbeSettings
from src.config.source_registry import SourceTable, non_rollbackable_tables
from src.db.connection import fetch_all
from src.db.cutoff import touch_expression
from src.db.freshness import (
    PROPAGATION_PROBE_WINDOW_HOURS,
    TimelinessProbe,
    server_now,
    snapshot,
    soft_delete_tables,
)
from src.models.freshness import AsOfDecision, PropagationResult

logger = logging.getLogger("finplan")


@dataclass(frozen=True)
class Probe:
    """Снимок состояния источников: свежесть и счётчики строк.

    `vintages[name]` — метка «батч пришёл» по оси, которую выбирает класс источника: вставка у
    снимков и инкрементальных, касание у upsert-агрегатов (`take_probe`) — симметрично оси `as_of`.
    """

    taken_at: datetime
    vintages: dict[str, datetime | None]
    row_counts: dict[str, int]

    def differences(self, other: Probe) -> list[str]:
        """Таблицы, у которых свежесть или число строк изменились между пробами."""
        changed: list[str] = []
        for table in sorted(set(self.vintages) | set(other.vintages)):
            if self.vintages.get(table) != other.vintages.get(table):
                changed.append(f"{table} (свежесть)")
            elif self.row_counts.get(table) != other.row_counts.get(table):
                changed.append(f"{table} (число строк)")
        return changed


def _stability_tables() -> tuple[SourceTable, ...]:
    """Таблицы пробы стабильности — as_of-ядро, а не все фактовые (окно 138, решение владельца 11.11).

    Срез закрывают ТОЛЬКО не-откатываемые таблицы — снимки и upsert-агрегаты: `as_of` = MAX их
    watermark'ов (правило 12, FR-032). Инкрементальные документы (Реализации, Продажи, УстановкиМест)
    пишутся в BI днём постоянно — затишья по ним не бывает никогда, — но их строки несут метки ПОСЛЕ
    `as_of` и отсечкой (cutoff) в срез НЕ входят: на срез они не влияют, и требовать по ним тишину
    значило бы отказывать днёвному захвату по причине, к срезу отношения не имеющей. Ночная
    неполнота при этом остаётся пойманной: меняется само as_of-ядро (эта проба), а недоехавшие
    движения раскрывают propagation-предупреждение и порог своевременности.
    """
    return non_rollbackable_tables()


#: Окно, за которое проба считает строки. Полный `COUNT(*)` по таблицам на 11–43 млн строк не подходит:
#: замер 2026-08-14 получил `deadlock` от параллельно пишущего загрузчика BI (та же причина, по которой
#: свежесть снимается по одной таблице за запрос, а не `UNION ALL`). Оконный счёт и дешевле, и точнее
#: отвечает на вопрос пробы: «дописывает ли загрузчик строки **прямо сейчас**», а не «сколько всего
#: строк в таблице» — последнее меняется и от штатных удалений, к батчу отношения не имеющих.
PROBE_WINDOW_HOURS = 24


def take_probe(
    conn: pyodbc.Connection,
    tables: tuple[SourceTable, ...] | None = None,
    window_start: datetime | None = None,
) -> Probe:
    """Снять пробу: `MAX` по оси класса источника и число строк в окне **после `window_start`**.

    **Счётчики нужны наравне со свежестью.** `MAX(AdmInserted)` перестаёт расти раньше, чем загрузчик
    закончил дописывать строки той же меткой: замерено, что 8 377 строк `.Обороты` лежат ровно на одном
    значении. Проба по одной свежести объявила бы батч законченным в середине.

    **Граница окна обязана быть НЕПОДВИЖНОЙ между пробами** (найдено на code-review). Прежняя редакция
    считала её как `DATEADD(hour, -24, SYSDATETIME())` внутри каждого запроса, то есть заново в каждой
    пробе. За минуту между пробами граница уезжала на минуту, и строки **вчерашнего** батча выпадали из
    окна — счётчик уменьшался сам собой, без единой записи загрузчика. Совпадение было бы фатальным:
    вчерашний батч грузился в часы, пересекающиеся с окном сегодняшней пробы (исторические 08:17…09:02,
    норма после сдвига 11.11 — ~06:00), поэтому выпадение приходилось бы на окно наблюдения. Результат — «батч не стабилизировался» каждый
    день и отказ захвата по причине, которой нет.
    """
    targets = tables if tables is not None else _stability_tables()
    soft_delete = soft_delete_tables(conn)
    start = window_start if window_start is not None else _window_start(conn)
    vintages: dict[str, datetime | None] = {}
    row_counts: dict[str, int] = {}
    for src in targets:
        # Ось пробы выбирает КЛАСС источника из реестра — та же единственная точка правды, что у
        # отсечки и `as_of`. Снимок (single-vintage): ось вставки — у всей таблицы одна метка
        # `AdmInserted`, вставка и есть её момент. UPSERT-агрегат: строки переписываются на месте,
        # `AdmInserted` навсегда стоит на последней полной перевыгрузке (ТоварыНаСкладах2.Итоги:
        # vintage 14.10 при живом касании 10.11, окно 137/FR-032w) — ось КАСАНИЯ, той же формулой,
        # что и `as_of` (`watermark = last_touch or vintage`, src/db/freshness.py). По вставке
        # «батч пришёл» не наступил бы никогда, а проба стабильности не видела бы переписывание
        # на месте — счётчики строк той же оси ловят именно его.
        axis = touch_expression("") if src.load_mode == "upsert_aggregate" else "AdmInserted"
        where = (
            f" WHERE AdmDeleted IS NULL AND {axis} >= ?"
            if src.name in soft_delete
            else f" WHERE {axis} >= ?"
        )
        row = _fetch_with_deadlock_retry(
            conn,
            f"SELECT MAX({axis}) AS vintage, COUNT(*) AS rows_recent "
            f"FROM bigsoft5_bi_storage.dbo.[{src.name}]{where}",
            params=(start,),
        )
        vintages[src.name] = row.vintage
        row_counts[src.name] = int(row.rows_recent or 0)
    return Probe(taken_at=server_now(conn), vintages=vintages, row_counts=row_counts)


def _window_start(conn: pyodbc.Connection) -> datetime:
    """Начало окна наблюдения — по серверному времени, один раз на всю пробу."""
    return server_now(conn) - timedelta(hours=PROBE_WINDOW_HOURS)


#: SQLSTATE взаимоблокировки. Опознаём по нему, а не по подстроке «1205» в тексте: текст зависит от
#: драйвера и локали и контрактом не является — при смене драйвера проверка тихо перестала бы ловить
#: дедлок, и захват начал бы падать вместо повтора (найдено на code-review).
_DEADLOCK_SQLSTATE = "40001"


def _fetch_with_deadlock_retry(
    conn: pyodbc.Connection,
    query: str,
    params: tuple[object, ...] = (),
    attempts: int = 3,
    pause_seconds: float = 2.0,
) -> Any:
    """Выполнить запрос пробы, переигрывая взаимоблокировку.

    Проба читает те же таблицы, в которые прямо сейчас пишет загрузчик BI, поэтому взаимоблокировка
    здесь — штатное явление, а не отказ: SQL Server сам предписывает «rerun the transaction». Ронять
    из-за неё захват значило бы объявлять батч незавершённым по причине, к состоянию данных отношения
    не имеющей.

    Перед повтором делается `rollback()`: жертву дедлока сервер откатывает сам, и продолжать в уже
    несуществующей транзакции нельзя — следующий запрос упал бы уже по другой причине.
    """
    for attempt in range(1, attempts + 1):
        try:
            return fetch_all(conn, query, params)[0]
        except pyodbc.Error as exc:
            sqlstate = exc.args[0] if exc.args else None
            if sqlstate != _DEADLOCK_SQLSTATE or attempt == attempts:
                raise
            logger.info("Проба: взаимоблокировка (попытка %d из %d), повтор", attempt, attempts)
            conn.rollback()
            time.sleep(pause_seconds)
    raise AssertionError("недостижимо: цикл повторов всегда возвращает или поднимает исключение")


def stability_probe(
    conn: pyodbc.Connection,
    settings: CaptureProbeSettings,
    sleep: object = time.sleep,
    tables: tuple[SourceTable, ...] | None = None,
) -> CheckResult:
    """Дождаться двух подряд одинаковых проб — или объявить неуспех.

    `sleep` внедряется параметром, чтобы тест мог проверить логику ожидания без реального простоя:
    иначе единственный способ покрыть исчерпание дедлайна — ждать 45 минут.
    """
    deadline_seconds = settings.deadline_minutes * 60.0
    started = time.monotonic()
    # Граница окна считается ОДИН раз на всю пробу: подвижная граница сама уменьшала бы счётчики
    # между замерами и выдавала «батч ещё пишется» там, где загрузчик уже закончил.
    window_start = _window_start(conn)
    previous = take_probe(conn, tables, window_start)
    attempts = 1
    changed: list[str] = []

    while attempts < settings.attempts:
        elapsed = time.monotonic() - started
        if elapsed + settings.interval_seconds > deadline_seconds:
            return CheckResult(
                name="stability",
                status="failed",
                detail=(
                    f"батч не стабилизировался за {settings.deadline_minutes:g} мин "
                    f"(проб: {attempts}); последними менялись: {', '.join(changed) or 'нет данных'}"
                ),
                facts={"probes_taken": attempts, "changed_tables": changed, "reason": "deadline"},
            )
        sleep(settings.interval_seconds)  # type: ignore[operator]
        current = take_probe(conn, tables, window_start)
        attempts += 1
        changed = previous.differences(current)
        if not changed:
            logger.info("Проба стабильности: батч завершён (проб=%d)", attempts)
            return CheckResult(
                name="stability",
                status="passed",
                detail=f"две одинаковые пробы подряд (всего проб: {attempts})",
                facts={
                    "probes_taken": attempts,
                    "first_probe_at": previous.taken_at.isoformat(),
                    "last_probe_at": current.taken_at.isoformat(),
                    "changed_tables": [],
                },
            )
        logger.info("Проба стабильности: батч ещё пишется, изменилось %d таблиц", len(changed))
        previous = current

    return CheckResult(
        name="stability",
        status="failed",
        detail=(
            f"батч не стабилизировался за {settings.attempts} проб; "
            f"менялись: {', '.join(changed) or 'нет данных'}"
        ),
        facts={"probes_taken": attempts, "changed_tables": changed, "reason": "attempts"},
    )


def propagation_result(results: tuple[PropagationResult, ...]) -> CheckResult:
    """Свести доезд движений в блокирующую проверку (FR-001).

    В фиче 003 доезд был **диагностикой**: печатался, но прогон не останавливал. Для захвата он
    становится блокирующим — версия неизменяема, и «недоехавшие» движения остались бы в ней навсегда.

    ## Что именно блокирует, и почему не «100 % доезда»

    Проверка вводилась ради одного вопроса: `MAX(AdmInserted)` не отличает «новых строк не было» от
    «загрузка встала» (правило 9 `docs/data-freshness.md`). Остановка загрузки выглядит как **ноль
    доехавших** — это и есть блокирующее условие.

    Требовать 100 % нельзя: у пары `УстановкаМестаХраненияСерийНоменклатуры → Резервирование` лаг
    измерен многократно (9/20 на 2026-08-04 и на 2026-08-14) и открыт у владельца BI как отдельный
    вопрос (протокол приёмки, пункт 5). Правило «все 20 из 20» означало бы, что захват не состоится
    **никогда**, — то есть фича, введённая ради воспроизводимости, не работала бы вовсе, а причина
    отказа не имела бы отношения к качеству сегодняшних данных.

    Поэтому: ноль доехавших ИЗ ПРОВЕРЕННЫХ — отказ; частичный лаг — **раскрывается** в метаданных по
    каждой паре и попадает в лог, но версию не отменяет. Ужесточение порога — вопрос конфигурации,
    когда владелец BI закроет пункт 5, а не повод остановить конвейер сейчас.

    ## `no_data` — не то же самое, что «ноль доехавших» (окно 106, `REQ-3`)

    Пустая проба **не блокирует**: при `documents_checked == 0` доезд нечем ни подтвердить, ни
    опровергнуть, а «нечего проверять» и «загрузка встала» — разные утверждения. Смешивать их значило
    бы объявлять отказом факт, к состоянию доезда отношения не имеющий.

    **Насколько это достижимо — сказано честно** (поправка круга 1, `docs/gates/106-review.md`,
    should_fix 1; прежняя редакция этого докстринга утверждала обратное). Окно пробы — **полуось**:
    нижней границы у выборки нет (`freshness._fresh_posted_documents`), поэтому на живой таблице
    документов `documents_checked == 0` практически недостижимо — замер 2026-09-08 дал от 140 116 до
    2 140 376 подходящих строк по каждой из четырёх таблиц. Значит эта ветка сегодня — **канарейка, а
    не рабочий режим**: ноль строк означает не «документов не было», а что проба перестала выбирать —
    переименованная колонка, сменившийся `Проведен`, промах отсечки. Поэтому пустота идёт в
    `logger.warning`, а не в `info`, и остаётся видна как `status="no_data"` в `facts["pairs"]`, а не
    растворяется в «всё доехало».
    """
    if not results:
        return CheckResult(
            name="propagation",
            status="failed",
            detail="проверка доезда не выполнялась — подтвердить завершённость нечем",
            facts={"pairs": []},
        )
    facts: dict[str, object] = {
        "pairs": [
            {
                "document": r.document,
                "register": r.register,
                "arrived": r.documents_with_movements,
                "checked": r.documents_checked,
                "status": r.status,
                "oldest_missing_at": r.oldest_missing.isoformat() if r.oldest_missing else None,
            }
            for r in results
        ]
    }
    bad = [r for r in results if r.documents_checked > 0 and r.documents_with_movements == 0]
    lagging = [r for r in results if r.status == "lag" and r.documents_with_movements > 0]
    empty = [r for r in results if r.status == "no_data"]
    if bad:
        detail = "; ".join(
            f"{r.document} → {r.register}: {r.documents_with_movements}/{r.documents_checked} "
            f"({r.status}) — движения не доехали вовсе"
            for r in bad
        )
        return CheckResult(name="propagation", status="failed", detail=detail, facts=facts)
    notes: list[str] = []
    if lagging:
        lag_detail = "; ".join(
            f"{r.document} → {r.register}: {r.documents_with_movements}/{r.documents_checked}"
            for r in lagging
        )
        logger.warning("Доезд движений: частичный лаг (не блокирует захват) — %s", lag_detail)
        notes.append(f"частичный лаг раскрыт: {lag_detail}")
    if empty:
        empty_detail = "; ".join(f"{r.document} → {r.register}" for r in empty)
        # Не `info`: на живой таблице пустая выборка практически недостижима (окно — полуось), поэтому
        # ноль строк означает «проба перестала выбирать», а не «документов не было». См. докстринг.
        logger.warning(
            "Доезд движений: проба ПУСТА (не блокирует, но выбирать было нечего) — %s", empty_detail
        )
        notes.append(f"проба пуста (документов в окне нет), не отказ: {empty_detail}")
    if notes:
        return CheckResult(
            name="propagation",
            status="passed",
            detail="остановки нет; " + "; ".join(notes),
            facts=facts,
        )
    return CheckResult(
        name="propagation",
        status="passed",
        detail=f"движения доехали по всем парам ({len(results)})",
        facts=facts,
    )


#: Порог видимости отставания доезда, в ЧАСАХ — **выход** сигнала. Одна копия (принцип X).
#:
#: Предмет: «на сколько документ просрочен СВЕРХ обязательного срока, чтобы это уже не объяснялось
#: каденцией». Отставание меряется от срока (`due_by` пробы своевременности), а не от `as_of`
#: (решение по кругу 1 окна 106, `must_fix` 2): документ в выборке по построению удовлетворяет
#: `oldest_missing <= due_by`, поэтому «просрочка сверх срока» начинается с нуля, и граница
#: достижима с обеих сторон.
#:
#: Почему 24: срок уже дал документу один полный период батча (окно пробы). Просрочка ещё на сутки —
#: это пропущенный ВТОРОЙ батч, каденцией это не объясняется. Наблюдённая величина, ради которой
#: порог существует: окно 104 нашло планы возраста трёх суток (просрочка ≈ 48 ч > 24).
#:
#: **Это НЕ то же число, что `freshness.PROPAGATION_PROBE_WINDOW_HOURS`** (тоже 24), и сводить их
#: нельзя — ни импортом, ни выводом одной из другой (`2 * ...` — то же сведение в другой форме).
#: Там вход пробы («с какого возраста спрашивать»), здесь политика допуска («сколько просрочки
#: терпим»). Круг 1 окна 106 свёл их в одну величину, и `over_limit` стал тавтологией: непусто ровно
#: когда непусто `pairs`, состояние «отстал, но в пределах допуска» — недостижимо
#: (`docs/gates/106-review.md`, must_fix 2). Совпадение чисел копией не является.
#:
#: `AsOfThresholds.warn_hours/error_hours` (12/24) переиспользовать нельзя: там предмет третий —
#: свежесть самого `as_of`, то есть возраст данных, а не доезд движений по конкретному документу.
PROPAGATION_LAG_LIMIT_HOURS = 24.0


def timeliness_result(probe: TimelinessProbe) -> CheckResult:
    """Свести пробу своевременности в **раскрываемый**, а не блокирующий, результат.

    Статус всегда `passed`: право остановить прогон у этой пробы отсутствует по построению (решение
    по кругу 1 окна 106 — именно попытка сделать её блокирующей дала ложный отказ на здоровых
    данных). Отсюда результат попадает в `ReadinessVerdict.timeliness`, которое не входит ни в
    `checks`, ни в `overall`, и дальше — в паспорт через `propagation_lag_report`.

    `due_by` кладётся в `facts` **тем же значением**, которым считалась выборка: сигнал обязан мерить
    просрочку от того же срока, а не пересчитывать его вторым способом (`REQ-5`).
    """
    facts: dict[str, object] = {
        "due_by": probe.due_by.isoformat(),
        "window_hours": PROPAGATION_PROBE_WINDOW_HOURS,
        "pairs": [
            {
                "document": r.document,
                "register": r.register,
                "arrived": r.documents_with_movements,
                "checked": r.documents_checked,
                "status": r.status,
                "oldest_missing_at": r.oldest_missing.isoformat() if r.oldest_missing else None,
            }
            for r in probe.results
        ],
    }
    overdue = [r for r in probe.results if r.oldest_missing is not None]
    if overdue:
        detail = "просрочка сверх срока есть: " + "; ".join(
            f"{r.document} → {r.register}: {r.documents_with_movements}/{r.documents_checked}"
            for r in overdue
        )
    else:
        detail = f"всё, что обязано было доехать, доехало ({len(probe.results)} пар)"
    return CheckResult(
        name="timeliness",
        status="passed",
        detail=f"{detail}; срок {probe.due_by.isoformat()}",
        facts=facts,
    )


def propagation_lag_report(
    readiness: ReadinessVerdict,
    limit_hours: float = PROPAGATION_LAG_LIMIT_HOURS,
) -> dict[str, object]:
    """Машиночитаемый сигнал «доезд движений отстаёт больше порога» — для УСПЕШНОГО прогона.

    ## Почему сигнал живёт здесь, а не в сводке отказа

    Ветвей отказа две, и они не сводимы одна к другой: `CaptureNotReadyError` (код возврата **17**,
    «попробуй позже» — сюда идут готовность и доезд) и `CaptureInvalidError` (код **18**, «состав
    недопустим» — сюда идёт `validate.rejection_summary`, и строится она ТОЛЬКО из `exc.codes`
    инвариантов `INV-1…INV-10`). Частичный лаг доезда версию **не отменяет** — это решение владельца
    от 2026-08-25 (протокол приёмки этапа 2, пункт 5: лаг измеряется и раскрывается по источникам, а
    не останавливает конвейер), — поэтому прогон с лагом завершается УСПЕШНО, и сводки отказа у него
    нет вовсе. Сигнал обязан жить там, где живёт результат: в паспорте версии.

    ## Чего эта функция НЕ делает

    * **не измеряет второй раз** — берёт уже снятое `oldest_missing_at` из `facts` проверки доезда
      (`propagation_result`), одно измерение на прогон;
    * **не заводит второй способ сообщать о проблеме** — ни нового исключения, ни нового кода
      возврата: `logger.warning` о частичном лаге остаётся тем же, что и был, а здесь появляется
      единственная машиночитаемая форма того же факта;
    * **не сливает ветви 17 и 18** — слияние потребовало бы одного кода возврата на два разных
      смысла и в объём окна 105 не входит.

    ## Что читается и от чего меряется (правка круга 1 окна 106)

    Источник — `readiness.timeliness` (проба СВОЕВРЕМЕННОСТИ), а не блокирующая проба живости:
    вопрос «доехало ли то, что уже обязано было доехать» задаётся только там. Отставание считается
    **от срока**: `lag = due_by − oldest_missing`, где `due_by` взят из тех же `facts`, которыми
    отбиралась выборка. От `as_of` мерить нельзя — выборка по построению даёт
    `oldest_missing <= due_by`, поэтому лаг от `as_of` был всегда `>= окна`, и при равных числах
    порога и окна `over_limit` совпадал с `pairs` (`docs/gates/106-review.md`, must_fix 2).

    Возвращает `{"limit_hours", "due_by", "pairs_checked", "pairs", "over_limit"}`: `pairs_checked` —
    сколько пар описала сама проба; `pairs` — просрочка по каждой паре, где есть недоехавший
    документ; `over_limit` — те из них, что перешли порог допуска.

    **Три разных состояния, и их нельзя путать:** `pairs_checked = 0` — проба своевременности пар не
    описала (не выполнялась или поля `facts` переименованы), то есть сигнал ВЫКЛЮЧЕН; `pairs = []`
    при `pairs_checked > 0` — всё, что обязано было доехать, доехало; `over_limit = []` при непустом
    `pairs` — просрочка есть, но внутри допуска. Третье состояние **достижимо** (тест на это
    обязателен — решение по кругу 1, п. 3).
    """
    timeliness = readiness.timeliness
    if timeliness is None:
        # Проба не выполнялась — сигнал ВЫКЛЮЧЕН, и это говорится вслух, а не выглядит как «доехало».
        return {
            "limit_hours": limit_hours,
            "due_by": None,
            "pairs_checked": 0,
            "pairs": [],
            "over_limit": [],
        }
    due_by_raw = timeliness.facts.get("due_by")
    due_by = datetime.fromisoformat(due_by_raw) if isinstance(due_by_raw, str) else None
    pairs_facts = timeliness.facts.get("pairs")
    # `pairs_checked` — число пар, которые проверка доезда ВООБЩЕ описала. Без него пустой `pairs`
    # не отличить: «все пары доехали, измерять нечего» и «полей `facts` нет — переименованы или
    # проверка не выполнялась» выглядели бы одинаково, а второе означало бы, что сигнал молча
    # выключен. Это тот же тихий зелёный, который у оракула массы назван честно
    # (`MassOracleResult.checked`) — найдено гейтом `review`, круг 1.
    pairs_checked = len(pairs_facts) if isinstance(pairs_facts, list) else 0
    lags: list[tuple[float, dict[str, object]]] = []
    if isinstance(pairs_facts, list) and due_by is not None:
        for fact in pairs_facts:
            if not isinstance(fact, dict):
                continue
            oldest = fact.get("oldest_missing_at")
            if not isinstance(oldest, str):
                continue
            lag_hours = (due_by - datetime.fromisoformat(oldest)).total_seconds() / 3600
            lags.append(
                (
                    lag_hours,
                    {
                        "document": fact.get("document"),
                        "register": fact.get("register"),
                        "arrived": fact.get("arrived"),
                        "checked": fact.get("checked"),
                        "status": fact.get("status"),
                        "oldest_missing_at": oldest,
                        "lag_hours": round(lag_hours, 3),
                    },
                )
            )
    pairs = [pair for _, pair in lags]
    over_limit = [pair for lag, pair in lags if lag > limit_hours]
    if over_limit:
        logger.warning(
            "Доезд движений просрочен больше %.0f ч сверх срока: %s. Строки, которые 1С показывает "
            "как остаток планов, попадают в остатки заявок — это загрузка BI, а не расчёт",
            limit_hours,
            "; ".join(
                f"{p['document']} → {p['register']}: {p['lag_hours']} ч "
                f"(старейший не доехавший {p['oldest_missing_at']})"
                for p in over_limit
            ),
        )
    return {
        "limit_hours": limit_hours,
        "due_by": due_by.isoformat() if due_by is not None else None,
        "pairs_checked": pairs_checked,
        "pairs": pairs,
        "over_limit": over_limit,
    }


def threshold_result(decision: AsOfDecision, thresholds: AsOfThresholds) -> CheckResult:
    """Пороги свежести: блокирует **устаревание данных**, и только его.

    Решение принимается **числом** — `as_of` старше порога предупреждения, — а не разбором текста
    предупреждений. Это принципиально: `decide_as_of` выдаёт три разных сообщения, и лишь одно из них
    означает отказ.

    | Предупреждение | Что означает | Блокирует |
    |---|---|---|
    | `as_of отстаёт на …` | данные устарели сверх порога | **да** |
    | `ОСТАТОЧНАЯ НЕСОГЛАСОВАННОСТЬ …` | источники грузятся разными батчами | нет |
    | `as_of = утренний батч …` | суточная модель, принятая владельцем | нет |

    Два последних — **раскрываемые факты**, а не нарушения. Конституция IX прямо говорит, что ноль
    разрыва недостижим, пока источники грузятся разными батчами, и требует его печатать; суточная
    модель принята осознанно и постоянно (`docs/roadmap.md`, «Цена согласованности»). Если считать их
    отказом, захват не состоится **никогда**: замеры 2026-08-14 дают оба каждый день.

    Порог **отказа** (не предупреждения) уже поднимает `StaleDataError` внутри `decide_as_of` — сюда
    такой прогон не доходит вовсе.
    """
    if decision.as_of is None:
        return CheckResult(
            name="thresholds",
            status="failed",
            detail="as_of не определён (политика latest) — захват не описывает единый момент",
            facts={"policy": decision.policy},
        )
    facts: dict[str, object] = {
        "as_of": decision.as_of.isoformat(),
        "as_of_source": decision.source,
        "limiting_tables": list(decision.limiting_tables),
        "max_gap_seconds": decision.max_gap_seconds,
        "residual_gaps": [
            {"source": g.table, "gap_seconds": g.gap_seconds, "load_mode": g.load_mode}
            for g in decision.residual_gaps
        ],
        "warnings": list(decision.warnings),
    }
    lag_seconds = decision.lag_seconds or 0
    warn_seconds = thresholds.warn_hours * 3600
    facts["lag_seconds"] = lag_seconds
    facts["warn_seconds"] = warn_seconds
    if lag_seconds > warn_seconds:
        return CheckResult(
            name="thresholds",
            status="failed",
            detail=(
                f"as_of отстаёт на {lag_seconds} с — больше порога предупреждения "
                f"({thresholds.warn_hours} ч); версия объявляла бы момент, которому её содержимое "
                "уже не соответствует"
            ),
            facts=facts,
        )
    return CheckResult(
        name="thresholds",
        status="passed",
        detail=(
            f"as_of={decision.as_of.isoformat()} ({decision.source}); "
            f"максимальный остаточный разрыв: {decision.max_gap_seconds or 0} с"
        ),
        facts=facts,
    )


def verdict(
    stability: CheckResult,
    propagation: CheckResult,
    thresholds: CheckResult,
    decided_at: datetime,
    timeliness: CheckResult | None = None,
) -> ReadinessVerdict:
    """Собрать вердикт. Успешные проверки сохраняются наравне с неуспешными.

    «Проверка не проводилась» и «проверка прошла» обязаны различаться в аудите: иначе через месяц по
    метаданным версии нельзя будет сказать, была ли завершённость доказана (принцип V).

    `timeliness` — раскрытие, не гейт: в `overall` не входит (см. `ReadinessVerdict.timeliness`),
    поэтому её отсутствие вердикт не портит, а её `facts` доезжают до паспорта прогона.
    """
    result = ReadinessVerdict(
        stability=stability, propagation=propagation, thresholds=thresholds, decided_at=decided_at,
        timeliness=timeliness,
    )
    if result.overall == "failed":
        logger.warning(
            "Готовность BI: НЕ подтверждена — %s",
            "; ".join(f"{c.name}: {c.detail}" for c in result.failures),
        )
    else:
        logger.info("Готовность BI: подтверждена всеми тремя проверками")
    return result


def refresh_freshness(conn: pyodbc.Connection) -> tuple[object, ...]:
    """Пересчитать свежесть после стабилизации — `as_of` считается по данным, а не по старой пробе."""
    return snapshot(conn)
