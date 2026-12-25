"""Выгрузка слепков по расписанию: ожидание батча BI, журнал моментов, сигнал, сторож (окно 109).

Не демон и не сервер (принцип VI): процесс запускается расписанием GitLab CI, делает своё и выходит.
Содержимое слепка не трогает — захват выполняет `finplan capture` как есть; здесь только
инфраструктура вокруг него.

## Готовность — измеренная, а не назначенная

Момент завершения батча плавает (норма после сдвига 11.11 — закрытие ~06:00 МСК, поезд 11.11/батч 39; ранее
наблюдались 08:09…09:02 — `docs/data-freshness.md`, `specs/006-operator-sheets/acceptance-operator-sheets.md`), поэтому расписание
стартует после измеренного закрытия и ждёт. Ждать надо двух разных вещей:

1. **Прихода** сегодняшнего батча (`wait_for_batch_arrival`) — здесь. Без этого шага проба стабильности
   (`readiness.stability_probe`) на раннем старте видит вчерашние данные, две пробы совпадают, и захват
   уходит по СМЕШАННОМУ срезу (принцип IX): документы свежие, агрегаты `.Итоги` вчерашние.
2. **Окончания** записи батча — уже есть: проба стабильности внутри `finplan capture`. Своего цикла не
   пишем.

## Коды возврата

0 — версия принята, момент в наблюдаемом окне · 17 — батч не пришёл до дедлайна (версия не создана,
предыдущая цела) · **30 — версия принята, но момент вышел за наблюдаемое окно** (сигнал; в CI это
`allow_failure: exit_codes: 30` — жёлтый job, а не красный: данные валидны, но время сдвинулось, и об этом
должны знать) · **31 — сторож красный** · **34 — зерно поезда превысило таймаут и принудительно завершено
(М3, фича 011: остальные зерна дорабатывают, итоговый код — «худшее из зерён»)** · остальное —
код `finplan capture` без изменений.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any

from src.capture.model import CheckResult, ReadinessVerdict
from src.capture.readiness import Probe, propagation_lag_report, propagation_result, take_probe, timeliness_result
# Путь эндпоинта, лимит страницы и разбор формы ответа `GET /batches` — общие с издателем
# (`publisher.py`, фича 010 research D7): эндпоинт один, копий разбора формы быть не должно.
from src.capture.publisher import _BATCHES_PAGE, _BATCHES_PATH, _extract_batches
# Движок исполнения зерён поезда (М3, фича 011): Popen + poll; семантика (журнал, коды) — здесь.
from src.capture.train_grains import (
    GrainResult,
    GrainTask,
    duplicate_names,
    format_duration,
    run_grain_tasks,
)
from src.config.source_registry import non_rollbackable_tables

logger = logging.getLogger("finplan")

EXIT_MOMENT_SIGNAL = 30
EXIT_WATCHDOG_RED = 31
EXIT_NOT_ARRIVED = 17  # тот же смысл, что у `CaptureNotReadyError`: «попробуй позже, версия не создана»
#: Единый readiness поезда (М2): вердикт не подтвердил готовность ДО старта зерён. Код тот же, что у
#: `CaptureNotReadyError`/`EXIT_NOT_ARRIVED` — «попробуй позже, версия не создана»; статус журнала
#: `readiness_failed` отличает отказ поезда от отказа сабпроцесса (`capture_failed`, зерно стартовало).
EXIT_READINESS_FAILED = 17
#: Шаг товарных остатков (фича 007): основной слепок прошёл, остатки — нет. Код отдельный от
#: capture-кодов, чтобы журнал и сторож различали, ЧТО именно в прогоне не состоялось.
EXIT_BALANCES_FAILED = 32
#: Шаг факта продаж (фича 008): основной слепок и остатки прошли, продажи — нет. Код отдельный —
#: та же причина, что у balances-шага: журнал и сторож различают, ЧТО именно в прогоне не состоялось.
EXIT_SALES_FAILED = 33
#: Зерно поезда превысило таймаут и принудительно завершено (М3, фича 011): поезд ждёт
#: остальных, запись журнала — с причиной `grain_timeout`. Красная джоба: зависшее зерно —
#: сбой, а не жёлтый сигнал (30 — про принятую версию).
EXIT_GRAIN_TIMEOUT = 34
#: Дефолт таймаута одного зерна, мин: здоровое зерно ≤ ~35 (balances: вычитка ~15 после М4 +
#: свёртка + подтверждение публикации М1б до ~11); 90 = трёхкратный запас, ловит класс «зерно
#: зависло» (прецедент 11.11: вычитка balances 2:15:00, отменена потолком джобы). Переопределяется
#: `TRAIN_GRAIN_TIMEOUT_MINUTES` (≤ 0 / нечисловое — выключено; выключение осознанное — 0, не
#: опечатка). Внешняя граница остаётся потолком CI-джобы (6 ч).
DEFAULT_GRAIN_TIMEOUT_MINUTES = 90.0
#: Каталог по-зёрнных журналов поезда (М3): stdout+stderr каждого зерна пишутся в свой файл,
#: в журнал поезда вывод зерна попадает эхо-блоком при завершении — блоки не переплетаются.
#: env-переопределение `FINPLAN_GRAIN_LOG_DIR` (симметрия `FINPLAN_SYNC_JOURNAL`/
#: `FINPLAN_READINESS_BUNDLE`); файлы — артефакт CI вместе с `out/`.
DEFAULT_GRAIN_LOG_DIR = "out/grain-logs"

DEFAULT_JOURNAL_PATH = "out/sync-journal.jsonl"
JOURNAL_SCHEMA = 1

#: Наблюдаемое окно момента закрытия батча (время сервера BI, часы:минуты).
#:
#: Основание — замеры, а не желание: ночной батч 1С→BI закрывается ~06:00 МСК (часы BI-сервера =
#: UTC+3; сдвиг с прежней нормы ~08:00 зафиксирован поездом 11.11: регистровый факт — батч 39,
#: as_of 06:00:14, early на 119 мин против старой границы 08:00). Низ — `06:00`: запас ~14 с против
#: замера — закрытие раньше ~05:59 даст жёлтый сигнал (не блокирует). Верх — прежний `09:15` (поздние 09:02 наблюдались, запас ~15 минут). Это НЕ расписание запуска и не обещание BI: выход за окно — повод
#: СООБЩИТЬ, а не отказать. Окно переопределяется `SYNC_WINDOW_FROM` / `SYNC_WINDOW_TO`, когда
#: накопленный журнал покажет новую норму.
DEFAULT_WINDOW_FROM = dtime(6, 0)
DEFAULT_WINDOW_TO = dtime(9, 15)

#: Дедлайн ожидания прихода батча, минут. Расписание стартует после измеренного закрытия ~06:00,
#: поэтому 120 минут доводят ожидание до 09:30 — после самого позднего наблюдения 09:02 с запасом.
#: По истечении: код 17, запись в журнал со статусом `not_arrived`, версия НЕ создаётся, предыдущая цела;
#: сторож (`watchdog`) увидит отсутствие свежей успешной записи.
DEFAULT_ARRIVAL_DEADLINE_MINUTES = 120.0
DEFAULT_ARRIVAL_INTERVAL_SECONDS = 60.0


# ── правило дат периода (окно 120, блок №13) ────────────────────────────────────────────────────


def month_shift(base: date, months: int) -> date:
    """Первое число месяца, сдвинутого на `months` от месяца `base` (шаг в один месяц, не 30 дней).

    Работает только с первыми числами: у эталонного правила все границы периода — первые числа
    (`measurement-115.md`, п. 5), поэтому «31-е» и «февраль» не создают неоднозначности.
    """
    idx = base.year * 12 + (base.month - 1) + months
    return date(idx // 12, idx % 12 + 1, 1)


@dataclass(frozen=True)
class PeriodDates:
    """Даты периода регулярного прогона — все выводятся из дня прогона, ни одна не приходит из CI."""

    date1: date
    date2: date
    date3: date
    shipping_end1: date
    shipping_end2: date
    today: date


def derive_period(run_day: date) -> PeriodDates:
    """Правило дат периода из дня прогона (серверного момента BI; владелец 29–30.09, свёрка 6/6).

    Эталон — `specs/006-operator-sheets/measurement-115.md`, п. 5: параметры выборки владельца на
    30.09 совпали с правилом по всем шести точкам. `date1` = мес−2 · `date2` = мес−1 · `date3` =
    текущий месяц · `shipping_end1` = 20-е число месяца перед `date1` · `shipping_end2` = `date3` + 2 мес ·
    `today` (ТД) = день прогона. Статичные `CAPTURE_DATE*` в CI устаревали молча каждое 1-е число
    (блокер включения расписания, backlog «Из окна 109»): теперь даты задаёт код, а не переменные.
    """
    date3 = month_shift(run_day, 0)
    return PeriodDates(
        date1=month_shift(run_day, -2),
        date2=month_shift(run_day, -1),
        date3=date3,
        shipping_end1=month_shift(run_day, -3).replace(day=20),
        shipping_end2=month_shift(date3, 2),
        today=run_day,
    )


# ── окно момента и сигнал ────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class SyncWindow:
    start: dtime
    end: dtime


@dataclass(frozen=True)
class Deviation:
    """`status`: `within` | `early` | `late`; `minutes_outside` — на сколько вышло за ближнюю границу."""

    status: str
    minutes_outside: int

    @property
    def signal(self) -> bool:
        # `not_applicable` (момент не от батча) — не сигнал: окно наблюдения к такому `as_of`
        # неприменимо (should-fix ревью 109, круг 2).
        return self.status in ("early", "late")


def load_sync_window() -> SyncWindow:
    def parse(name: str, default: dtime) -> dtime:
        raw = os.environ.get(name)
        if not raw:
            return default
        hours, minutes = raw.split(":")
        return dtime(int(hours), int(minutes))

    return SyncWindow(parse("SYNC_WINDOW_FROM", DEFAULT_WINDOW_FROM), parse("SYNC_WINDOW_TO", DEFAULT_WINDOW_TO))


def classify_moment(moment: datetime, window: SyncWindow) -> Deviation:
    """Сравнить время суток момента закрытия батча с наблюдаемым окном."""
    # Секунды округляются вверх: 08:31:41 → 08:32. Погрешность до минуты на границе окна осознанно
    # игнорируется — окно задано с запасом ~15 мин и точности до секунды не обещает.
    minutes = moment.hour * 60 + moment.minute + (1 if moment.second else 0)
    lo = window.start.hour * 60 + window.start.minute
    hi = window.end.hour * 60 + window.end.minute
    if minutes < lo:
        return Deviation("early", lo - minutes)
    if minutes > hi:
        return Deviation("late", minutes - hi)
    return Deviation("within", 0)


# ── ожидание прихода батча ───────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ArrivalResult:
    arrived: bool
    waited_seconds: float
    probes: int
    server_time_at_end: datetime
    pending_tables: tuple[str, ...]
    day_start: datetime


def wait_for_batch_arrival(
    conn: Any,
    *,
    deadline_minutes: float,
    interval_seconds: float,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    probe: Callable[..., Probe] = take_probe,
    server_now_fn: Callable[[Any], datetime] | None = None,
) -> ArrivalResult:
    """Ждать, пока КАЖДАЯ не-откатываемая таблица получит «строку сегодняшних суток» по СВОЕЙ оси.

    Ось — как у `as_of` (симметрия FR-032w, окно 137): снимок меряется вставкой (`AdmInserted`),
    upsert-агрегат — касанием (`COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted)`): его `AdmInserted`
    навсегда стоит на последней полной перевыгрузке (ТоварыНаСкладах2.Итоги: вставка 14.10 при живом
    касании 10.11), и ожидание по вставке не кончалось бы никогда — при живых данных. Ось выбирает
    `take_probe` по классу источника в реестре.

    Это те же таблицы, что задают `as_of` (`non_rollbackable_tables`, FR-032): пока хоть одна из них
    вчерашняя, `as_of` привязался бы ко вчерашнему агрегату. Граница — начало СЕРВЕРНЫХ суток, один раз
    на весь цикл (та же причина, что у окна пробы стабильности: подвижная граница мерила бы разное).
    """
    if server_now_fn is None:
        from src.db.freshness import server_now  # noqa: PLC0415 — импорт по месту, как в CLI

        server_now_fn = server_now
    tables = non_rollbackable_tables()
    now0 = server_now_fn(conn)
    day_start = now0.replace(hour=0, minute=0, second=0, microsecond=0)
    started = monotonic()
    probes = 0
    while True:
        snapshot = probe(conn, tables, day_start)
        probes += 1
        pending = tuple(sorted(name for name, v in snapshot.vintages.items() if v is None))
        waited = monotonic() - started
        if not pending:
            logger.info("Батч сегодняшних суток пришёл (проб=%d, ждали %.0f с)", probes, waited)
            return ArrivalResult(True, waited, probes, snapshot.taken_at, (), day_start)
        if waited + interval_seconds > deadline_minutes * 60.0:
            logger.error("Батч не пришёл за %.0f мин; не пришли: %s", deadline_minutes, ", ".join(pending))
            return ArrivalResult(False, waited, probes, snapshot.taken_at, pending, day_start)
        logger.info("Батч ещё не пришёл, ждём (ожидают: %d таблиц)", len(pending))
        sleep(interval_seconds)


# ── журнал ───────────────────────────────────────────────────────────────────────────────────────


def append_record(path: str | Path, record: dict[str, Any]) -> None:
    """Дописать одну запись — одна строка JSON. Журнал только растёт: прошлые записи не правятся."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True)
    with target.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")


def read_records(path: str | Path) -> list[dict[str, Any]]:
    target = Path(path)
    if not target.exists():
        return []
    out: list[dict[str, Any]] = []
    for raw in target.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            out.append(json.loads(raw))
    return out


def build_record(
    *,
    recorded_at: datetime,
    status: str,
    arrival: ArrivalResult | None,
    window: SyncWindow,
    meta: Any | None = None,
    capture_exit_code: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Запись суточного журнала: когда батч закрылся и чем это измерено.

    `batch_closed_at` — `as_of` версии: момент, до которого дожили все агрегаты (`as_of_source` называет
    правило). `recorded_at` — фактический момент завершения СВОЕГО шага (М2), не момент прихода батча.
    `readiness_failed` (М2) — поезд не дошёл до зерён: единый вердикт не подтвердил готовность или
    поднял исключение (причина — в `reason`); сабпроцесс не стартовал, `capture_exit_code` пуст.
    Измерено: приходом (`arrival`, ожидание) + пробой стабильности (`measured_by.stability`,
    число проб и время первой/последней). `status`: `ok` | `moment_signal` | `not_arrived` | `capture_failed` | `balances_ok` | `balances_failed` (шаг товарных остатков, фича 007; отличим по `grain`).
    `reason` — поле причины для аномалий, которые не называет ни статус, ни код (`meta is None`,
    нечитаемый каталог версий) — should-fix ревью 109, круг 2.
    """
    record: dict[str, Any] = {
        "schema": JOURNAL_SCHEMA,
        "recorded_at": recorded_at.isoformat(),
        "run_date": recorded_at.date().isoformat(),
        "status": status,
        "window": {"from": window.start.strftime("%H:%M"), "to": window.end.strftime("%H:%M")},
        "capture_exit_code": capture_exit_code,
        "reason": reason,
        "arrival": None,
        "capture_id": None,
        "grain": None,
        "as_of": None,
        "as_of_source": None,
        "batch_closed_at": None,
        "measured_by": None,
        "deviation": None,
    }
    if arrival is not None:
        record["arrival"] = {
            "arrived": arrival.arrived,
            "waited_seconds": round(arrival.waited_seconds, 1),
            "probes": arrival.probes,
            "server_time_at_end": arrival.server_time_at_end.isoformat(),
            "pending_tables": list(arrival.pending_tables),
        }
    if meta is not None:
        stability = meta.readiness.stability.facts
        # `as_of` — момент закрытия батча ТОЛЬКО при правиле `max_non_rollbackable` (по агрегатам). При
        # другом источнике момента (`latest` и т.п.) он таковым не является: сигнал к нему не применяется.
        by_batch = meta.as_of_source == "max_non_rollbackable"
        deviation = classify_moment(meta.as_of, window) if by_batch else Deviation("not_applicable", 0)
        record.update(
            capture_id=meta.capture_id,
            grain=meta.grain,
            as_of=meta.as_of.isoformat(),
            as_of_source=meta.as_of_source,
            batch_closed_at=meta.as_of.isoformat() if by_batch else None,
            measured_by={
                "arrival": "MAX по оси класса (вставка у снимков, касание COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted) у upsert-агрегатов) не-откатываемых таблиц >= начало серверных суток",
                "stability": {
                    "method": "две одинаковые пробы подряд (MAX по оси класса + число строк)",
                    "probes_taken": stability.get("probes_taken"),
                    "first_probe_at": stability.get("first_probe_at"),
                    "last_probe_at": stability.get("last_probe_at"),
                },
            },
            deviation={"status": deviation.status, "minutes_outside": deviation.minutes_outside},
        )
    return record


# ── сторож ───────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class WatchdogVerdict:
    checks: tuple[CheckResult, ...]

    @property
    def red(self) -> bool:
        return any(c.status == "failed" for c in self.checks)


def evaluate_watchdog(
    records: list[dict[str, Any]],
    now: datetime,
    *,
    register_as_of: list[datetime] | None,
    liveness: CheckResult,
    lag: dict[str, Any],
) -> WatchdogVerdict:
    """Свести «свежесть регистра» (истина, вариант А), журнал прогона и пробы окна 106 в один вердикт.

    Источник истины с окна 120 (владелец 02.11, backlog S4): момент синхронизации = `as_of` принятого
    слепка РЕГИСТРА (`GET /batches` сервиса); кэш раннера с журналом — производное, его потеря не
    обесценивает свежий регистр.

    * **свежий регистр** — есть принятый слепок с `as_of` сегодняшней серверной даты. `register_as_of
      is None` (сервис не ответил) — красный: наблюдение не состоялось, тихий зелёный у сторожа хуже
      красного.
    * **расписание ходит** — по журналу (производное): непустой журнал без записи за сегодня —
      красный (ходило и перестало); пустой журнал при свежем регистре — не порок (кэш best-effort).
    * **живость** (`propagation_check`) — загрузчик BI пишет вообще; блокирующая проба окна 106.
    * **своевременность** (`propagation_timeliness` → `propagation_lag_report`) — сверх порога просрочки
      нет; раскрывающая проба окна 106. Здесь она красит сторож, но захват не останавливает.
    """
    checks: list[CheckResult] = []
    today = now.date().isoformat()
    if register_as_of is None:
        checks.append(
            CheckResult("fresh_register", "failed", "регистр недоступен: GET /batches не отвечен", facts={})
        )
    else:
        dates = sorted({m.date().isoformat() for m in register_as_of})
        latest = dates[-1] if dates else "нет принятых слепков"
        ok = bool(dates) and dates[-1] == today
        checks.append(
            CheckResult(
                "fresh_register", "passed" if ok else "failed",
                f"принятый слепок за {today}: {'есть' if ok else 'нет'}; последний по регистру: {latest}",
                facts={"register_days": dates[-3:]},
            )
        )
    todays = [r for r in records if r.get("run_date") == today]
    last_txt = records[-1].get("recorded_at", "?") if records else "нет записей"
    # Журнал — ПРОИЗВОДНОЕ регистра (вариант А): пустой журнал при свежем регистре — потерянный кэш
    # раннера, а не отсутствие выгрузки. Непустой журнал без сегодняшней записи — расписание ходило
    # и перестало: красный даже при свежем регистре (регистр мог обновить ручной прогон).
    if records:
        checks.append(
            CheckResult(
                "schedule_alive", "passed" if todays else "failed",
                f"записей за {today}: {len(todays)}; последняя запись журнала: {last_txt}",
                facts={"records_today": len(todays)},
            )
        )
    else:
        checks.append(
            CheckResult(
                "schedule_alive", "passed",
                "журнал пуст (кэш раннера потерян или первых прогонов не было); истина — регистр",
                facts={"records_today": 0},
            )
        )
    checks.append(liveness)
    over = lag.get("over_limit") or []
    checks.append(
        CheckResult(
            "timeliness", "failed" if over else "passed",
            f"просрочка сверх порога {lag.get('limit_hours')} ч: {len(over)} пар",
            facts={"over_limit": over, "pairs_checked": lag.get("pairs_checked")},
        )
    )
    return WatchdogVerdict(tuple(checks))


def probe_bi_for_watchdog(conn: Any, as_of: datetime | None) -> tuple[CheckResult, dict[str, Any]]:
    """Две пробы окна 106 против живой BI; вернуть (живость, отчёт об отставании)."""
    from src.db.freshness import propagation_check, propagation_timeliness  # noqa: PLC0415

    liveness = propagation_result(propagation_check(conn, as_of))
    tim = timeliness_result(propagation_timeliness(conn, as_of))
    ok = CheckResult("stub", "passed", "")
    verdict = ReadinessVerdict(stability=ok, propagation=ok, thresholds=ok, decided_at=datetime.now(), timeliness=tim)
    return liveness, propagation_lag_report(verdict)


# ── чтение регистра (вариант А журнала, окно 120) ───────────────────────────────────────────────

def fetch_accepted_as_of(
    settings: Any,
    *,
    grain: str = "summary",
    client: Any | None = None,
    page_size: int = _BATCHES_PAGE,
) -> list[datetime]:
    """`as_of` ПРИНЯТЫХ слепков нужной гранулярности из регистра — `GET /batches` сервиса fin-plan.

    Истина журнала моментов с окна 120 (вариант А, backlog S4): кэш раннера — производное, регистр —
    первоисточник. Авторизация та же, что у публикации: готовый `FINPLAN_SERVICE_TOKEN` или логин
    (`POST /auth/login` → JWT). Сортировку ответа не предполагаем: максимум берётся на клиенте.

    Ограничение (оговорено в заморозке 120): форма ответа подтверждена параметрами OpenAPI и таблицей
    `capture_batch` (`as_of` NOT NULL, `status='accepted'`); живой авторизованный вызов на станции
    невозможен — секретов нет и не должно быть. Неожиданная форма роняет вызов (громко), покрытие —
    тест на фикстуре.
    """
    import httpx  # noqa: PLC0415 — тот же клиент, что у publisher

    owns = client is None
    http = client or httpx.Client(base_url=settings.base_url, timeout=settings.timeout_seconds)
    try:
        token = settings.token
        headers: dict[str, str] = {}
        if token is None:
            login = http.post(
                "/api/v1/fin-plan/auth/login",
                json={"email": settings.user, "password": settings.password},
            )
            login.raise_for_status()
            token = str(_json_field(login, "access_token"))
        headers["Authorization"] = f"Bearer {token}"
        out: list[datetime] = []
        offset = 0
        while True:
            response = http.get(_BATCHES_PATH, params={"grain": grain, "limit": page_size, "offset": offset},
                                headers=headers)
            response.raise_for_status()
            items = _extract_batches(response.json())
            for item in items:
                if item.get("status") != "accepted" or item.get("grain", grain) != grain:
                    continue
                raw = item.get("as_of")
                if not raw:
                    raise ValueError(f"слепок без as_of: {sorted(item)}")
                out.append(datetime.fromisoformat(str(raw)))
            if len(items) < page_size:
                return out
            offset += page_size
    finally:
        if owns:
            http.close()


def _json_field(response: Any, key: str) -> Any:
    payload = response.json()
    if not isinstance(payload, dict) or key not in payload:
        raise ValueError(f"ответ без поля {key!r}: {payload!r:.200}")
    return payload[key]


# ── запуск ───────────────────────────────────────────────────────────────────────────────────────

def _resolve_publish(env: dict[str, str]) -> bool:
    """Публиковать ли слепок. Регулярный прогон (schedule) — ДА по умолчанию (вариант А журнала,
    backlog S6): без публикации регистр пуст и сторожу нечего читать. Ручной прогон — НЕТ по умолчанию:
    публикация — осознанное действие владельца. Явное `CAPTURE_PUBLISH` перекрывает оба умолчания."""
    raw = env.get("CAPTURE_PUBLISH", "").strip()
    if raw:
        return raw == "1"
    return env.get("CI_PIPELINE_SOURCE") == "schedule"


def _resolve_balances(env: dict[str, str]) -> bool:
    """Запускать ли шаг товарных остатков (фича 007). Регулярный прогон (schedule) — ДА: расписание
    ТЗ домена — «тем же поездом, после основного слепка». Ручной — НЕТ: шаг тяжёлый (~13 мин на
    живой BI, замер 09.11) и осознанно запускается командой `capture-balances` руками. Явное
    `BALANCES_CAPTURE` перекрывает оба умолчания (симметрия `_resolve_publish`)."""
    raw = env.get("BALANCES_CAPTURE", "").strip()
    if raw:
        return raw == "1"
    return env.get("CI_PIPELINE_SOURCE") == "schedule"


def _resolve_sales(env: dict[str, str]) -> bool:
    """Запускать ли шаг факта продаж (фича 008). Регулярный прогон (schedule) — ДА: расписание
    домена — «тем же поездом, после balances-шага» (ТЗ домена 2). Ручной — НЕТ: шаг тяжёлый
    (скан Продаж за 2 месяца) и осознанно запускается командой `capture-sales` руками. Явное
    `SALES_CAPTURE` перекрывает оба умолчания (симметрия `_resolve_publish`/`_resolve_balances`)."""
    raw = env.get("SALES_CAPTURE", "").strip()
    if raw:
        return raw == "1"
    return env.get("CI_PIPELINE_SOURCE") == "schedule"


def _train_grain_names(env: dict[str, str], grain: str) -> list[str]:
    """Имена зерён поезда в порядке поезда: основное (`CAPTURE_GRAIN`) + включённые ручками шаги.

    Известны из одного окружения — до ожидания батча, readiness и бандла: коллизию имён поезд
    проверяет по ним сразу на входе (review 162, should_fix 2), той же `duplicate_names`, что
    движок. Состав `specs` в `run` строится по тем же трём ручкам.
    """
    names = [grain]
    if _resolve_balances(env):
        names.append("balances")
    if _resolve_sales(env):
        names.append("sales")
    return names


def _resolve_parallel(env: dict[str, str]) -> bool:
    """Параллельный ли режим исполнения зерён (М3, фича 011). Умолчание — ДА: это режим поезда
    после М3, а живой контроль ходит и ручными джобами из main (факты 9–15.12) — привязка
    умолчания к `CI_PIPELINE_SOURCE` (паттерн `_resolve_publish`) оставила бы эффект фичи на флаге,
    который забывают ставить. Явное значение перекрывает умолчание: `0` и любое иное непустое —
    последовательная цепочка (откат без правки кода: CI-переменная `TRAIN_PARALLEL=0`), ранняя
    семантика до М3 — упавшее зерно останавливает запуск последующих."""
    raw = env.get("TRAIN_PARALLEL", "").strip()
    if raw:
        return raw == "1"
    return True


def _resolve_grain_timeout_minutes(env: dict[str, str]) -> float | None:
    """Таймаут одного зерна, мин (М3): env `TRAIN_GRAIN_TIMEOUT_MINUTES`; пусто — дефолт 90;
    `≤ 0` — выключен (осознанное отключение страховки). Нечисловое значение — выключено тоже
    (нечисловое здесь и `nan`/`inf`: `float` их разбирает, но таймаутом они быть не могут —
    review 162, nit 2): парсинг молча подставить дефолт не может (переключение «страховка вкл/выкл» обязан делать
    человек), а ронять поезд опечаткой в редко правимой ручке хуже, чем работать без неё —
    внешняя граница (потолок джобы) остаётся. Но не молча: нечисловое значение пишется в журнал
    предупреждением (окно 162, review 161 nit 2) — опечатка в ручке обязана быть видимой."""
    raw = env.get("TRAIN_GRAIN_TIMEOUT_MINUTES", "").strip()
    if not raw:
        return DEFAULT_GRAIN_TIMEOUT_MINUTES
    try:
        value: float | None = float(raw)
    except ValueError:
        value = None
    if value is None or not math.isfinite(value):
        # Молча выключить — и сделать опечатку в CI-переменной невидимой (review 161, nit 2).
        logger.warning(
            "Таймаут зерна выключен: TRAIN_GRAIN_TIMEOUT_MINUTES=%r не разбирается как число "
            "(осознанное выключение — «0»; опечатка видна только здесь)", raw,
        )
        return None
    return value if value > 0 else None


def sales_capture_argv(*, publish: bool, readiness_path: str | None = None) -> list[str]:
    """Аргументы `finplan capture-sales` — без периодов: окно выгрузки от дня прогона (FR-002).

    `readiness_path` — бандл единого вердикта поезда (М2): пробы зерна не выполняются.
    """
    argv = [sys.executable, "-m", "src.cli", "capture-sales"]
    if publish:
        argv.append("--publish")
    if readiness_path:
        argv += ["--readiness", readiness_path]
    return argv


def balances_capture_argv(*, publish: bool, readiness_path: str | None = None) -> list[str]:
    """Аргументы `finplan capture-balances` — без периодов: `derive_period` домену не нужен.

    `readiness_path` — бандл единого вердикта поезда (М2): пробы зерна не выполняются.
    """
    argv = [sys.executable, "-m", "src.cli", "capture-balances"]
    if publish:
        argv.append("--publish")
    if readiness_path:
        argv += ["--readiness", readiness_path]
    return argv


def capture_argv(period: PeriodDates, *, grain: str, publish: bool,
                  readiness_path: str | None = None) -> list[str]:
    """Аргументы `finplan capture` из выведенных дат периода (правило №13) и настроек прогона.

    `readiness_path` — бандл единого вердикта поезда (М2): пробы зерна не выполняются.
    """
    argv = [
        sys.executable, "-m", "src.cli", "capture",
        "--date1", period.date1.isoformat(),
        "--date2", period.date2.isoformat(),
        "--date3", period.date3.isoformat(),
        "--today", period.today.isoformat(),
        "--shipping-end1", period.shipping_end1.isoformat(),
        "--shipping-end2", period.shipping_end2.isoformat(),
        "--grain", grain,
    ]
    if publish:
        argv.append("--publish")
    if readiness_path:
        argv += ["--readiness", readiness_path]
    return argv


def _safe_latest(store: Any, grain: str) -> tuple[Any | None, str | None]:
    """`store.latest` без права уронить прогон ДО записи журнала (should-fix ревью 109, круг 2).

    Битая метаверсия в каталоге не должна стоить потери записи о прогоне: возвращаем ошибку текстом,
    а не исключением. `version_is_new` при ошибке чтения «до» не вычислим — журнал получит причину.
    """
    try:
        return store.latest(grain), None
    except Exception as exc:  # noqa: BLE001 — диагноз в журнал ценнее падения без записи
        return None, f"store_read_error: {type(exc).__name__}: {exc}"


@dataclass(frozen=True)
class _GrainSpec:
    """Зерно поезда для движка `train_grains` (М3): argv, статусы записи журнала и код «rc=0,
    а версии нет». `primary` — основное зерно (summary/detail по `CAPTURE_GRAIN`): единственное с
    `version_is_new`, момент-сигналом и печатью СИГНАЛА — логика инлайн-блоков `run()` до М3."""

    name: str
    argv: list[str]
    ok_status: str
    fail_status: str
    no_version_code: int
    primary: bool


@dataclass(frozen=True)
class _TrainContext:
    """Контекст финализации зерён: журнал, измерения шага и стор — одни на весь поезд."""

    journal: str
    arrival: ArrivalResult
    window: SyncWindow
    store: Any
    step_now: Callable[[], datetime]


def _finalize_grain(
    ctx: _TrainContext, spec: _GrainSpec, result: GrainResult,
    *, before: Any, before_error: str | None, timeout_minutes: float | None,
) -> tuple[dict[str, Any], int | None]:
    """Запись журнала завершившегося зерна и его вклад в итоговый код поезда (М3).

    Логика — инлайн-блоки `run()` до М3 дословно (статусы, `version_is_new`, `moment_signal`,
    печать СИГНАЛА, reason-строки, `_safe_latest`-конвенция «запись ценнее падения»); добавлена
    только таймаут-ветка (код 34). Чтение меты — до ветвления по rc, как у шагов balances/sales
    до М3; у основного зерна при rc≠0 метa не используется — запись без меты, как до М3.
    Возвращает (запись, код вклада): код None — зерно не падало (успех/момент-сигнал).
    """
    meta, meta_error = _safe_latest(ctx.store, spec.name)
    rc = result.rc
    if result.timed_out:
        record = build_record(
            recorded_at=ctx.step_now(), status=spec.fail_status, arrival=ctx.arrival,
            window=ctx.window, meta=meta, capture_exit_code=rc,
            reason=(
                f"grain_timeout: зерно {spec.name} превысило "
                f"{timeout_minutes} мин и принудительно завершено"
            ),
        )
        append_record(ctx.journal, record)
        return record, EXIT_GRAIN_TIMEOUT
    if not spec.primary:
        # Шаг balances/sales (фичи 007/008): своя запись и свой код; неудача не затирает
        # результаты остальных зерён — каждое пишет СВОЮ запись и свой код возврата.
        if rc == 0 and meta is not None:
            record = build_record(
                recorded_at=ctx.step_now(), status=spec.ok_status, arrival=ctx.arrival,
                window=ctx.window, meta=meta, capture_exit_code=rc,
            )
            append_record(ctx.journal, record)
            return record, None
        record = build_record(
            recorded_at=ctx.step_now(), status=spec.fail_status, arrival=ctx.arrival,
            window=ctx.window, meta=meta, capture_exit_code=rc,
            reason=meta_error or f"{spec.name}_capture_failed",
        )
        append_record(ctx.journal, record)
        return record, rc if rc != 0 else spec.no_version_code
    if rc != 0:
        record = build_record(
            recorded_at=ctx.step_now(), status=spec.fail_status, arrival=ctx.arrival,
            window=ctx.window, capture_exit_code=rc,
        )
        append_record(ctx.journal, record)
        return record, rc
    if meta is None:
        # Реальный rc (не выдуманная 1) и поле причины: захват вернул 0, а версии нет — аномалия,
        # которую не называет ни статус, ни код (should-fix ревью 109, круг 2).
        reason = meta_error or "capture_ok_no_version_in_store"
        record = build_record(
            recorded_at=ctx.step_now(), status=spec.fail_status, arrival=ctx.arrival,
            window=ctx.window, capture_exit_code=rc, reason=reason,
        )
        append_record(ctx.journal, record)
        print(f"захват вернул 0, но версии нет ({reason}) — журнал без момента", file=sys.stderr)
        return record, 1
    version_is_new = (  # нечитаемый «до» = не вычислимо; в CI каталог не кэшируется и там всегда True
        True if before_error else before is None or (before.capture_id, before.as_of) != (meta.capture_id, meta.as_of)
    )
    record = build_record(
        recorded_at=ctx.step_now(), status=spec.ok_status, arrival=ctx.arrival,
        window=ctx.window, meta=meta, capture_exit_code=rc,
    )
    # Идемпотентный повтор (`UNIQUE(as_of, grain)`) возвращает уже существующую версию: журнал берёт
    # «последнюю в каталоге», поэтому честно помечаем, создал ли её ЭТОТ прогон.
    record["version_is_new"] = version_is_new
    if before_error:
        record["reason"] = f"version_is_new не вычислим: {before_error}"
    if record["deviation"]["status"] not in ("within", "not_applicable"):
        record["status"] = "moment_signal"
    append_record(ctx.journal, record)
    if record["status"] == "moment_signal":
        # Печать ДО шага остатков: неудача шага (ранний return) больше не глушит сигнал
        # оператору — сигнал относится к основному слепку, а не к остаткам (круг 1 review).
        d = record["deviation"]
        print(
            f"СИГНАЛ: батч BI закрылся в {meta.as_of.time().isoformat(timespec='minutes')} — "
            f"вне наблюдаемого окна {ctx.window.start:%H:%M}–{ctx.window.end:%H:%M} ({d['status']}, "
            f"на {d['minutes_outside']} мин). Время синхронизации сдвинулось; версия принята.",
            file=sys.stderr,
        )
    return record, None


def _train_exit_code(
    specs: Sequence[_GrainSpec], contributions: dict[str, int | None],
    primary_record: dict[str, Any] | None,
) -> int:
    """Итоговый код поезда — «худшее из зерён» (М3, FR-009): код первого упавшего зерна в порядке
    поезда (summary → balances → sales); 30 (момент-сигнал) — только если ни одно зерно не упало;
    0 — все успешны. Порядок поезда, а не момент падения: последовательная цепочка до М3
    возвращала код первого упавшего шага — правило обобщает её на случай, когда успели поработать
    все зерна. Числовой максимум отвергнут: 33 «шаг упал» не «важнее» 19 «регистр не записан»,
    а CI-семантика кода 30 (жёлтый) держится на том, что сигнал не выдаётся при падениях."""
    for spec in specs:
        contribution = contributions.get(spec.name)
        if contribution is not None:
            return contribution
    if primary_record is not None and primary_record["status"] == "moment_signal":
        return EXIT_MOMENT_SIGNAL
    return 0


def _print_train_summary(
    specs: Sequence[_GrainSpec], results: Sequence[GrainResult],
    records: dict[str, dict[str, Any]], exit_code: int,
) -> None:
    """Финальная сводка поезда (М3, FR-006): по строке на зерно (код, длительность, статус записи
    журнала) и итоговый код — читаемая точка после эхо-блоков зерён. Незапущенные зерна (цепочка
    остановлена в последовательном режиме) названы явно — молчание строки было бы ложью о прогоне."""
    results_by_name = {result.task.name: result for result in results}
    print("━━━ ПОЕЗД: сводка ━━━", flush=True)
    for spec in specs:
        result = results_by_name.get(spec.name)
        record = records.get(spec.name)
        if result is None:
            print(f"{spec.name}: не запускался (цепочка остановлена упавшим зерном)", flush=True)
            continue
        timeout_note = ", таймаут" if result.timed_out else ""
        status = record["status"] if record is not None else "—"
        print(
            f"{spec.name}: rc={result.rc}{timeout_note}, "
            f"{format_duration(result.duration_seconds)}, запись журнала: {status}",
            flush=True,
        )
    print(f"итоговый код поезда: {exit_code}", flush=True)

def run(env: dict[str, str] | None = None) -> int:
    """Ожидание батча → ЕДИНЫЙ readiness → бандл → `finplan capture` → запись журнала → сигнал.

    Даты периода выводятся из серверного момента окончания ожидания (правило №13): расписание 07:30
    ждёт утренний батч, и серверный день на этот момент — день прогона; никаких `CAPTURE_DATE*`.

    Готовность (М2, фича 009): вердикт вычисляется ЗДЕСЬ один раз и до старта первого зерна, тем же
    `check_readiness`, что прежде звало каждое зерно; сабпроцессы получают его файлом-бандлом
    (`--readiness`) и проб не повторяют — у трёх зерён один `as_of`, зерно 2/3 не перепроверяет
    свежесть после общего вердикта (решение владельца 8.12 20:45). Отказ готовности — статус
    `readiness_failed` и код 17/код исключения: зерна не стартуют, как сегодня останавливал их FAIL
    первого зерна.

    Коллизия имён зерён (`CAPTURE_GRAIN` совпал с именем включённого шага) — отказ кодом 1 ДО
    ожидания батча: имена известны из окружения на входе, журнал поезда не тронут (review 162).

    Зерна поезда (М3, фича 011): после бандла поезд исполняет зерна движком `train_grains` —
    параллельно (умолчание: сумма путей → максимум, критический путь balances) или
    последовательной цепочкой (`TRAIN_PARALLEL=0` — откат прежней семантики). Вывод зерна —
    по-зёрнный файл с эхо-блоком при завершении; падение зерна не валит остальных; итоговый
    код — «худшее из зерён» (первый упавший в порядке поезда; 30 — только без падений);
    таймаут зерна — код 34.
    """
    from src.capture.readiness_bundle import DEFAULT_BUNDLE_PATH, save_bundle  # noqa: PLC0415
    from src.capture.service import check_readiness  # noqa: PLC0415
    from src.capture.store import LocalCaptureStore  # noqa: PLC0415
    from src.config.settings import (  # noqa: PLC0415
        load_as_of_thresholds,
        load_capture_dir,
        load_capture_probe_settings,
        load_mssql_settings,
        load_publisher_settings,
        load_retry_settings,
    )
    from src.db.connection import get_connection  # noqa: PLC0415
    from src.models.errors import FinplanRunError  # noqa: PLC0415

    env = dict(os.environ if env is None else env)
    journal = env.get("FINPLAN_SYNC_JOURNAL", DEFAULT_JOURNAL_PATH)
    window = load_sync_window()
    grain = env.get("CAPTURE_GRAIN", "summary")
    publish = _resolve_publish(env)
    if publish:
        # Fail-fast до ожидания батча (правило окна 109 для FINPLAN_SERVICE_*): без сервисных
        # настроек прогон с публикацией обязан падать сразу, а не через два часа ожидания.
        load_publisher_settings()

    # ── Коллизия имён зерён (review 161 should_fix 2; review 162 should_fix 2): имена известны из
    #    окружения на входе — отказ ДО ожидания батча и readiness (fail-fast конфигурации, правило
    #    окна 109), а не через часы ожидания. `CAPTURE_GRAIN=balances` при `BALANCES_CAPTURE=1`
    #    (или sales/`SALES_CAPTURE`) даёт два зерна с одним именем — в движке первый процесс молча
    #    выпадал бы из опроса (зомби, общий журнал). Ручки названы, не запущен ни один процесс,
    #    журнал поезда не тронут; проверка движка (`run_grain_tasks`) остаётся страховкой.
    repeated = duplicate_names(_train_grain_names(env, grain))
    if repeated:
        logger.error(
            "Поезд не запущен: имена зерён не уникальны — %s "
            "(CAPTURE_GRAIN=%r, BALANCES_CAPTURE=%r, SALES_CAPTURE=%r): основное зерно и шаг "
            "с одним именем писали бы в один журнал и делили бы одну запись",
            repeated, env.get("CAPTURE_GRAIN", "summary"), env.get("BALANCES_CAPTURE"),
            env.get("SALES_CAPTURE"),
        )
        return 1

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        arrival = wait_for_batch_arrival(
            conn,
            deadline_minutes=float(env.get("ARRIVAL_DEADLINE_MINUTES", DEFAULT_ARRIVAL_DEADLINE_MINUTES)),
            interval_seconds=float(env.get("ARRIVAL_INTERVAL_SECONDS", DEFAULT_ARRIVAL_INTERVAL_SECONDS)),
        )
    now = arrival.server_time_at_end
    if not arrival.arrived:
        append_record(journal, build_record(recorded_at=now, status="not_arrived", arrival=arrival, window=window))
        return EXIT_NOT_ARRIVED

    period = derive_period(now.date())

    # ── Единый readiness поезда (М2): ОДИН раз, до старта зерён. Правила и пороги те же, что у зерна
    # (пробы стабильности, скан 44 таблиц, propagation, своевременность; period_end — правая граница
    # периода основного зерна, ту же получит `capture`); меняется только кратность 3→1. Вердикт и
    # решение уходят сабпроцессам бандлом: срез фиксирован, зерно 2/3 не перепроверяет свежесть.
    anchor_monotonic = time.monotonic()

    def step_now() -> datetime:
        """Серверный момент завершения шага: якорь серверных часов + монотонная длительность шага.

        Длительности переносимы между часами, поэтому якорь — `arrival.server_time_at_end`, а не часы
        станции (станция UTC+5, серверы МСК; смешение шкал — ловушка замера §6.9): шкала `recorded_at`
        не меняется. Дрейф за десятки минут прогона незначим.
        """
        return now + timedelta(seconds=time.monotonic() - anchor_monotonic)

    probe_settings = load_capture_probe_settings(None, None, None)
    thresholds = load_as_of_thresholds(None, None)
    try:
        with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
            readiness, decision, _freshness = check_readiness(
                conn, probe_settings, thresholds, period_end=period.date3
            )
    except FinplanRunError as exc:
        # Семантический отказ готовности (давность 12 / свежесть 11): сегодня тот же код приходил от
        # сабпроцесса; теперь журнал получает его от поезда — зерна не стартуют.
        append_record(
            journal,
            build_record(
                recorded_at=step_now(), status="readiness_failed", arrival=arrival, window=window,
                reason=f"{type(exc).__name__}: {exc}",
            ),
        )
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001 — диагноз в журнал ценнее падения без записи (конвенция _safe_latest)
        append_record(
            journal,
            build_record(
                recorded_at=step_now(), status="readiness_failed", arrival=arrival, window=window,
                reason=f"{type(exc).__name__}: {exc}",
            ),
        )
        return 1
    if readiness.overall == "failed":
        # Как сегодня FAIL первого зерна: поезд останавливается кодом 17, версия не создаётся.
        append_record(
            journal,
            build_record(
                recorded_at=step_now(), status="readiness_failed", arrival=arrival, window=window,
                reason="; ".join(f"{c.name}: {c.detail}" for c in readiness.failures),
            ),
        )
        return EXIT_READINESS_FAILED

    bundle_path = save_bundle(
        env.get("FINPLAN_READINESS_BUNDLE", DEFAULT_BUNDLE_PATH), readiness, decision
    )
    logger.info("Бандл готовности поезда записан: %s (as_of=%s)", bundle_path, decision.as_of)

    argv = capture_argv(period, grain=grain, publish=publish, readiness_path=str(bundle_path))
    store = LocalCaptureStore(load_capture_dir())

    # ── Зерна поезда (М3, фича 011): движок `train_grains` — параллельно (умолчание) или
    # последовательной цепочкой (`TRAIN_PARALLEL=0`). Состав зерён — прежние флаги
    # (`BALANCES_CAPTURE`/`SALES_CAPTURE`, основное — всегда); все argv несут ОДИН бандл (М2 —
    # у трёх зерён один `as_of`, механика не тронута). Падение зерна не валит остальных: поезд
    # ждёт всех (в т.ч. зерно, упавшее на publish с кодом 19), итоговый код — «худшее из зерён»;
    # вывод зерна — по-зёрнный файл + эхо-блок; таймаут зерна — код 34.
    specs: list[_GrainSpec] = [
        _GrainSpec(
            name=grain, argv=argv, ok_status="ok", fail_status="capture_failed",
            no_version_code=1, primary=True,
        ),
    ]
    if _resolve_balances(env):
        specs.append(_GrainSpec(
            name="balances",
            argv=balances_capture_argv(publish=publish, readiness_path=str(bundle_path)),
            ok_status="balances_ok", fail_status="balances_failed",
            no_version_code=EXIT_BALANCES_FAILED, primary=False,
        ))
    if _resolve_sales(env):
        specs.append(_GrainSpec(
            name="sales",
            argv=sales_capture_argv(publish=publish, readiness_path=str(bundle_path)),
            ok_status="sales_ok", fail_status="sales_failed",
            no_version_code=EXIT_SALES_FAILED, primary=False,
        ))
    tasks = [
        GrainTask(
            name=spec.name, argv=spec.argv,
            log_path=Path(env.get("FINPLAN_GRAIN_LOG_DIR", DEFAULT_GRAIN_LOG_DIR)) / f"{spec.name}.log",
        )
        for spec in specs
    ]
    timeout_minutes = _resolve_grain_timeout_minutes(env)
    # «до» основного зерна — как до М3: до старта зерён (в параллели они стартуют одновременно);
    # нечитаемость не роняет прогон (`_safe_latest`), `version_is_new` помечается нечитаемым.
    before, before_error = _safe_latest(store, grain)
    ctx = _TrainContext(journal=journal, arrival=arrival, window=window, store=store, step_now=step_now)
    by_name = {spec.name: spec for spec in specs}
    contributions: dict[str, int | None] = {}
    records: dict[str, dict[str, Any]] = {}

    def on_complete(result: GrainResult) -> bool:
        """Запись журнала зерна в момент ЕГО завершения; True — зерно упало (стоп цепочки)."""
        spec = by_name[result.task.name]
        record, contribution = _finalize_grain(
            ctx, spec, result, before=before, before_error=before_error,
            timeout_minutes=timeout_minutes,
        )
        records[spec.name] = record
        contributions[spec.name] = contribution
        return contribution is not None

    results = run_grain_tasks(
        tasks, parallel=_resolve_parallel(env), timeout_minutes=timeout_minutes,
        on_complete=on_complete,
    )
    exit_code = _train_exit_code(specs, contributions, records.get(grain))
    _print_train_summary(specs, results, records, exit_code)
    return exit_code


def watchdog(env: dict[str, str] | None = None) -> int:
    from src.config.settings import (  # noqa: PLC0415
        load_mssql_settings,
        load_publisher_settings,
        load_retry_settings,
    )
    from src.db.connection import get_connection  # noqa: PLC0415
    from src.db.freshness import server_now  # noqa: PLC0415

    env = dict(os.environ if env is None else env)
    grain = env.get("CAPTURE_GRAIN", "summary")
    records = read_records(env.get("FINPLAN_SYNC_JOURNAL", DEFAULT_JOURNAL_PATH))
    # Истина — регистр (вариант А): сбой чтения не должен превращать сторож в тихий зелёный —
    # передаём None, и `evaluate_watchdog` красит `fresh_register` как «регистр недоступен».
    register: list[datetime] | None
    try:
        register = fetch_accepted_as_of(load_publisher_settings(), grain=grain)
    except Exception as exc:  # noqa: BLE001 — любая недоступность = красный, а не падение без вердикта
        logger.error("Сторож: регистр не прочитан — %s: %s", type(exc).__name__, exc)
        register = None
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        now = server_now(conn)
        as_of = max(register) if register else None
        liveness, lag = probe_bi_for_watchdog(conn, as_of)
    verdict = evaluate_watchdog(
        records, now,
        register_as_of=register,
        liveness=liveness, lag=lag,
    )
    for c in verdict.checks:
        print(f"[{'КРАСНЫЙ' if c.status == 'failed' else 'ok'}] {c.name}: {c.detail}")
    return EXIT_WATCHDOG_RED if verdict.red else 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m src.capture.scheduled")
    parser.add_argument("command", choices=["run", "watchdog"])
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(run() if args.command == "run" else watchdog())


if __name__ == "__main__":
    main()
