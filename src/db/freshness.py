"""Свежесть источников BI, момент данных `as_of` и проверка доезда движений (фича 003).

Рамка — принцип IX конституции: отчёт описывает ОДИН момент по оси `AdmInserted`.

Ключевые решения (обоснование — specs/003-edinyj-moment-as-of/research.md):
  * свежесть таблицы = `MAX(AdmInserted)`; ось `Период` (бизнес-дата) для отсечки НЕ годится —
    у части регистров легитимны движения с датами до 3024/3687 года (research §1, правило 8);
  * `as_of = MIN(свежесть)` считается **только по фактовым** таблицам: `MIN` по всем дал бы
    2026-04-27 (последняя правка `КлассификаторВидовПланов`) и любой прогон падал бы по порогу;
  * свежесть снимается **по одной таблице за запрос**: `UNION ALL` на 25 таблиц занимал 27–38 с и
    однажды получил deadlock от параллельно пишущего BI-загрузчика;
  * `MAX(AdmInserted)` — необходимый, но не достаточный индикатор: он не отличает «новых строк не
    было» от «загрузка встала», поэтому дополняется проверкой доезда (`propagation_check`).
"""

from __future__ import annotations

import logging
from datetime import date, datetime

import pyodbc

from src.config.source_registry import (
    BY_NAME,
    PROPAGATION_PAIRS,
    REGISTRY,
    PropagationPair,
    SourceTable,
)
from src.config.settings import AsOfThresholds
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause
from src.models.errors import FreshnessChangedError, FreshnessError, StaleDataError
from src.models.freshness import (
    AsOfDecision,
    AsOfPolicy,
    AsOfSource,
    PropagationResult,
    SourceFreshness,
    humanize_lag,
)

logger = logging.getLogger("finplan")

# Каденция «утренний батч» берётся ИЗ РЕЕСТРА (`SourceTable.cadence`), а не отдельным списком:
# реестр объявлен единственной точкой правды о таблицах, а второй список неизбежно разъехался бы.
DAILY_BATCH_TABLES: frozenset[str] = frozenset(
    t.name for t in REGISTRY if t.cadence == "daily"
)

_NOW_SQL = "SELECT SYSDATETIME() AS now_srv"


def server_now(conn: pyodbc.Connection) -> datetime:
    """Серверное «сейчас» БД-источника.

    Сравнивать `AdmInserted` с локальным временем клиента нельзя: часовые пояса машины прогона и
    сервера BI могут различаться, и пороги давности сработали бы ложно.
    """
    row = fetch_all(conn, _NOW_SQL)[0]
    now: datetime = row.now_srv
    return now


_SOFT_DELETE_SQL = """
SELECT TABLE_NAME AS name
FROM bigsoft5_bi_storage.INFORMATION_SCHEMA.COLUMNS
WHERE COLUMN_NAME = N'AdmDeleted'
"""


def soft_delete_tables(conn: pyodbc.Connection) -> frozenset[str]:
    """Таблицы, у которых ЕСТЬ колонка `AdmDeleted`.

    Список берётся из схемы, а не задаётся вторым реестром: колонка есть **не везде** — у табличных
    частей (`*.Товары`) и таблиц регистров есть, а у шапок документов (`Документы.Заявка`,
    `Документы.План`) и у справочников (`Справочники.Номенклатура`, `Склады`) её нет. Безусловный
    фильтр `AdmDeleted IS NULL` на таких таблицах падает с `Invalid column name` (найдено на живом
    прогоне при исправлении замечания code-review).
    """
    return frozenset(r.name for r in fetch_all(conn, _SOFT_DELETE_SQL))


def table_vintage(
    conn: pyodbc.Connection, table: str, soft_delete: frozenset[str] | None = None
) -> datetime | None:
    """`MAX(AdmInserted)`; `None` — таблица пуста (свежесть неопределима).

    Где колонка `AdmDeleted` есть — считаем по живым строкам (FR-027): иначе свежесть могла бы
    определяться мягко удалённой строкой, то есть `as_of` объявлял бы момент, которого в читаемых
    данных нет.
    """
    where = " WHERE AdmDeleted IS NULL" if soft_delete and table in soft_delete else ""
    row = fetch_all(
        conn,
        f"SELECT MAX(AdmInserted) AS vintage FROM bigsoft5_bi_storage.dbo.[{table}]{where}",
    )[0]
    vintage: datetime | None = row.vintage
    return vintage


def snapshot(
    conn: pyodbc.Connection, registry: tuple[SourceTable, ...] = REGISTRY
) -> tuple[SourceFreshness, ...]:
    """Снять свежесть всех таблиц реестра (FR-001).

    `measured_at` берётся **после** обхода таблиц: замер идёт ~20 с, и таблица, догрузившаяся в это
    окно, дала бы `vintage > measured_at` (это ловилось валидацией `SourceFreshness` как «ошибка
    данных источника», хотя источник исправен). Итоговый момент замера — конец обхода, поэтому
    отставание считается консервативно (не занижается).
    """
    soft_delete = soft_delete_tables(conn)
    vintages = {src.name: table_vintage(conn, src.name, soft_delete) for src in registry}
    measured_at = server_now(conn)
    result: list[SourceFreshness] = []
    for src in registry:
        result.append(
            SourceFreshness(
                table=src.name,
                kind=src.kind,
                vintage=vintages[src.name],
                measured_at=measured_at,
                blocks=src.blocks,
                in_as_of=src.in_as_of,
                load_mode=src.load_mode,
                note=src.note,
            )
        )
    logger.info(
        "Свежесть снята: таблиц=%d (фактовых=%d), момент замера=%s",
        len(result),
        sum(1 for f in result if f.in_as_of),
        measured_at,
    )
    return tuple(result)


def decide_as_of(
    freshness: tuple[SourceFreshness, ...],
    policy: AsOfPolicy,
    thresholds: AsOfThresholds,
    cli_as_of: datetime | None = None,
    period_end: date | None = None,
) -> AsOfDecision:
    """Вычислить момент данных прогона и проверить его пригодность (FR-001…FR-005, FR-018, FR-019).

    `period_end` — правая граница запрашиваемого периода отчёта (`--date3`): отчитываться за период,
    данных по которому в BI ещё нет, нельзя.
    """
    measured_at = freshness[0].measured_at if freshness else datetime.min
    warnings: list[str] = []

    if policy == "latest":
        warnings.append(
            "НЕСОГЛАСОВАННЫЙ СРЕЗ — политика latest: источники не выровнены по as_of, "
            "результат годен только для диагностики и не может использоваться для планирования"
        )
        return AsOfDecision(
            policy="latest",
            as_of=None,
            source="none",
            measured_at=measured_at,
            freshness=freshness,
            warnings=tuple(warnings),
        )

    fact = [f for f in freshness if f.in_as_of]
    if not fact:
        raise FreshnessError("В реестре нет фактовых таблиц — as_of вычислить невозможно")

    empty = [f.table for f in fact if f.vintage is None]
    if empty:
        raise FreshnessError(
            "Свежесть фактовых таблиц неопределима (таблицы пусты): "
            + ", ".join(sorted(empty))
            + ". Молча считать их свежими нельзя — прогон остановлен (FR-005)"
        )

    vintages = {f.table: f.vintage for f in fact if f.vintage is not None}
    min_vintage = min(vintages.values())

    source: AsOfSource
    if cli_as_of is not None:
        if cli_as_of > min_vintage:
            raise FreshnessError(
                f"Переданный --as-of {cli_as_of} новее минимальной свежести фактовых таблиц "
                f"{min_vintage}: часть данных на этот момент ещё не загружена в BI"
            )
        as_of = cli_as_of
        source = "cli"
    else:
        as_of = min_vintage
        source = "min_fact"

    limiting = tuple(sorted(t for t, v in vintages.items() if v == min_vintage))

    lag_seconds = int((measured_at - as_of).total_seconds())
    if lag_seconds > thresholds.error_hours * 3600:
        raise StaleDataError(
            f"as_of {as_of} старше порога отказа ({thresholds.error_hours} ч): отставание "
            f"{humanize_lag(lag_seconds)}. Отставшие таблицы: {', '.join(limiting)}"
        )
    if lag_seconds > thresholds.warn_hours * 3600:
        warnings.append(
            f"as_of отстаёт на {humanize_lag(lag_seconds)} — больше порога предупреждения "
            f"({thresholds.warn_hours} ч). Отставшие таблицы: {', '.join(limiting)}"
        )

    if period_end is not None and as_of.date() < period_end:
        raise StaleDataError(
            f"as_of {as_of.date()} раньше границы запрашиваемого периода {period_end}: "
            "отчитываться за период, данных по которому в BI ещё нет, нельзя (FR-019)"
        )

    # Остаточная несогласованность снимков. Таблицу-снимок нельзя откатить к as_of: у всех её строк
    # одно значение AdmInserted, и условие `<= as_of` обнулило бы её целиком. Поэтому снимок читается
    # целиком, а если его момент новее as_of — это остаточное расхождение, которое MUST быть раскрыто,
    # а не скрыто (принцип V). Величина — минуты (снимки 08:16–08:17 против as_of 08:09 на замере №4),
    # против часов и суток до фичи, но замалчивать её нельзя.
    residual = tuple(
        f"{f.table} (снимок {f.vintage:%Y-%m-%d %H:%M:%S}, +{humanize_lag(int((f.vintage - as_of).total_seconds()))})"
        for f in fact
        if f.load_mode == "snapshot" and f.vintage is not None and f.vintage > as_of
    )
    if residual:
        warnings.append(
            "ОСТАТОЧНАЯ НЕСОГЛАСОВАННОСТЬ: таблицы-снимки новее as_of и не могут быть откачены "
            "(перезаписываются целиком, отсечка обнулила бы их): " + "; ".join(residual)
        )

    daily = tuple(t for t in limiting if t in DAILY_BATCH_TABLES)
    if daily:
        warnings.append(
            "as_of = утренний батч, внутридневные изменения не учтены. "
            "as_of опустили таблицы суточной каденции: " + ", ".join(daily) + ". "
            "Это осознанный обмен «свежесть → согласованность» (принято владельцем, FR-031)"
        )

    logger.info(
        "as_of=%s (source=%s, отставание %s), ограничивают: %s",
        as_of, source, humanize_lag(lag_seconds), ", ".join(limiting),
    )
    return AsOfDecision(
        policy="strict",
        as_of=as_of,
        source=source,
        measured_at=measured_at,
        freshness=freshness,
        limiting_tables=limiting,
        warnings=tuple(warnings),
    )


def recheck(
    conn: pyodbc.Connection,
    freshness_start: tuple[SourceFreshness, ...],
    registry: tuple[SourceTable, ...] = REGISTRY,
) -> tuple[SourceFreshness, ...]:
    """Повторный замер на финише прогона (FR-020, REQ-9).

    **Уточнение требования по факту реализации.** Буквальное «свежесть изменилась → результат
    невалиден» неработоспособно на живой BI: документы догружаются каждые несколько минут, а прогон
    длится минуты — любой прод-прогон падал бы всегда. При этом само требование избыточно там, где
    работает отсечка: строки, приехавшие позже `as_of`, в расчёт **не попали** — именно это и делает
    прогон воспроизводимым. Поэтому невалидным результат объявляется в двух случаях, когда отсечка
    НЕ защищает:

    1. **Изменился момент таблицы-снимка** — снимок читается целиком (отсечка к нему не применяется),
       поэтому его перестроение во время прогона реально смешивает данные: часть блоков посчитана до
       перестроения, часть после.
    2. **Свежесть фактовой таблицы «поехала назад»** — данные исчезли или таблица перезалита; тогда
       объявленный `as_of` больше не описывает то, что было прочитано.

    Обычные догрузки в инкрементальные таблицы фиксируются в `freshness_end` (идут в аудит), но
    прогон не роняют. Отклонение от буквы REQ-9 зафиксировано в specs/003-*/research.md §11.
    """
    freshness_end = snapshot(conn, registry)
    before = {f.table: f for f in freshness_start}

    rebuilt_snapshots: list[str] = []
    moved_back: list[str] = []
    arrived: list[str] = []
    for f in freshness_end:
        prev = before.get(f.table)
        if prev is None or prev.vintage == f.vintage:
            continue
        if f.load_mode == "snapshot" and f.in_as_of:
            rebuilt_snapshots.append(f.table)
        elif (
            f.in_as_of
            and prev.vintage is not None
            and (f.vintage is None or f.vintage < prev.vintage)
        ):
            moved_back.append(f.table)
        else:
            arrived.append(f.table)

    if rebuilt_snapshots or moved_back:
        reasons = []
        if rebuilt_snapshots:
            reasons.append(
                "перестроены таблицы-снимки (читаются целиком, отсечка их не защищает): "
                + ", ".join(sorted(rebuilt_snapshots))
            )
        if moved_back:
            reasons.append(
                "свежесть уехала назад (данные исчезли или таблица перезалита): "
                + ", ".join(sorted(moved_back))
            )
        raise FreshnessChangedError(
            "Данные изменились во время прогона так, что отсечка по as_of не защищает — "
            "результат невалиден, требуется повтор. " + "; ".join(reasons)
        )

    if arrived:
        logger.info(
            "Во время прогона догрузились (отсечкой по as_of отфильтрованы, результат валиден): %s",
            ", ".join(sorted(arrived)),
        )
    return freshness_end


def _cut_for(table: str, as_of: datetime | None) -> datetime | None:
    """`as_of` для таблицы или `None`, если отсечка к ней не применяется.

    Решение принимается **по реестру** (`SourceTable.cutoff`), а не по «`as_of` задан». Иначе отсечка
    навешивалась бы и на таблицу-снимок, чей единственный `AdmInserted` заведомо новее `as_of`, —
    запрос всегда возвращал бы 0 строк (найдено на code-review).
    """
    src = BY_NAME.get(table)
    if src is None or not src.cutoff:
        return None
    return as_of


def _fresh_posted_documents(
    conn: pyodbc.Connection, document: str, as_of: datetime | None, sample_size: int
) -> list[tuple[bytes, datetime]]:
    """Свежие проведённые документы (по `AdmInserted`), не новее `as_of`.

    Фильтра `AdmDeleted IS NULL` здесь нет **по факту схемы**: у шапок документов в BI такой колонки
    нет (проверено: `AdmDeleted` есть у `*.Товары` и таблиц регистров, но не у `Документы.Заявка` /
    `Документы.План` / `Документы.УстановкаМестаХраненияСерийНоменклатуры`). Мягкое удаление шапок BI
    не отслеживает, поэтому источника ложного `lag` из-за удалённых документов тут не возникает.
    """
    rows = fetch_all(
        conn,
        f"SELECT TOP {int(sample_size)} Ссылка AS ref, AdmInserted AS ins "
        f"FROM bigsoft5_bi_storage.dbo.[{document}] "
        f"WHERE Проведен = 0x01"
        f"{as_of_clause(_cut_for(document, as_of), '')} ORDER BY AdmInserted DESC",
        (),
    )
    return [(bytes(r.ref), r.ins) for r in rows]


def _movements_exist(
    conn: pyodbc.Connection, pair: PropagationPair, refs: list[bytes]
) -> set[bytes]:
    """Ссылки документов, чьи движения (или строки агрегата) присутствуют в регистре.

    Регистр читается **без отсечки по `as_of`** — сознательно. Проверка доезда отвечает на вопрос
    «доехали ли движения вообще / не встала ли загрузка», то есть о ТЕКУЩЕМ состоянии регистра, а не о
    состоянии на объявленный момент. С отсечкой она давала бы `lag` там, где движения приехали
    штатным батчем всего на несколько минут позже `as_of`, — то есть измеряла бы отсечку, а не
    выгрузку. Отсечка остаётся только на выборке документов: берём те, что уже были в BI на `as_of`,
    и спрашиваем, доехали ли их движения к настоящему моменту.
    """
    if not refs:
        return set()
    placeholders = ", ".join("?" for _ in refs)
    if pair.tref is not None:
        column, extra = "Регистратор", "AND Регистратор_TRef = ?"
        params: tuple[object, ...] = (*refs, pair.tref)
    else:
        # У РазмещениеВПланы/ОстаткиПланов Регистратора нет — доезд виден по колонке документа.
        column, extra = pair.register_document_column or "План", ""
        params = tuple(refs)
    rows = fetch_all(
        conn,
        f"SELECT DISTINCT {column} AS ref FROM bigsoft5_bi_storage.dbo.[{pair.register}] "
        f"WHERE {column} IN ({placeholders}) {extra} AND AdmDeleted IS NULL",
        params,
    )
    return {bytes(r.ref) for r in rows}


def propagation_check(
    conn: pyodbc.Connection,
    as_of: datetime | None,
    pairs: tuple[PropagationPair, ...] = PROPAGATION_PAIRS,
) -> tuple[PropagationResult, ...]:
    """Проверить доезд движений по свежим проведённым документам (FR-021, FR-022).

    `MAX(AdmInserted)` не отличает «новых строк не было» от «загрузка встала»; наличие движений по
    свежим документам отличает. Статус `no_data` (свежих документов нет) НЕ считается `ok`.
    """
    results: list[PropagationResult] = []
    for pair in pairs:
        docs = _fresh_posted_documents(conn, pair.document, as_of, pair.sample_size)
        refs = [ref for ref, _ in docs]
        arrived = _movements_exist(conn, pair, refs)
        missing = [ins for ref, ins in docs if ref not in arrived]
        results.append(
            PropagationResult(
                document=pair.document,
                register=pair.register,
                documents_checked=len(docs),
                documents_with_movements=len(arrived),
                oldest_missing=min(missing) if missing else None,
            )
        )
    for r in results:
        logger.info(
            "Доезд %s → %s: %d/%d, статус %s",
            r.document, r.register, r.documents_with_movements, r.documents_checked, r.status,
        )
    return tuple(results)
