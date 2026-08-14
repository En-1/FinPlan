"""Классификация источников по трём классам — измерением, а не «на глаз» (FR-033, REQ-A1).

Класс таблицы (`incremental` | `snapshot` | `upsert_aggregate`) определяет, отсекается ли она к `as_of`
и участвует ли её момент в `MAX` при расчёте `as_of` (правило 12 docs/data-freshness.md). Ошибка в
классе не видна по числам: снимок с отсечкой молча обнуляется, upsert-агрегат с отсечкой молча теряет
бакеты текущего батча (замерено: +1 371 шт роста B6). Поэтому объявленный в реестре класс **сверяется с
измеренным**: `python -m src.cli classify-sources`.

## Почему признака «строки мутируют» недостаточно

Замер 2026-08-06: у `Документы.Заявка` 2 520 816 строк из 2 572 432 (98 %) имеют
`AdmUpdated > AdmInserted`, у `Документы.Заявка.Товары` — 26 075 010 из 26 319 313. В BI «мутирует на
месте» практически всё, поэтому мутация сама по себе класс не определяет. Различает классы **природа
строки**:

* у документа строка — **объект**: её исключение отсечкой теряет объект, но не разрушает агрегат, а
  прошлое состояние объекта нам и не нужно — нужен факт «на `as_of` он был таким»;
* у `.Итоги`/`.Обороты` строка — **бакет периода**: её исключение обнуляет итог за период, а прошлого
  значения ресурса в BI нет, поэтому отсечка не откатывает, а искажает.

Отсюда критерий: `upsert_aggregate` требует **обоих** признаков — таблица является агрегатом регистра
(по имени: суффикс `.Итоги` / `.Обороты` — это факт схемы 1С, а не догадка) **и** её строки мутируют.
Обновления за закрытые периоды измеряются как подтверждающий признак и печатаются: именно они
доказывают, что загрузчик переписывает историю, а не только дописывает свежий батч.

## Почему не на каждом прогоне

Метрики требуют полного сканирования (`COUNT(DISTINCT AdmInserted)` по 26 млн строк — 7,4 с на замере),
а класс меняется только при смене поведения загрузчика BI. Прод-прогон печатает класс из реестра;
сверка с реальностью — отдельная команда, её место в приёмке (`quickstart.md`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

import pyodbc

from src.config.source_registry import REGISTRY, SourceTable
from src.db.connection import fetch_all
from src.db.cutoff import touch_expression
from src.models.errors import SourceClassError
from src.models.freshness import LoadMode

logger = logging.getLogger("finplan")

#: Суффиксы таблиц-агрегатов регистров 1С: строка такой таблицы — бакет периода, а не объект.
AGGREGATE_SUFFIXES: tuple[str, ...] = (".Итоги", ".Обороты")

#: «Закрытый период» — старше этого числа суток от момента замера.
CLOSED_PERIOD_DAYS = 30
#: «Обновлено недавно» — в пределах этого числа часов от момента замера.
RECENT_UPDATE_HOURS = 24


def is_aggregate_name(table: str) -> bool:
    """Является ли таблица агрегатом регистра (по имени — факт схемы 1С)."""
    return table.endswith(AGGREGATE_SUFFIXES)


@dataclass(frozen=True)
class SourceMetrics:
    """Измеренные признаки одной таблицы (см. `classify`)."""

    table: str
    rows: int
    distinct_inserted: int
    updated_in_place: int
    is_aggregate: bool
    closed_period_updated_recently: int | None = None
    vintage: datetime | None = None
    last_touch: datetime | None = None

    @property
    def updated_share(self) -> float:
        return self.updated_in_place / self.rows if self.rows else 0.0


def classify(metrics: SourceMetrics) -> LoadMode:
    """Класс загрузки по измеренным признакам (чистая функция — тестируется без БД).

    Порядок проверок значим: снимок распознаётся первым, потому что агрегат-снимок (`.Итоги` с одним
    `AdmInserted`) — это именно снимок: он перезаписывается целиком, а не обновляется по бакетам.
    """
    if metrics.rows == 0:
        raise SourceClassError(
            f"{metrics.table}: таблица пуста — класс загрузки неопределим. Молча считать её "
            "инкрементальной нельзя: от класса зависят отсечка и as_of (FR-033)"
        )
    # Оговорка: критерий считается по ЖИВЫМ строкам. Теоретически таблица, у которой после массового
    # мягкого удаления остался один батч живых строк, будет объявлена снимком; на практике это видно по
    # соседним метрикам (строк мало, мутаций нет) и роняет команду как расхождение с реестром — то есть
    # приводит к разбору, а не к тихой смене поведения отсечки.
    if metrics.distinct_inserted <= 1:
        return "snapshot"
    if metrics.is_aggregate and metrics.updated_in_place > 0:
        return "upsert_aggregate"
    return "incremental"


@dataclass(frozen=True)
class ClassificationCheck:
    """Сверка объявленного в реестре класса с измеренным."""

    table: str
    declared: LoadMode
    measured: LoadMode
    metrics: SourceMetrics

    @property
    def ok(self) -> bool:
        return self.declared == self.measured


_PERIOD_SQL = """
SELECT TABLE_NAME AS name
FROM bigsoft5_bi_storage.INFORMATION_SCHEMA.COLUMNS
WHERE COLUMN_NAME = N'Период' AND TABLE_SCHEMA = N'dbo'
"""


def period_tables(conn: pyodbc.Connection) -> frozenset[str]:
    """Таблицы с колонкой `Период` — только по ним измеримы обновления за закрытые периоды."""
    return frozenset(r.name for r in fetch_all(conn, _PERIOD_SQL))


def measure(
    conn: pyodbc.Connection,
    table: str,
    *,
    soft_delete: frozenset[str],
    has_period: bool,
    has_update_time: bool = True,
) -> SourceMetrics:
    """Снять признаки одной таблицы. Тяжёлый запрос (полное сканирование) — не для прод-прогона.

    `has_update_time` берётся из схемы (`freshness.update_time_tables`): у таблицы без колонок
    `AdmUpdated`/`AdmUpdatedEx` запрос иначе падал бы сырым `Invalid column name` вместо объясняющего
    сообщения. Мутации у такой таблицы неизмеримы (`updated_in_place = 0`), и это честно означает
    «инкрементальная»: переписывать значения на месте, не отмечая этого, BI по такой схеме не может.
    """
    where = " WHERE AdmDeleted IS NULL" if table in soft_delete else ""
    closed = (
        f", SUM(CASE WHEN Период < DATEADD(day, -{CLOSED_PERIOD_DAYS}, SYSDATETIME()) "
        f"AND AdmUpdated >= DATEADD(hour, -{RECENT_UPDATE_HOURS}, SYSDATETIME()) "
        "THEN 1 ELSE 0 END) AS closed_recent"
        if has_period and has_update_time
        else ", CAST(NULL AS int) AS closed_recent"
    )
    mutations = (
        "SUM(CASE WHEN AdmUpdated > AdmInserted THEN 1 ELSE 0 END) AS updated_in_place, "
        f"MAX({touch_expression('')}) AS last_touch"
        if has_update_time
        else "CAST(0 AS int) AS updated_in_place, MAX(AdmInserted) AS last_touch"
    )
    row = fetch_all(
        conn,
        "SELECT COUNT(*) AS rows_live, COUNT(DISTINCT AdmInserted) AS distinct_ins, "
        f"{mutations}, MAX(AdmInserted) AS vintage{closed} "
        f"FROM bigsoft5_bi_storage.dbo.[{table}]{where}",
    )[0]
    return SourceMetrics(
        table=table,
        rows=int(row.rows_live or 0),
        distinct_inserted=int(row.distinct_ins or 0),
        updated_in_place=int(row.updated_in_place or 0),
        is_aggregate=is_aggregate_name(table),
        closed_period_updated_recently=(
            None if row.closed_recent is None else int(row.closed_recent)
        ),
        vintage=row.vintage,
        last_touch=row.last_touch,
    )


def verify_registry(
    conn: pyodbc.Connection, registry: tuple[SourceTable, ...] = REGISTRY
) -> tuple[ClassificationCheck, ...]:
    """Измерить класс каждой фактовой таблицы и сверить с реестром (FR-033).

    Справочники-измерения не проверяются: они не отсекаются и не входят в `as_of`, поэтому их класс на
    числа не влияет, а полное сканирование `Справочники.Номенклатура` стоило бы минуты.
    """
    from src.db.freshness import soft_delete_tables, update_time_tables

    soft_delete = soft_delete_tables(conn)
    with_period = period_tables(conn)
    with_update_time = update_time_tables(conn)
    checks: list[ClassificationCheck] = []
    for src in registry:
        if not src.in_as_of:
            continue
        metrics = measure(
            conn, src.name, soft_delete=soft_delete, has_period=src.name in with_period,
            has_update_time=src.name in with_update_time,
        )
        checks.append(
            ClassificationCheck(
                table=src.name,
                declared=src.load_mode,
                measured=classify(metrics),
                metrics=metrics,
            )
        )
    return tuple(checks)


def render(checks: tuple[ClassificationCheck, ...]) -> str:
    """Таблица «объявлено / измерено / признаки» для вывода команды `classify-sources`."""
    lines = [
        "=== Классификация источников (объявлено vs измерено) ===",
        f"{'таблица':<62} {'объявлено':<17} {'измерено':<17} {'строк':>10} "
        f"{'разл.Ins':>9} {'мутир.':>8} {'закр.период':>12}  вердикт",
    ]
    for c in sorted(checks, key=lambda c: (c.ok, c.table)):
        m = c.metrics
        closed = "—" if m.closed_period_updated_recently is None else str(
            m.closed_period_updated_recently
        )
        lines.append(
            f"{c.table:<62} {c.declared:<17} {c.measured:<17} {m.rows:>10} "
            f"{m.distinct_inserted:>9} {m.updated_share:>7.0%} {closed:>12}  "
            + ("ok" if c.ok else "РАСХОЖДЕНИЕ")
        )
    return "\n".join(lines)


def assert_classification(checks: tuple[ClassificationCheck, ...]) -> None:
    """Расхождение «объявлено ≠ измерено» — отказ: от класса зависят отсечка и `as_of` (FR-033)."""
    bad = [c for c in checks if not c.ok]
    if not bad:
        logger.info("Классификация источников: совпадает с реестром (%d таблиц)", len(checks))
        return
    raise SourceClassError(
        "Класс загрузки в реестре не совпадает с измеренным — отсечка и as_of построены на неверном "
        "предположении: "
        + "; ".join(f"{c.table}: объявлено {c.declared}, измерено {c.measured}" for c in bad)
    )
