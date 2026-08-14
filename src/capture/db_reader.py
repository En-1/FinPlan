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

import logging
from datetime import datetime
from decimal import Decimal

import pyodbc

from src.capture.model import (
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

_VERSIONS_SQL = f"""
SELECT capture_id, as_of, grain, as_of_source, status, row_count, fingerprint,
       readiness_json, sources_json, checksums_json, tool_version, created_at, created_by
FROM {BATCH_TABLE}
WHERE status = N'accepted'{{grain_filter}}
ORDER BY as_of DESC, created_at DESC
"""

_ROWS_SQL = f"""
SELECT period, channel, analytic_group_code, analytic_group_name, source_code,
       contract_type_d, use_flag, qty_pcs, mass_g,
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


def _meta_from_row(row: pyodbc.Row) -> CaptureMeta:
    import json

    readiness = json.loads(row.readiness_json)
    checks = {
        name: CheckResult(**readiness[name]) for name in ("stability", "propagation", "thresholds")
    }
    return CaptureMeta(
        capture_id=int(row.capture_id),
        as_of=row.as_of,
        grain=row.grain,
        as_of_source=row.as_of_source,
        status=row.status,
        row_count=int(row.row_count),
        fingerprint=row.fingerprint,
        sources=tuple(
            SourceStamp(
                **{
                    **s,
                    "tables": tuple(s["tables"]),
                    "vintage": datetime.fromisoformat(s["vintage"]) if s["vintage"] else None,
                }
            )
            for s in json.loads(row.sources_json)
        ),
        checksums={
            source: Checksum(
                row_count=int(c["row_count"]),
                sum_qty_pcs=Decimal(str(c["sum_qty_pcs"])),
                sum_mass_g=Decimal(str(c["sum_mass_g"])),
            )
            for source, c in json.loads(row.checksums_json).items()
        },
        readiness=ReadinessVerdict(
            stability=checks["stability"],
            propagation=checks["propagation"],
            thresholds=checks["thresholds"],
            decided_at=datetime.fromisoformat(readiness["decided_at"]),
        ),
        created_at=row.created_at,
        created_by=row.created_by,
        tool_version=row.tool_version,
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
