"""Движок исполнения зерён поезда: параллельно или последовательной цепочкой (М3, фича 011).

Модуль — чистая оречестрация процессов и не знает семантики поезда (журнал, статусы, коды):
зерна передаются задачами (имя, argv, путь журнала), завершение каждого зерна отдаётся
коллбэку `on_complete` — он пишет запись журнала и возвращает, упало ли зерно; движок после
коллбэка печатает вывод зерна цельным блоком. Коды возврата и правило «худшего из зерён» —
у вызывающего (`scheduled`), здесь только механика:

- **Параллельная политика** (режим поезда после М3, env `TRAIN_PARALLEL`): все задачи
  запускаются подряд — старты предшествуют любому завершению; падение одного зерна не
  останавливает остальных (зерна порознь аварийно-безопасны, контракт регистра §4.4–§4.7).
- **Последовательная политика** (`TRAIN_PARALLEL=0`, откат без правки кода): запусти одно —
  дождись — запусти следующее; зерно, чей `on_complete` вернул «упало», останавливает запуск
  последующих (ранняя семантика цепочки до М3).
- **Таймаут зерна** (`TRAIN_GRAIN_TIMEOUT_MINUTES`, ≤0 — выключен): превысившее зерно
  принудительно завершается (`kill`), результат несёт `timed_out=True`; остальные зерна
  продолжают работу. Внешняя граница остаётся потолком CI-джобы (6 ч).

Вывод зерна: stdout+stderr процесса пишутся в файл задачи (`log_path`); в stdout поезда зерно
попадает ТОЛЬКО эхо-блоком при завершении — одновременная запись нескольких процессов в один
поток исключена по построению, строки разных зерён не переплетаются (формат вывода зерна не
меняется — строки времени фаз/групп М4 проходят дословно).

Poll-цикл (интервал 1 с) вместо `wait()` по порядку: момент завершения зерна — фактический
(`poll` увидел), а не «когда до него дошла очередь ожидания»; записи журнала идут в порядке
завершения. Ожидание одного зерна десятками минут — 2–3 тыс. итераций, нагрузка пренебрежима.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

#: Интервал опроса процессов, с. Не таймаут: завершение замечается с точностью до интервала.
POLL_INTERVAL_SECONDS = 1.0


@dataclass(frozen=True)
class GrainTask:
    """Задача зерна поезда: чем запустить и куда писать вывод.

    `name` — метка зерна в журналах поезда (summary/balances/sales); `log_path` — файл, в который
    перенаправляются stdout и stderr процесса зерна (перезаписывается каждым прогоном).
    """

    name: str
    argv: list[str]
    log_path: Path


@dataclass
class _Active:
    """Запущенное зерно внутри движка: процесс, старт и признак таймаута."""

    proc: subprocess.Popen[bytes]
    launched_monotonic: float
    timed_out: bool = False


@dataclass
class GrainResult:
    """Завершённое зерно: код, длительность, был ли убит по таймауту.

    `rc` — фактический код возврата процесса (после `kill` — код завершения убитого процесса);
    семантику кода (вклад в итоговый код поезда) определяет вызывающий, не движок.
    """

    task: GrainTask
    rc: int
    timed_out: bool
    launched_monotonic: float
    finished_monotonic: float

    @property
    def duration_seconds(self) -> float:
        return max(0.0, self.finished_monotonic - self.launched_monotonic)


def format_duration(seconds: float) -> str:
    """Длительность зерна в человекочитаемом виде M:SS (для меток эха и сводки)."""
    total = int(round(seconds))
    return f"{total // 60}:{total % 60:02d}"


def _launch(task: GrainTask) -> _Active:
    """Запустить процесс зерна с выводом в его журнал-файл; вернуть активное состояние.

    Родитель закрывает свою копию дескриптора сразу после запуска: файл принадлежит процессу
    зерна, эхо читает его по пути. Зерна дочерних процессов не порождают (захват — один python,
    httpx-клиент внутри), `kill` адресата достаточен.
    """
    task.log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(task.log_path, "wb") as log_file:
        proc = subprocess.Popen(task.argv, stdout=log_file, stderr=subprocess.STDOUT)  # noqa: S603 — argv собран билдерами поезда
    return _Active(proc=proc, launched_monotonic=time.monotonic())


def _echo_grain_log(result: GrainResult) -> None:
    """Напечатать вывод завершившегося зерна цельным блоком с метками (FR-004/FR-005).

    Блок = заголовок (имя, rc, длительность, признак таймаута) + содержимое файла зерна дословно
    + закрывающая строка. Читается поверх байтов зерна (utf-8, замена невозможного — как
    `errors="replace"` у зерна в `cli.py`), чтобы чужой мусор в файле не ронял поезд на печати.
    """
    note = ", таймаут" if result.timed_out else ""
    header = f"━━━ {result.task.name}: вывод зерна (rc={result.rc}{note}, {format_duration(result.duration_seconds)}) ━━━"
    try:
        text = result.task.log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:  # noqa: BLE001 — поезд обязан доложить о зерне даже без его файла
        text = f"(журнал зерна не читается: {exc})"
    print(header, flush=True)
    sys.stdout.write(text)
    if text and not text.endswith("\n"):
        sys.stdout.write("\n")
    print(f"━━━ {result.task.name}: конец вывода ━━━", flush=True)


def duplicate_names(items: Sequence[GrainTask | str]) -> list[str]:
    """Имена, встречающиеся больше одного раза (в порядке первого повтора).

    Имя — ключ активных зерён и результатов (`active`/`results`): повтор молча выталкивает первый
    процесс из опроса (зомби до выхода поезда), оба зерна пишут в один журнал. Движок отказывает
    по ней до запуска (по задачам), поезд (`scheduled`) — той же функцией по одним именам (они
    известны из окружения до ожидания батча) называет ручки конфигурации.
    """
    names = [item if isinstance(item, str) else item.name for item in items]
    seen: set[str] = set()
    repeated: list[str] = []
    for name in names:
        if name in seen and name not in repeated:
            repeated.append(name)
        seen.add(name)
    return repeated


def _kill_active(active: dict[str, tuple[GrainTask, _Active]]) -> None:
    """Убить и дождаться все активные зерна — уборка при исключении/прерывании.

    Сначала все `kill`, затем все `wait`: процессы умирают параллельно, а не по очереди. `wait`
    обязателен: на POSIX недожданный ребёнок остаётся зомби до выхода родителя. `kill` уже
    завершившегося процесса — пустая операция (`Popen.send_signal` смотрит на `poll`).
    """
    for _task, state in active.values():
        state.proc.kill()
    for _task, state in active.values():
        state.proc.wait()


def run_grain_tasks(
    tasks: Sequence[GrainTask],
    *,
    parallel: bool,
    timeout_minutes: float | None,
    on_complete: Callable[[GrainResult], bool],
) -> list[GrainResult]:
    """Исполнить зерна поезда; вернуть результаты в порядке задач (не завершения).

    `on_complete` вызывается из этого потока в момент завершения каждого зерна (порядок —
    завершения): пишет запись журнала и возвращает, упало ли зерно. В последовательной политике
    «упало» останавливает запуск последующих задач (уже запущенные дорабатывают — в этой политике
    их нет по построению); в параллельной возвращаемое значение игнорируется — все зерна
    запускаются до любого завершения и дорабатывают независимо.

    `timeout_minutes` — потолок одного зерна (мин); `None` или `≤ 0` — выключен. Превысившее зерно
    убивается (`kill`), `on_complete` получает результат с `timed_out=True`; остальные зерна
    продолжают работу.

    Уборка (окно 162, review 161): при исключении (`on_complete` — падение записи журнала,
    `_launch` — `OSError`) или прерывании (Ctrl+C в `poll`/`sleep`) все ещё активные зерна
    убиваются и дожидаются (`kill` → `wait`), исключение перебрасывается наружу — поезд не
    оставляет тяжёлые вычитки жить дальше себя (регресс против `subprocess.run` до М3).

    Имена задач должны быть уникальны: повтор — `ValueError` до любого запуска (иначе
    `active[name]` молча затирает первый процесс — зомби, общий файл журнала).
    """
    repeated = duplicate_names(tasks)
    if repeated:
        raise ValueError(
            f"имена задач зерён должны быть уникальны — повторяются: {repeated}; "
            f"все имена: {[task.name for task in tasks]}. Зерна не запускались"
        )
    timeout_seconds = timeout_minutes * 60.0 if timeout_minutes and timeout_minutes > 0 else None
    pending: list[GrainTask] = list(tasks)
    active: dict[str, tuple[GrainTask, _Active]] = {}
    results: dict[str, GrainResult] = {}
    chain_stopped = False

    try:
        while active or (pending and not chain_stopped):
            # 1. Политика запуска: параллельная стартует всё подряд; последовательная — по одному.
            if parallel:
                while pending:
                    task = pending.pop(0)
                    active[task.name] = (task, _launch(task))
                    print(f"зерно {task.name}: старт (журнал: {task.log_path})", flush=True)
            elif not active and pending:
                task = pending.pop(0)
                active[task.name] = (task, _launch(task))
                print(f"зерно {task.name}: старт (журнал: {task.log_path})", flush=True)

            # 2. Таймауты: убить превысившие (rc подберёт poll — процесс мёртв).
            if timeout_seconds is not None:
                for _task, state in active.values():
                    if not state.timed_out and time.monotonic() - state.launched_monotonic > timeout_seconds:
                        state.timed_out = True
                        state.proc.kill()

            # 3. Завершения: poll замечает код; запись журнала (on_complete) и эхо — НЕМЕДЛЕННО при
            #    обнаружении (момент завершения зерна — фактический, не «когда дошла очередь»);
            #    «упало» в последовательной политике останавливает цепочку.
            for name, (_task, state) in list(active.items()):
                rc = state.proc.poll()
                if rc is None:
                    continue
                task, state = active.pop(name)
                result = GrainResult(
                    task=task, rc=rc, timed_out=state.timed_out,
                    launched_monotonic=state.launched_monotonic,
                    finished_monotonic=time.monotonic(),
                )
                results[name] = result
                failed = on_complete(result)
                _echo_grain_log(result)
                if failed and not parallel:
                    chain_stopped = True

            # 4. Ждать, только если есть кого ждать/запускать.
            if active or (pending and not chain_stopped):
                time.sleep(POLL_INTERVAL_SECONDS)

    finally:
        # Уборка при исключении (`on_complete` — падение записи журнала, `_launch` — OSError) и
        # прерывании (Ctrl+C в poll/sleep): запущенные зерна не переживают поезд. На нормальном
        # выходе `active` пуст по построению цикла — блок ничего не делает.
        _kill_active(active)

    return [results[task.name] for task in tasks if task.name in results]
