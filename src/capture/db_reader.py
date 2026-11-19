"""Чтение регистра выборки из `app_fin_plan_db` — read-only (FR-027, FR-028).

Тот же протокол, что и у локального хранилища (`CaptureStore`): потребитель не знает, откуда пришла
версия. Запись здесь **невозможна по построению** — учётная запись read-only, и это не ограничение
реализации, а требование принципа III: у задания нет и не будет логина с правом записи в БД.

**Схема таблиц создаётся соседним контуром** (`specs/004-registr-vyborki/contracts/
capture-register-storage.md`): прав на её создание у нас нет. Пока таблиц нет, любой вызов честно
падает с объясняющим сообщением, а не возвращает пустой список: «версий нет» и «регистра ещё не
существует» — разные ответы, и подменять второй первым значило бы, что отчёт молча построится на
вчерашних данных, считая это нормой.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from decimal import Decimal
from typing import Any

import pyodbc

from src.capture.model import (
    EMPTY_GROUP_CODE,
    CaptureMeta,
    CaptureRow,
    CheckResult,
    Checksum,
    Grain,
    ReadinessVerdict,
    SourceStamp,
)
from src.db.connection import fetch_all

logger = logging.getLogger("finplan")

DB = "app_fin_plan_db.dbo"
BATCH_TABLE = f"{DB}.capture_batch"
ROW_TABLE = f"{DB}.capture_row"

_EXISTS_SQL = """
SELECT COUNT(*) AS cnt
FROM app_fin_plan_db.INFORMATION_SCHEMA.TABLES
WHERE TABLE_SCHEMA = N'dbo' AND TABLE_NAME IN (N'capture_batch', N'capture_row')
"""

#: Запрос приведён к ФАКТИЧЕСКОЙ схеме `capture_batch` (T088, замер 2026-08-18).
#:
#: Развёрнутая таблица отличается от запрошенной в `contracts/capture-register-storage.md` §1: колонок
#: `as_of_source`, `readiness_json`, `sources_json`, `checksums_json`, `tool_version` в ней НЕТ, а
#: `created_at`/`created_by` называются `loaded_at`/`loaded_by`. Отдельных колонок мы у сервиса и не
#: просим (решение планирующего чата): всё, что не разложено по колонкам, публикация складывает в
#: `source_diagnostics` — сервис принимает лишние ключи `meta` и хранит их дословно
#: (`publisher.meta_payload`). Поэтому читаем оттуда, а не требуем расширения чужой таблицы.
#: Окно 121: `checksum_mass_fine_g` — nullable-колонка соседнего контура (F8.4): NULL у
#: версий, изданных до меры, читается как «мера не объявлена», а не как ноль.
_VERSIONS_SQL = f"""
SELECT capture_id, as_of, grain, status, row_count, fingerprint,
       checksum_qty_pcs, checksum_mass_g, checksum_mass_fine_g,
       unknown_group_codes, source_diagnostics,
       loaded_at, loaded_by
FROM {BATCH_TABLE}
WHERE status = N'accepted'{{grain_filter}}
ORDER BY as_of DESC, loaded_at DESC
"""

_ROWS_SQL = f"""
SELECT period, channel, analytic_group_code, analytic_group_name, source_code,
       contract_type_d, use_flag, qty_pcs, mass_g, mass_fine_g,
       request_ref, request_name, plan_ref, plan_name, cw_ref, cw_name,
       nomenclature_ref, plan_type_name
FROM {ROW_TABLE}
WHERE capture_id = ?
"""


class RegisterNotDeployedError(RuntimeError):
    """Таблиц регистра в БД ещё нет — их создаёт соседний контур."""


def register_is_deployed(conn: pyodbc.Connection) -> bool:
    """Существуют ли обе таблицы регистра."""
    return int(fetch_all(conn, _EXISTS_SQL)[0].cnt) == 2


def _require_deployed(conn: pyodbc.Connection) -> None:
    if not register_is_deployed(conn):
        raise RegisterNotDeployedError(
            "таблиц capture_batch/capture_row в app_fin_plan_db нет — схему создаёт контур fin-plan "
            "(specs/004-registr-vyborki/contracts/capture-register-storage.md). До этого работайте с "
            "локальным хранилищем захватов (FINPLAN_CAPTURE_DIR)"
        )


def _diagnostics_of(row: pyodbc.Row) -> dict[str, Any]:
    """`source_diagnostics` версии как словарь. Пусто или неразбираемо → пустой словарь.

    Версия, опубликованная не нашим клиентом (или до введения диагностики), метаданных аудита не несёт.
    Падать на этом нельзя: строки и контрольные суммы у неё на месте, а отсутствие паспортов источников
    — известное свойство такой версии, а не дефект чтения. Что потеряно, видно по пустым `sources` и по
    вердикту `readiness`, а не по исключению на середине чтения.
    """
    raw = getattr(row, "source_diagnostics", None)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        logger.warning(
            "Версия %s: source_diagnostics не разбирается как JSON — паспорта источников недоступны",
            row.capture_id,
        )
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _check_result(name: str, data: dict[str, Any] | None) -> CheckResult:
    """Проверка готовности из диагностики; отсутствие — честное «не записано», а не «прошла»."""
    if not data:
        return CheckResult(name=name, status="failed", detail="не записано в диагностике версии")
    return CheckResult(name=name, status=data.get("status", "failed"), detail=str(data.get("detail", "")))


def _unknown_codes_of(row: pyodbc.Row, diagnostics: dict[str, Any]) -> dict[str, str]:
    """`unknown_group_codes` версии: наш словарь «код → причина», иначе плоский список сервиса.

    Порядок важен. Наш вердикт с причинами (`missing` / `inactive`) публикация кладёт в
    `source_diagnostics.unresolved_group_codes`, а колонка таблицы несёт плоский список **сервиса**, без
    причины. Читать сначала колонку значило бы терять различие ровно там, где по нему и решают: завести
    код в справочнике или активировать существующий (найдено на code-review).
    """
    ours = diagnostics.get("unresolved_group_codes")
    if isinstance(ours, dict) and ours:
        return {str(k): str(v) for k, v in ours.items() if str(k) != EMPTY_GROUP_CODE}

    raw = getattr(row, "unknown_group_codes", None)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    # Сентинел вычитается и здесь — на пути ЧТЕНИЯ, не только при публикации. Колонка
    # `capture_batch.unknown_group_codes` содержит `["00000"]` (замер по опубликованной версии 35):
    # сервис наш сентинел знать не обязан и честно пишет его как незнакомый код. Оставить — значит
    # получать ложно-положительный сигнал «в BI появилась новая группа» в КАЖДОЙ версии, где есть строки
    # без группы, то есть ровно то, что §4.4 называет обязательным условием честности. Вычитание при
    # публикации без вычитания при чтении закрывало только половину пути (найдено гейтом `verifier`).
    if isinstance(parsed, dict):
        return {str(k): str(v) for k, v in parsed.items() if str(k) != EMPTY_GROUP_CODE}
    if isinstance(parsed, list):
        # Сервис возвращает свой список плоским — причина в нём не указана, и выдумывать её нельзя.
        return {str(code): "unspecified" for code in parsed if str(code) != EMPTY_GROUP_CODE}
    return {}


def _meta_from_row(row: pyodbc.Row) -> CaptureMeta:
    """Строка `capture_batch` → `CaptureMeta`.

    Скалярные величины берутся из колонок таблицы, метаданные аудита — из `source_diagnostics`
    (см. комментарий к `_VERSIONS_SQL`).
    """
    diagnostics = _diagnostics_of(row)
    readiness = diagnostics.get("readiness") or {}
    checks = readiness.get("checks") or {}
    by_source = diagnostics.get("checksums_by_source") or {}

    if by_source:
        checksums = {
            source: Checksum(
                row_count=int(c["row_count"]),
                sum_qty_pcs=Decimal(str(c["qty_pcs"])),
                sum_mass_g=Decimal(str(c["mass_g"])),
                # Окно 121: чистота — из диагностики (публикация кладёт её туда с окна 110). Ключа
                # нет у версий, изданных до той поры: это «мера не объявлена»
                # (`mass_fine_declared=False`), а не ноль — INV-5 такую версию по чистоте не
                # проверяет (умолчание мандата: legacy без отказа).
                sum_mass_fine_g=Decimal(str(c.get("mass_fine_g") or 0)),
                mass_fine_declared=c.get("mass_fine_g") is not None,
            )
            for source, c in by_source.items()
        }
    else:
        # Разбивки по источникам нет — остаются итоговые колонки таблицы. Ключ `''`, а не имя одного из
        # восьми источников: приписать итог конкретному источнику значило бы соврать о его составе.
        # `checksum_mass_fine_g` nullable (схема соседнего контура, F8.4): NULL у версий, изданных
        # до меры, честно читается как «не объявлена».
        checksums = {
            "": Checksum(
                row_count=int(row.row_count),
                sum_qty_pcs=Decimal(str(row.checksum_qty_pcs)),
                sum_mass_g=Decimal(str(row.checksum_mass_g)),
                sum_mass_fine_g=(
                    Decimal(str(row.checksum_mass_fine_g))
                    if row.checksum_mass_fine_g is not None
                    else Decimal(0)
                ),
                mass_fine_declared=row.checksum_mass_fine_g is not None,
            )
        }

    return CaptureMeta(
        capture_id=int(row.capture_id),
        as_of=row.as_of,
        grain=row.grain,
        as_of_source=str(diagnostics.get("as_of_source") or "unknown"),
        status=row.status,
        row_count=int(row.row_count),
        fingerprint=row.fingerprint,
        sources=tuple(
            SourceStamp(
                source_code=str(s.get("source_code", "")),
                tables=tuple(s.get("tables") or ()),
                load_class=str(s.get("load_class", "")),
                vintage=datetime.fromisoformat(s["vintage"]) if s.get("vintage") else None,
                residual_gap_seconds=s.get("residual_gap_seconds"),
                cutoff_applied=bool(s.get("cutoff_applied", False)),
                threshold_seconds=s.get("threshold_seconds"),
            )
            for s in (diagnostics.get("sources") or ())
        ),
        checksums=checksums,
        readiness=ReadinessVerdict(
            stability=_check_result("stability", checks.get("stability")),
            propagation=_check_result("propagation", checks.get("propagation")),
            thresholds=_check_result("thresholds", checks.get("thresholds")),
            decided_at=(
                datetime.fromisoformat(readiness["decided_at"])
                if readiness.get("decided_at")
                else row.loaded_at
            ),
        ),
        created_at=row.loaded_at,
        created_by=row.loaded_by,
        tool_version=str(diagnostics.get("tool_version") or "unknown"),
        unknown_group_codes=_unknown_codes_of(row, diagnostics),
        empty_group_rows=int(diagnostics.get("empty_group_rows") or 0),
        period_from_plan_rows=int(diagnostics.get("period_from_plan_rows") or 0),
        unresolved_period_rows=int(diagnostics.get("unresolved_period_rows") or 0),
        # Окно 129: счётчик погашенных use_flag; для версий до окна читается нулём —
        # той же конвенцией, что и остальные счётчики выше.
        period_unresolved_zeroed_rows=int(diagnostics.get("period_unresolved_zeroed_rows") or 0),
        # Окно 121: публикация этот ключ пока не кладёт (`publisher.py` вне границы окна) — из
        # диагностики счётчик читается нулём той же конвенцией, что и остальные счётчики выше
        # для версий до их введения.
        zero_mass_rows=int(diagnostics.get("zero_mass_rows") or 0),
        # А1 (окно 131): битая группа — металл fallback из `ОсновнойМеталл`; публикации с окна кладут
        # ключ, версии до окна читаются нулём — та же конвенция, что у `zero_mass_rows`.
        metal_from_main_metal_rows=int(diagnostics.get("metal_from_main_metal_rows") or 0),
    )


def _row_from_db(row: pyodbc.Row, grain: Grain) -> CaptureRow:
    def ref(value: bytes | None) -> bytes | None:
        return bytes(value) if value is not None else None

    def text(value: str | None) -> str | None:
        return value if grain == "detail" else None

    return CaptureRow(
        period=row.period,
        channel=row.channel,
        analytic_group_code=row.analytic_group_code,
        analytic_group_name=row.analytic_group_name,
        source_code=row.source_code,
        contract_type_d=bool(row.contract_type_d),
        use_flag=bool(row.use_flag),
        # `Decimal(str(...))`: если драйвер отдаст `float`, прямой `Decimal(float)` внёс бы
        # двоичную погрешность в меру, которая обязана совпадать с захватом побитово.
        qty_pcs=Decimal(str(row.qty_pcs)),
        mass_g=Decimal(str(row.mass_g)),
        # Окно 110 (Э1-Б): колонка существует в живой БД (`describe_table` capture_row, 2026-09-24,
        # numeric(18,3) NULL) — старые версии (до этого окна) её не писали, отсюда `NULL`→`Decimal(0)`.
        # Найдено гейтом /speckit-verify: без этого поля round-trip терял опубликованную меру молча.
        mass_fine_g=Decimal(str(row.mass_fine_g)) if row.mass_fine_g is not None else Decimal(0),
        request_ref=ref(row.request_ref),
        request_name=text(row.request_name),
        plan_ref=ref(row.plan_ref),
        plan_name=text(row.plan_name),
        cw_ref=ref(row.cw_ref),
        cw_name=text(row.cw_name),
        nomenclature_ref=ref(row.nomenclature_ref),
        plan_type_name=text(row.plan_type_name),
    )


class DbCaptureReader:
    """Версии захвата из БД регистра (только чтение)."""

    def __init__(self, conn: pyodbc.Connection) -> None:
        self.conn = conn

    def versions(self, grain: Grain | None = None) -> list[CaptureMeta]:
        _require_deployed(self.conn)
        filter_sql = " AND grain = ?" if grain else ""
        params = (grain,) if grain else ()
        rows = fetch_all(self.conn, _VERSIONS_SQL.format(grain_filter=filter_sql), params)
        return [_meta_from_row(r) for r in rows]

    def latest(self, grain: Grain | None = None) -> CaptureMeta | None:
        versions = self.versions(grain)
        return versions[0] if versions else None

    def rows(self, meta: CaptureMeta) -> list[CaptureRow]:
        _require_deployed(self.conn)
        if meta.capture_id is None:
            raise ValueError("версия без capture_id не может быть прочитана из БД")
        rows = fetch_all(self.conn, _ROWS_SQL, (meta.capture_id,))
        return [_row_from_db(r, meta.grain) for r in rows]

    def save(self, meta: CaptureMeta, rows: list[CaptureRow]) -> CaptureMeta:
        """Запись через этот канал невозможна — только через сервис (принцип III)."""
        raise PermissionError(
            "регистр не пишется напрямую: у задания нет логина с правом записи. "
            "Публикация идёт через сервис fin-plan (contracts/capture-publish.md)"
        )
