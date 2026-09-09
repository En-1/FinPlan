"""Свежесть источников BI, момент данных `as_of` и проверка доезда движений (фича 003).

Рамка — принцип IX конституции: отчёт описывает ОДИН момент по оси времени загрузки/изменения.

Ключевые решения (обоснование — specs/003-edinyj-moment-as-of/research.md и plan.md → B1–B3):
  * у таблицы снимаются ДВЕ метки: `vintage = MAX(AdmInserted)` (когда загружены строки) и
    `last_touch = MAX(COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted))` (когда их касались). Решения
    принимаются по `watermark = last_touch or vintage` — по той же оси, по которой идёт отсечка;
  * **`as_of = MAX(watermark)` по НЕ-откатываемым фактовым** (снимки + upsert-агрегаты). Правило
    `as_of = MIN` **ОТМЕНЕНО** поправкой конституции 1.2.0: момент диктуют те источники, которые
    нельзя откатить, а `as_of` ниже их момента создаёт смешанный срез внутри одной формулы (замерено:
    из +1 370 роста B6 ровно +1 371 давало само правило `MIN`);
  * если не-откатываемых источников нет — fallback `MIN(watermark)` по инкрементальным фактовым: там
    откат возможен, и минимум — единственный момент, на который данные есть у всех;
  * справочники-измерения в расчёт `as_of` не входят: `MIN` по всем дал бы 2026-04-27 (последняя
    правка `КлассификаторВидовПланов`) и любой прогон падал бы по порогу (research §1);
  * ось `Период` (бизнес-дата) для отсечки НЕ годится — у части регистров легитимны движения с датами
    до 3024/3687 года (research §1, правило 8);
  * свежесть снимается **по одной таблице за запрос**: `UNION ALL` на 25 таблиц занимал 27–38 с и
    однажды получил deadlock от параллельно пишущего BI-загрузчика;
  * `MAX(...)` — необходимый, но не достаточный индикатор: он не отличает «новых строк не было» от
    «загрузка встала», поэтому дополняется проверкой доезда (`propagation_check`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import pyodbc

from src.config.source_registry import (
    PROPAGATION_PAIRS,
    REGISTRY,
    PropagationPair,
    SourceTable,
)
from src.config.settings import AsOfThresholds
from src.db.connection import fetch_all
from src.db.cutoff import (
    CUT_COLUMNS,
    TOUCH_COLUMNS,
    as_of_clause,
    cutoff_as_of,
    touch_expression,
)
from src.models.errors import FreshnessChangedError, FreshnessError, StaleDataError
from src.models.freshness import (
    AsOfDecision,
    AsOfPolicy,
    AsOfSource,
    PropagationResult,
    SourceFreshness,
    SourceGap,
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
WHERE COLUMN_NAME = N'AdmDeleted' AND TABLE_SCHEMA = N'dbo'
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


_UPDATE_TIME_SQL = f"""
SELECT TABLE_NAME AS name, COUNT(*) AS cnt
FROM bigsoft5_bi_storage.INFORMATION_SCHEMA.COLUMNS
WHERE COLUMN_NAME IN ({", ".join("N'" + c + "'" for c in TOUCH_COLUMNS)})
  AND TABLE_SCHEMA = N'dbo'
GROUP BY TABLE_NAME
HAVING COUNT(*) = {len(TOUCH_COLUMNS)}
"""

_CUT_COLUMN_SQL = f"""
SELECT TABLE_NAME AS name
FROM bigsoft5_bi_storage.INFORMATION_SCHEMA.COLUMNS
WHERE COLUMN_NAME IN ({", ".join("N'" + c + "'" for c in CUT_COLUMNS)})
  AND TABLE_SCHEMA = N'dbo'
GROUP BY TABLE_NAME
HAVING COUNT(*) = {len(CUT_COLUMNS)}
"""


def update_time_tables(conn: pyodbc.Connection) -> frozenset[str]:
    """Таблицы, у которых есть ВСЕ колонки оси **касания** (`AdmUpdated`, `AdmUpdatedEx`, `AdmInserted`).

    Берётся из схемы по той же причине, что и `soft_delete_tables`: состав служебных колонок BI —
    факт схемы, а не наше предположение. Ось касания — измерительная (`last_touch`, классификация
    источника), к отсечке отношения не имеет: отсекаем по `AdmInserted` (конституция 1.4.0).
    """
    return frozenset(r.name for r in fetch_all(conn, _UPDATE_TIME_SQL))


def cut_column_tables(conn: pyodbc.Connection) -> frozenset[str]:
    """Таблицы, у которых есть колонка оси отсечки (`AdmInserted`)."""
    return frozenset(r.name for r in fetch_all(conn, _CUT_COLUMN_SQL))


def assert_cut_columns_present(
    available: frozenset[str], registry: tuple[SourceTable, ...] = REGISTRY
) -> None:
    """Проверить, что у каждой отсекаемой таблицы есть колонка оси отсечки.

    `available` — результат `cut_column_tables()`. Отсутствие колонки останавливает прогон: молча
    читать таблицу целиком нельзя, иначе строки, которых на `as_of` не существовало, попадут в расчёт.
    """
    missing = sorted(t.name for t in registry if t.cutoff and t.name not in available)
    if missing:
        raise FreshnessError(
            "У отсекаемых таблиц отсутствует колонка оси отсечки "
            f"({', '.join(CUT_COLUMNS)}): {', '.join(missing)}. "
            "Читать такую таблицу целиком нельзя — строки, созданные после as_of, попали бы в расчёт "
            "(конституция 1.4.0, принцип IX)"
        )


def table_freshness(
    conn: pyodbc.Connection,
    table: str,
    soft_delete: frozenset[str] | None = None,
    update_time: frozenset[str] | None = None,
) -> tuple[datetime | None, datetime | None]:
    """`(vintage, last_touch)`; `(None, None)` — таблица пуста (свежесть неопределима).

    Где колонка `AdmDeleted` есть — считаем по живым строкам (FR-027): иначе свежесть могла бы
    определяться мягко удалённой строкой, то есть `as_of` объявлял бы момент, которого в читаемых
    данных нет. Где есть колонки оси **касания** — дополнительно снимается `last_touch`: для
    upsert-таблиц именно он, а не `vintage`, отвечает «на какой момент таблица актуальна».
    """
    where = " WHERE AdmDeleted IS NULL" if soft_delete and table in soft_delete else ""
    touch = (
        f", MAX({touch_expression('')}) AS last_touch"
        if update_time is None or table in update_time
        else ", CAST(NULL AS datetime2) AS last_touch"
    )
    row = fetch_all(
        conn,
        f"SELECT MAX(AdmInserted) AS vintage{touch} "
        f"FROM bigsoft5_bi_storage.dbo.[{table}]{where}",
    )[0]
    vintage: datetime | None = row.vintage
    last_touch: datetime | None = row.last_touch
    return vintage, last_touch


def snapshot(
    conn: pyodbc.Connection, registry: tuple[SourceTable, ...] = REGISTRY
) -> tuple[SourceFreshness, ...]:
    """Снять свежесть всех таблиц реестра (FR-001, FR-034).

    `measured_at` берётся **после** обхода таблиц: замер идёт ~20 с, и таблица, догрузившаяся в это
    окно, дала бы `vintage > measured_at` (это ловилось валидацией `SourceFreshness` как «ошибка
    данных источника», хотя источник исправен). Итоговый момент замера — конец обхода, поэтому
    отставание считается консервативно (не занижается).
    """
    soft_delete = soft_delete_tables(conn)
    update_time = update_time_tables(conn)
    # Две РАЗНЫЕ проверки по схеме: `update_time` — где можно снять `last_touch` (ось касания),
    # `cut_column_tables` — где есть колонка отсечки. Сведение их в одну означало бы, что таблица без
    # `AdmUpdated` молча выпадает из отсечки, хотя `AdmInserted` у неё есть.
    assert_cut_columns_present(cut_column_tables(conn), registry)
    measured = {
        src.name: table_freshness(conn, src.name, soft_delete, update_time) for src in registry
    }
    measured_at = server_now(conn)
    result: list[SourceFreshness] = []
    for src in registry:
        vintage, last_touch = measured[src.name]
        result.append(
            SourceFreshness(
                table=src.name,
                kind=src.kind,
                vintage=vintage,
                measured_at=measured_at,
                blocks=src.blocks,
                in_as_of=src.in_as_of,
                load_mode=src.load_mode,
                note=src.note,
                last_touch=last_touch,
            )
        )
    logger.info(
        "Свежесть снята: таблиц=%d (фактовых=%d, не-откатываемых=%d), момент замера=%s",
        len(result),
        sum(1 for f in result if f.in_as_of),
        sum(1 for f in result if f.in_as_of and not f.is_rollbackable),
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

    empty = [f.table for f in fact if f.watermark is None]
    if empty:
        raise FreshnessError(
            "Свежесть фактовых таблиц неопределима (таблицы пусты): "
            + ", ".join(sorted(empty))
            + ". Молча считать их свежими нельзя — прогон остановлен (FR-005)"
        )

    marks = {f.table: f.watermark for f in fact if f.watermark is not None}
    fixed = {t: m for t, m in marks.items() if not _by_table(fact, t).is_rollbackable}

    # Правило 12: момент диктуют НЕ-откатываемые источники. `as_of` ниже их момента не устраняет
    # смешанный срез, а создаёт его внутри формулы: база-снимок читается целиком, а вычитаемые
    # оказываются урезаны (замер: +1 371 шт роста B6 из +1 370 наблюдённых давало само правило MIN).
    baseline = max(fixed.values()) if fixed else None
    source: AsOfSource
    if cli_as_of is not None:
        if baseline is not None and cli_as_of < baseline:
            raise FreshnessError(
                f"Переданный --as-of {cli_as_of} раньше момента не-откатываемых источников "
                f"{baseline} ({', '.join(sorted(t for t, m in fixed.items() if m == baseline))}): "
                "они читаются целиком, поэтому такой as_of вернул бы смешанный срез внутри формулы "
                "(правило 12 docs/data-freshness.md, конституция 1.2.0)"
            )
        if cli_as_of > measured_at:
            raise FreshnessError(
                f"Переданный --as-of {cli_as_of} новее серверного времени BI {measured_at}: "
                "момент из будущего объявить нельзя"
            )
        as_of = cli_as_of
        source = "cli"
    elif baseline is not None:
        as_of = baseline
        source = "max_non_rollbackable"
    else:
        # Не-откатываемых источников нет — все таблицы можно откатить, и единственный момент, на
        # который данные есть у всех, это минимум их watermark'ов.
        as_of = min(marks.values())
        source = "min_incremental"

    limiting = tuple(
        sorted(t for t, m in (fixed if source != "min_incremental" else marks).items() if m == as_of)
    )

    # Кто «виноват» в отставании: обычно это таблицы, задавшие момент; при явном `--as-of` они могут не
    # совпасть ни с одной таблицей — тогда называем самые отставшие фактовые, иначе текст обрывался бы
    # на «Отставшие таблицы: » (найдено на code-review). Формулировка та же, что в отчёте: «as_of задали».
    if limiting:
        blamed = f"as_of задали: {', '.join(limiting)}"
    else:
        stalest = sorted(
            (f for f in fact if f.watermark is not None), key=lambda f: f.watermark or measured_at
        )[:3]
        blamed = (
            "as_of задан явно (--as-of); самые отставшие фактовые источники: "
            + ", ".join(f"{f.table} ({f.watermark:%Y-%m-%d %H:%M:%S})" for f in stalest)
        )

    lag_seconds = int((measured_at - as_of).total_seconds())
    if lag_seconds > thresholds.error_hours * 3600:
        raise StaleDataError(
            f"as_of {as_of} старше порога отказа ({thresholds.error_hours} ч): отставание "
            f"{humanize_lag(lag_seconds)}. {blamed}"
        )
    if lag_seconds > thresholds.warn_hours * 3600:
        warnings.append(
            f"as_of отстаёт на {humanize_lag(lag_seconds)} — больше порога предупреждения "
            f"({thresholds.warn_hours} ч). {blamed}"
        )

    if period_end is not None and as_of.date() < period_end:
        raise StaleDataError(
            f"as_of {as_of.date()} раньше границы запрашиваемого периода {period_end}: "
            "отчитываться за период, данных по которому в BI ещё нет, нельзя (FR-019)"
        )

    # Остаточный разрыв по КАЖДОМУ фактовому источнику (FR-036). После перехода на `as_of = MAX`
    # разрыв означает не «источник новее объявленного момента» (такие строки отсекаются), а
    # «источник до объявленного момента не доехал»: его батч прошёл раньше. Отсечкой это не лечится
    # — сдвиг as_of вниз лишь вернул бы смешанный срез, — поэтому разрыв РАСКРЫВАЕТСЯ (принцип V).
    #
    # Справочники-измерения в разрывы не включаются: они не входят в as_of и не являются членами
    # вычитаний, а их редкие правки дали бы разрыв в месяцы и утопили бы значимые минуты (research §1).
    gaps = tuple(
        SourceGap(
            table=f.table, load_mode=f.load_mode,
            gap_seconds=gap, watermark=f.watermark,
        )
        for f in fact
        for gap in (f.gap_seconds(as_of),)
        if gap is not None
    )
    if gaps:
        worst = max(gaps, key=lambda g: g.gap_seconds)
        warnings.append(
            "ОСТАТОЧНАЯ НЕСОГЛАСОВАННОСТЬ: источников, отставших от as_of — "
            f"{len(gaps)}, максимум {humanize_lag(worst.gap_seconds)} ({worst.table}). "
            "Их батч прошёл раньше объявленного момента; отсечкой это не устраняется "
            "(снижение as_of вернуло бы смешанный срез — правило 12): "
            + "; ".join(f"{g.table} +{humanize_lag(g.gap_seconds)}" for g in gaps)
        )

    daily = tuple(t for t in limiting if t in DAILY_BATCH_TABLES)
    if daily:
        warnings.append(
            "as_of = утренний батч, внутридневные изменения не учтены. "
            "as_of задали таблицы суточной каденции: " + ", ".join(daily) + ". "
            "Это осознанный обмен «свежесть → согласованность» (принято владельцем, FR-031)"
        )

    logger.info(
        "as_of=%s (source=%s, отставание %s), задают момент: %s; отставших источников: %d",
        as_of, source, humanize_lag(lag_seconds), ", ".join(limiting) or "—", len(gaps),
    )
    return AsOfDecision(
        policy="strict",
        as_of=as_of,
        source=source,
        measured_at=measured_at,
        freshness=freshness,
        limiting_tables=limiting,
        warnings=tuple(warnings),
        residual_gaps=gaps,
    )


def _by_table(freshness: list[SourceFreshness], table: str) -> SourceFreshness:
    """Запись свежести по имени таблицы (в пределах одного замера имена уникальны)."""
    for f in freshness:
        if f.table == table:
            return f
    raise FreshnessError(f"Свежесть таблицы {table} отсутствует в замере")


def recheck(
    conn: pyodbc.Connection,
    freshness_start: tuple[SourceFreshness, ...],
    registry: tuple[SourceTable, ...] = REGISTRY,
) -> tuple[SourceFreshness, ...]:
    """Повторный замер на финише прогона (FR-020, REQ-9).

    **Уточнение требования по факту реализации.** Буквальное «свежесть изменилась → результат
    невалиден» неработоспособно на живой BI: документы догружаются каждые несколько минут, а прогон
    длится минуты — любой прод-прогон падал бы всегда. При этом само требование избыточно там, где
    работает отсечка: строки, приехавшие позже `as_of`, в расчёт **не попали**.

    **Оговорка, без которой это утверждение неверно** (окно 105, `REQ-4`): отсечка делает
    воспроизводимым **состав** строк, а не их значения. У `Документы.План.Товары` значения
    переписываются на месте **без изменения любого `Adm*`** — ось касания пуста у всех 44 389 823
    строк (замер 2026-09-07), — поэтому повторное чтение BI на том же `as_of` может дать другие
    числа при том же составе ключей. Воспроизводим **захват** (фича 004), а не повторный проход по
    источнику; подробно — `docs/contracts/capture-register-v1.md`, «Что гарантирует `capture_id`, а
    что нет».

    Поэтому невалидным результат объявляется в двух случаях, когда отсечка НЕ защищает:

    1. **Изменился момент НЕ-откатываемой таблицы** (снимок или upsert-агрегат) — она читается
       целиком, отсечка к ней не применяется, поэтому её перестроение во время прогона реально
       смешивает данные: часть блоков посчитана до перестроения, часть после. С поправкой 2026-08-06
       сюда попал и `РазмещениеВПланы.Обороты`: его строки переписываются на месте, и `AdmInserted`
       при этом не меняется — поэтому сравнивается `watermark`, а не `vintage`.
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
        if prev is None or prev.watermark == f.watermark:
            continue
        if f.in_as_of and not f.is_rollbackable:
            rebuilt_snapshots.append(f.table)
        elif (
            f.in_as_of
            and prev.watermark is not None
            and (f.watermark is None or f.watermark < prev.watermark)
        ):
            moved_back.append(f.table)
        else:
            arrived.append(f.table)

    if rebuilt_snapshots or moved_back:
        reasons = []
        if rebuilt_snapshots:
            reasons.append(
                "перестроены НЕ-откатываемые таблицы (читаются целиком, отсечка их не защищает): "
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


#: Размер окна пробы **СВОЕВРЕМЕННОСТИ**, в ЧАСАХ: насколько документ должен быть старше
#: `reference`, чтобы с него вообще можно было спрашивать доезд. **Одна копия** (принцип X).
#:
#: Откуда 24, а не «на глаз»: BI грузится **ежедневным утренним батчем** — два независимых замера
#: дали ~08:29 и ~08:29 сутки спустя, часовой каденции на этих таблицах нет
#: (`docs/data-freshness.md`, «Собрано по плану» и «Остатки планов» — суточная (утро)). Значит сутки —
#: это ровно один период загрузки: младше — отсутствие движения неотличимо от «батч ещё не проходил».
#:
#: **Величина относится ТОЛЬКО к пробе своевременности** (`propagation_timeliness`), которая ничего
#: не блокирует. Проба ЖИВОСТИ (`propagation_check`), от которой зависит отказ захвата, этой границы
#: НЕ применяет и берёт передний край загрузки — решение планирующего чата по кругу 1 окна 106
#: (`docs/task-spec-propagation-probe.md`, «Метод: разделить ЖИВОСТЬ и СВОЕВРЕМЕННОСТЬ»): на старом
#: населении блокировка ложно срабатывала на здоровых данных (резерв 15/20 → 0/20).
#:
#: **Это НЕ порог сигнала отставания** (`capture/readiness.PROPAGATION_LAG_LIMIT_HOURS`) — там своя
#: копия со своим обоснованием, и сведение двух величин в одну запрещено: здесь «с какого возраста
#: документ ОБЯЗАН был доехать» (вход пробы), там «на сколько просрочено сверх срока уже ненормально»
#: (выход сигнала). Круг 1 окна 106 свёл их — и `over_limit` стал тавтологией
#: (`docs/gates/106-review.md`, must_fix 2). Совпадение чисел копией не является; выводить одну из
#: другой (`2 * ...`) — то же сведение в другой форме.
PROPAGATION_PROBE_WINDOW_HOURS = 24.0


def propagation_due_by(
    reference: datetime, window_hours: float = PROPAGATION_PROBE_WINDOW_HOURS
) -> datetime:
    """Срок доезда: документы младше этого момента ещё НЕ обязаны были доехать.

    Граница пробы **своевременности** (`propagation_timeliness`), и только её. `reference` — `as_of`
    прогона или, при политике `latest`, текущее серверное время BI.

    Вопрос, который задаёт эта граница: «доехало ли то, что уже должно было доехать» (окно 106,
    `REQ-1`). Прежняя единственная проба спрашивала другое — «доехало ли то, что вставлено секунду
    назад», — потому что брала `ORDER BY AdmInserted DESC` без нижней границы, то есть передний край
    загрузки: 0 из 20 при политике `latest` было свойством сортировки выборки, а не состоянием доезда
    (`docs/backlog.md`, находка окна 105).

    **Объявленное ограничение оси** (`docs/gates/106-review.md`, should_fix 6): возраст считается по
    `AdmInserted`, то есть по моменту ВСТАВКИ строки в реплику, а не по моменту проведения документа.
    Строки BI обновляются на месте без изменения `AdmInserted`, поэтому документ, вставленный три дня
    назад и проведённый десять минут назад, попадает в «обязан был доехать», хотя доехать не мог.
    Другой оси у нас нет: `Проведен` — булев признак без своей метки времени. Цена ошибки здесь
    ограничена по построению: своевременность не блокирует прогон.
    """
    return reference - timedelta(hours=window_hours)


def _fresh_posted_documents(
    conn: pyodbc.Connection,
    document: str,
    as_of: datetime | None,
    sample_size: int,
    due_by: datetime | None = None,
) -> list[tuple[bytes, datetime]]:
    """Свежие проведённые документы (по `AdmInserted`), не новее `as_of` и — если задан — `due_by`.

    `due_by is None` — проба **живости**: берётся передний край загрузки, как до окна 106.
    `due_by` задан — проба **своевременности**: только документы, срок доезда которых уже прошёл.

    Фильтра `AdmDeleted IS NULL` здесь нет **по факту схемы**: у шапок документов в BI такой колонки
    нет (проверено: `AdmDeleted` есть у `*.Товары` и таблиц регистров, но не у `Документы.Заявка` /
    `Документы.План` / `Документы.УстановкаМестаХраненияСерийНоменклатуры`). Мягкое удаление шапок BI
    не отслеживает, поэтому источника ложного `lag` из-за удалённых документов тут не возникает.

    Отсечка спрашивается у РЕЕСТРА через `cutoff_as_of` — той же функции, что и в блоках отчёта: свой
    локальный вариант этого решения (был `_cut_for`) для неизвестной таблицы молча возвращал «без
    отсечки», то есть два разных поведения на один вопрос (найдено на гейте verifier).

    `due_by` (`propagation_due_by`) — ВТОРАЯ, независимая от `as_of`, верхняя граница: она режет по
    каденции батча, а не по политике момента данных. Обе границы сохранены сознательно: `as_of`
    защищает согласованность момента (политика `strict`/`latest`), `due_by` — смысл пробы
    своевременности (без неё политика `latest` снова брала бы передний край, `as_of_clause` там пуста).

    Обе границы формируются ОДНОЙ функцией `as_of_clause`, а не рукописным `<=` рядом с ней: ось
    отсечки — единственная точка правды (`cut_expression`, `CUT_COLUMNS`), и при её смене обе
    границы обязаны переехать вместе. Рукописная вторая граница молча осталась бы на `AdmInserted`
    (`docs/gates/106-review.md`, should_fix 2).
    """
    rows = fetch_all(
        conn,
        f"SELECT TOP {int(sample_size)} Ссылка AS ref, AdmInserted AS ins "
        f"FROM bigsoft5_bi_storage.dbo.[{document}] "
        f"WHERE Проведен = 0x01"
        f"{as_of_clause(cutoff_as_of(document, as_of), '')}"
        f"{as_of_clause(due_by, '') if due_by is not None else ''}"
        f" ORDER BY AdmInserted DESC",
        (),
    )
    return [(bytes(r.ref), r.ins) for r in rows]


def _movements_exist(
    conn: pyodbc.Connection, pair: PropagationPair, refs: list[bytes], live_only: bool
) -> set[bytes]:
    """Ссылки документов, чьи движения (или строки агрегата) присутствуют в регистре.

    `live_only=True` — «строка жива СЕЙЧАС» (`AdmDeleted IS NULL`), предикат пробы **живости**.
    `live_only=False` — «строка существовала КОГДА-ЛИБО», предикат пробы **своевременности**.

    Регистр читается **без отсечки по `as_of`** — сознательно. Проверка доезда отвечает на вопрос
    «доехали ли движения вообще / не встала ли загрузка», то есть о ТЕКУЩЕМ состоянии регистра, а не о
    состоянии на объявленный момент. С отсечкой она давала бы `lag` там, где движения приехали
    штатным батчем всего на несколько минут позже `as_of`, — то есть измеряла бы отсечку, а не
    выгрузку. Отсечка остаётся только на выборке документов: берём те, что уже были в BI на `as_of`,
    и спрашиваем, доехали ли их движения к настоящему моменту.

    ## Почему предикат РАЗНЫЙ у двух проб (решение по кругу 1 окна 106)

    Общее правило проекта («все запросы к `*.Товары` и таблицам регистров фильтруют
    `AdmDeleted IS NULL`, иначе двоение») обосновано **двоением при агрегации**. Проба ничего не
    агрегирует — она спрашивает существование (`SELECT DISTINCT` по одной колонке), поэтому для
    вопроса «доехало ли» мягко удалённая строка есть **положительное свидетельство**: движения
    приехали и потом закрылись по мере отработки документа. Это уточнение предиката, а не ослабление.

    Снятие фильтра разрешено **ТОЛЬКО в пробе своевременности** (`live_only=False`), которая не
    блокирует. В пробе живости и во всех чтениях, которые считают, фильтр остаётся: там предмет —
    «пишет ли загрузчик прямо сейчас», и живость строки как раз и есть ответ.

    Почему это вообще понадобилось (замер круга 1, `docs/gates/106-review.md`, «Разделяющий замер»):
    на двадцатке `Документы.РезервированиеТоваровСоСклада` возраста «сутки+» различных `Регистратор`
    **без** фильтра — **20 из 20**, с `AdmDeleted IS NULL` — **0** (50 строк, живых 0), то есть
    блокирующее условие срабатывало на полностью здоровых данных.

    ## Условие, снятое замером: история мягко удалённых строк СОХРАНЯЕТСЯ

    Предикат «когда-либо» ослепил бы пробу, если бы загрузчик при перезаливке физически убирал
    историю. Замер 2026-09-08 (основание волны круга 1, числа — в вердикте и заморозке 106):

    | регистр | строк | живых | мягко удалённых | `AdmDeleted` от … до |
    |---|---|---|---|---|
    | `РезервированиеТоваровСоСклада` | 11 602 559 | 249 024 | **11 353 535** | 2023-10-26 … 2026-09-08 |
    | `ОстаткиЗаявок` | 7 653 701 | 183 502 | **7 470 199** | 2023-10-17 … 2026-09-08 |
    | `РазмещениеВПланы.Обороты` | 1 287 025 | 349 261 | **937 764** | 2023-11-08 … 2026-09-08 |
    | `ОстаткиПланов.Итоги` | 601 050 | 601 050 | **0** | — |

    Три регистра держат историю почти три года — то есть она переживает перезаливки (батч прошёл
    ~1 000 раз с 2023-го и историю не вычистил). **Потолок объявлен по четвёртому:**
    `ОстаткиПланов.Итоги` — СНИМОК (`load_mode="snapshot"`, одно значение `AdmInserted` на всю
    таблицу), мягко удалённых строк там нет вовсе; строка не помечается удалённой, а физически
    заменяется. Для этой пары «когда-либо» тождественно «сейчас», и документ, выпавший из текущего
    снимка, неотличим от недоехавшего. Снятие фильтра для неё не вредит (удалять нечего), но и не
    помогает — это предел меры своевременности по этой паре, а не её отказ.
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
        f"WHERE {column} IN ({placeholders}) {extra}"
        f"{' AND AdmDeleted IS NULL' if live_only else ''}",
        params,
    )
    return {bytes(r.ref) for r in rows}


def _probe_pairs(
    conn: pyodbc.Connection,
    as_of: datetime | None,
    pairs: tuple[PropagationPair, ...],
    due_by: datetime | None,
    live_only: bool,
) -> tuple[PropagationResult, ...]:
    """Общее тело обеих проб: выбрать документы, спросить регистр, свести в результат по паре.

    Две пробы отличаются ровно двумя параметрами — населением (`due_by`) и предикатом (`live_only`),
    — поэтому тело у них одно: иначе «доехало» считалось бы двумя расходящимися способами
    (принцип X), и расхождение было бы молчаливым.
    """
    results: list[PropagationResult] = []
    for pair in pairs:
        docs = _fresh_posted_documents(conn, pair.document, as_of, pair.sample_size, due_by)
        refs = [ref for ref, _ in docs]
        arrived = _movements_exist(conn, pair, refs, live_only)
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
    return tuple(results)


def propagation_check(
    conn: pyodbc.Connection,
    as_of: datetime | None,
    pairs: tuple[PropagationPair, ...] = PROPAGATION_PAIRS,
) -> tuple[PropagationResult, ...]:
    """Проба **ЖИВОСТИ** загрузки: пишет ли загрузчик вообще (FR-021, FR-022).

    `MAX(AdmInserted)` не отличает «новых строк не было» от «загрузка встала»; наличие движений по
    свежим документам отличает. Статус `no_data` (свежих документов нет) отличается от `ok`, но
    **не блокирует** захват (`REQ-3`, окно 106) — на живой таблице документов он практически
    недостижим (окно пробы — полуось без нижней границы), поэтому это канарейка нерабочего состояния
    пробы, а не повседневный отказ доезда (`docs/gates/106-review.md`, deferred 5).

    **Население — передний край загрузки** (самые новые проведённые документы, не новее `as_of`),
    **предикат — живые строки** (`AdmDeleted IS NULL`), **исход — блокирующий** (`propagation_result`
    роняет захват при `checked > 0 и arrived == 0`). Именно так проба и работала до окна 106.

    Окно 106, круг 1, попыталось сделать блокирующей меру на населении «старше периода батча» — и
    перевернуло её: у регистров, чьи строки мягко удаляются по мере отработки документа, чем старше
    документ, тем меньше живых строк, поэтому резерв дал `0/20` и блокировал захват на здоровых
    данных (`docs/gates/106-verify.md` и `106-review.md`, must_fix 1). Решение планирующего чата:
    блокирующее условие возвращается на прежнее население, а вопрос «доехало ли то, что уже обязано
    было доехать» задаётся отдельной пробой — `propagation_timeliness`, — которая НЕ блокирует.
    """
    results = _probe_pairs(conn, as_of, pairs, due_by=None, live_only=True)
    for r in results:
        logger.info(
            "Живость загрузки %s → %s: %d/%d, статус %s",
            r.document, r.register, r.documents_with_movements, r.documents_checked, r.status,
        )
    return results


@dataclass(frozen=True)
class TimelinessProbe:
    """Результат пробы своевременности вместе со сроком, от которого она считалась.

    `due_by` возвращается наружу, потому что отставание меряется **от срока**, а не от `as_of`
    (решение по кругу 1, `must_fix` 2): потребитель сигнала обязан взять тот же срок, что использовала
    выборка, а не пересчитать его вторым способом — второе измерение той же величины разошлось бы
    молча (`REQ-5`).
    """

    due_by: datetime
    results: tuple[PropagationResult, ...]


def propagation_timeliness(
    conn: pyodbc.Connection,
    as_of: datetime | None,
    pairs: tuple[PropagationPair, ...] = PROPAGATION_PAIRS,
) -> TimelinessProbe:
    """Проба **СВОЕВРЕМЕННОСТИ**: доехало ли то, что уже обязано было доехать (окно 106, `REQ-1`).

    **Население — документы старше одного периода батча** (`propagation_due_by`), **предикат —
    «строка существовала когда-либо»** (мягко удалённая строка есть свидетельство доезда, см.
    `_movements_exist`), **исход — НЕ блокирующий**: результат идёт в видимый сигнал прогона
    (`capture/readiness.propagation_lag_report`, сигнал окна 105), и права остановить прогон у него
    нет. Так вопрос задаётся там, где ошибка стоит дёшево, а не там, где она останавливает конвейер.

    `reference` — `as_of` прогона, а при политике `latest` (`as_of is None`) серверное «сейчас»:
    без него граница срока не от чего считать.
    """
    reference = as_of if as_of is not None else server_now(conn)
    due_by = propagation_due_by(reference)
    results = _probe_pairs(conn, as_of, pairs, due_by=due_by, live_only=False)
    for r in results:
        logger.info(
            "Своевременность доезда %s → %s: %d/%d (срок %s), статус %s",
            r.document, r.register, r.documents_with_movements, r.documents_checked,
            due_by, r.status,
        )
    return TimelinessProbe(due_by=due_by, results=results)
