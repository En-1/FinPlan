"""Выгрузка слепков по расписанию: ожидание батча BI, журнал моментов, сигнал, сторож (окно 109).

Не демон и не сервер (принцип VI): процесс запускается расписанием GitLab CI, делает своё и выходит.
Содержимое слепка не трогает — захват выполняет `finplan capture` как есть; здесь только
инфраструктура вокруг него.

## Готовность — измеренная, а не назначенная

Момент завершения батча плавает (наблюдения 08:09 / 08:17 / 08:29 / 08:31 / 08:34 / 09:02,
`docs/data-freshness.md`, `specs/006-operator-sheets/acceptance-operator-sheets.md`), поэтому расписание
стартует заведомо РАНЬШЕ самого раннего наблюдения и ждёт. Ждать надо двух разных вещей:

1. **Прихода** сегодняшнего батча (`wait_for_batch_arrival`) — здесь. Без этого шага проба стабильности
   (`readiness.stability_probe`) на раннем старте видит вчерашние данные, две пробы совпадают, и захват
   уходит по СМЕШАННОМУ срезу (принцип IX): документы свежие, агрегаты `.Итоги` вчерашние.
2. **Окончания** записи батча — уже есть: проба стабильности внутри `finplan capture`. Своего цикла не
   пишем.

## Коды возврата

0 — версия принята, момент в наблюдаемом окне · 17 — батч не пришёл до дедлайна (версия не создана,
предыдущая цела) · **30 — версия принята, но момент вышел за наблюдаемое окно** (сигнал; в CI это
`allow_failure: exit_codes: 30` — жёлтый job, а не красный: данные валидны, но время сдвинулось, и об этом
должны знать) · **31 — сторож красный** · остальное — код `finplan capture` без изменений.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time as dtime
from pathlib import Path
from typing import Any

from src.capture.model import CheckResult, ReadinessVerdict
from src.capture.readiness import Probe, propagation_lag_report, propagation_result, take_probe, timeliness_result
from src.config.source_registry import non_rollbackable_tables

logger = logging.getLogger("finplan")

EXIT_MOMENT_SIGNAL = 30
EXIT_WATCHDOG_RED = 31
EXIT_NOT_ARRIVED = 17  # тот же смысл, что у `CaptureNotReadyError`: «попробуй позже, версия не создана»

DEFAULT_JOURNAL_PATH = "out/sync-journal.jsonl"
JOURNAL_SCHEMA = 1

#: Наблюдаемое окно момента закрытия батча (время сервера BI, часы:минуты).
#:
#: Основание — замеры, а не желание: самое раннее 08:09 (`docs/data-freshness.md:266`), затем 08:17,
#: 08:29, 08:31, 08:34, самое позднее 09:02 (`readiness.py`, докстринг модуля). Границы — крайние
#: наблюдения с запасом ~15 минут в обе стороны: `08:00 … 09:15`. Это НЕ расписание запуска и не
#: обещание BI: выход за окно — повод СООБЩИТЬ, а не отказать. Окно переопределяется
#: `SYNC_WINDOW_FROM` / `SYNC_WINDOW_TO`, когда накопленный журнал покажет новую норму.
DEFAULT_WINDOW_FROM = dtime(8, 0)
DEFAULT_WINDOW_TO = dtime(9, 15)

#: Дедлайн ожидания прихода батча, минут. Расписание стартует в `07:30` (раньше самого раннего 08:09),
#: поэтому 120 минут доводят ожидание до 09:30 — после самого позднего наблюдения 09:02 с запасом.
#: По истечении: код 17, запись в журнал со статусом `not_arrived`, версия НЕ создаётся, предыдущая цела;
#: сторож (`watchdog`) увидит отсутствие свежей успешной записи.
DEFAULT_ARRIVAL_DEADLINE_MINUTES = 120.0
DEFAULT_ARRIVAL_INTERVAL_SECONDS = 60.0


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
        return self.status != "within"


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
    """Ждать, пока КАЖДАЯ не-откатываемая таблица-агрегат получит строку с `AdmInserted` сегодняшних суток.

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
) -> dict[str, Any]:
    """Запись суточного журнала: когда батч закрылся и чем это измерено.

    `batch_closed_at` — `as_of` версии: момент, до которого дожили все агрегаты (`as_of_source` называет
    правило). Измерено: приходом (`arrival`, ожидание) + пробой стабильности (`measured_by.stability`,
    число проб и время первой/последней). `status`: `ok` | `moment_signal` | `not_arrived` | `capture_failed`.
    """
    record: dict[str, Any] = {
        "schema": JOURNAL_SCHEMA,
        "recorded_at": recorded_at.isoformat(),
        "run_date": recorded_at.date().isoformat(),
        "status": status,
        "window": {"from": window.start.strftime("%H:%M"), "to": window.end.strftime("%H:%M")},
        "capture_exit_code": capture_exit_code,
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
                "arrival": "MAX(AdmInserted) не-откатываемых агрегатов >= начало серверных суток",
                "stability": {
                    "method": "две одинаковые пробы подряд (MAX(AdmInserted) + число строк)",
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
    liveness: CheckResult,
    lag: dict[str, Any],
) -> WatchdogVerdict:
    """Свести «расписание ходит» (журнал) и две пробы окна 106 в один вердикт.

    * **расписание ходит** — есть запись журнала за сегодняшнюю дату сервера; пустой журнал — красный, а не
      «пока нет данных» (тихий зелёный у сторожа хуже красного).
    * **живость** (`propagation_check`) — загрузчик BI пишет вообще; блокирующая проба окна 106.
    * **своевременность** (`propagation_timeliness` → `propagation_lag_report`) — сверх порога просрочки
      нет; раскрывающая проба окна 106. Здесь она красит сторож, но захват не останавливает.
    * **свежий успех** — за сегодня есть запись `ok`/`moment_signal`.
    """
    checks: list[CheckResult] = []
    today = now.date().isoformat()
    todays = [r for r in records if r.get("run_date") == today]
    last_txt = records[-1]["recorded_at"] if records else "нет записей"
    # Сверяем ДАТУ, а не возраст в часах: сторож идёт в 12:00, вчерашний прогон к этому часу старше
    # 26 ч, и допуск «30 ч» пропускал бы пропущенный день (ревью 109, круг 1, S1). Пустой журнал —
    # красный, а не «пока нет данных».
    checks.append(
        CheckResult(
            "schedule_alive", "passed" if todays else "failed",
            f"записей за {today}: {len(todays)}; последняя запись журнала: {last_txt}"
            + ("" if records else " — журнал пуст: расписание не ходило или журнал потерян"),
            facts={"records_today": len(todays)},
        )
    )
    good = [r for r in todays if r.get("status") in ("ok", "moment_signal")]
    checks.append(
        CheckResult(
            "fresh_success", "passed" if good else "failed",
            f"принятых захватов за {today}: {len(good)}"
            + ("" if good else " (нет ни одного: не пришёл батч, отказ захвата или расписание не ходило)"),
            facts={"accepted_today": len(good)},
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


# ── запуск ───────────────────────────────────────────────────────────────────────────────────────

_REQUIRED_PERIOD_ENV = {
    "--date1": "CAPTURE_DATE1",
    "--date2": "CAPTURE_DATE2",
    "--date3": "CAPTURE_DATE3",
    "--shipping-end1": "CAPTURE_SHIPPING_END1",
    "--shipping-end2": "CAPTURE_SHIPPING_END2",
}


def capture_argv(env: dict[str, str]) -> list[str]:
    """Аргументы `finplan capture` из переменных окружения. Отсутствие любого периода — исключение.

    Выражение периода — предмет отдельного решения (мандат 109, «Что точно не входит»), поэтому даты
    задаёт владелец переменными CI, а не код.
    """
    missing = [v for v in _REQUIRED_PERIOD_ENV.values() if not env.get(v)]
    if missing:
        raise SystemExit(f"Не заданы переменные периода: {', '.join(missing)}")
    argv = [sys.executable, "-m", "src.cli", "capture"]
    for flag, var in _REQUIRED_PERIOD_ENV.items():
        argv += [flag, env[var]]
    argv += ["--grain", env.get("CAPTURE_GRAIN", "summary")]
    if env.get("CAPTURE_PUBLISH") == "1":
        argv.append("--publish")
    return argv


def run(env: dict[str, str] | None = None) -> int:
    """Ожидание батча → `finplan capture` → запись журнала → сигнал."""
    from src.capture.store import LocalCaptureStore  # noqa: PLC0415
    from src.config.settings import load_capture_dir, load_mssql_settings, load_retry_settings  # noqa: PLC0415
    from src.db.connection import get_connection  # noqa: PLC0415

    env = dict(os.environ if env is None else env)
    argv = capture_argv(env)
    journal = env.get("FINPLAN_SYNC_JOURNAL", DEFAULT_JOURNAL_PATH)
    window = load_sync_window()
    grain = env.get("CAPTURE_GRAIN", "summary")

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

    store = LocalCaptureStore(load_capture_dir())
    before = store.latest(grain)  # type: ignore[arg-type]
    rc = subprocess.run(argv, check=False).returncode  # noqa: S603 — argv собран из своих констант и env
    if rc != 0:
        append_record(
            journal,
            build_record(recorded_at=now, status="capture_failed", arrival=arrival, window=window, capture_exit_code=rc),
        )
        return rc

    meta = store.latest(grain)  # type: ignore[arg-type]
    if meta is None:
        append_record(
            journal,
            build_record(recorded_at=now, status="capture_failed", arrival=arrival, window=window, capture_exit_code=1),
        )
        print("захват принят, но в каталоге нет версии — журнал без момента", file=sys.stderr)
        return 1
    version_is_new = before is None or (before.capture_id, before.as_of) != (meta.capture_id, meta.as_of)
    record = build_record(
        recorded_at=now, status="ok", arrival=arrival, window=window, meta=meta, capture_exit_code=0
    )
    # Идемпотентный повтор (`UNIQUE(as_of, grain)`) возвращает уже существующую версию: журнал берёт
    # «последнюю в каталоге», поэтому честно помечаем, создал ли её ЭТОТ прогон.
    record["version_is_new"] = version_is_new
    if record["deviation"]["status"] not in ("within", "not_applicable"):
        record["status"] = "moment_signal"
    append_record(journal, record)
    if record["status"] == "moment_signal":
        d = record["deviation"]
        print(
            f"СИГНАЛ: батч BI закрылся в {meta.as_of.time().isoformat(timespec='minutes')} — "
            f"вне наблюдаемого окна {window.start:%H:%M}–{window.end:%H:%M} ({d['status']}, на {d['minutes_outside']} мин). "
            "Время синхронизации сдвинулось; версия принята.",
            file=sys.stderr,
        )
        return EXIT_MOMENT_SIGNAL
    return 0


def watchdog(env: dict[str, str] | None = None) -> int:
    from src.config.settings import load_mssql_settings, load_retry_settings  # noqa: PLC0415
    from src.db.connection import get_connection  # noqa: PLC0415
    from src.db.freshness import server_now  # noqa: PLC0415

    env = dict(os.environ if env is None else env)
    records = read_records(env.get("FINPLAN_SYNC_JOURNAL", DEFAULT_JOURNAL_PATH))
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        now = server_now(conn)
        as_of = None
        for r in reversed(records):
            if r.get("as_of"):
                as_of = datetime.fromisoformat(r["as_of"])
                break
        liveness, lag = probe_bi_for_watchdog(conn, as_of)
    verdict = evaluate_watchdog(
        records, now,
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
