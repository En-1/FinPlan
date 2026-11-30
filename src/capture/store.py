"""Хранилище версий захвата: протокол и локальная реализация (FR-020, FR-027, FR-028).

## Почему место хранения не входит в контракт захвата

Таблицы регистра в `app_fin_plan_db` ещё нет, и создать её задание не может: прав записи у него нет и
не будет (принцип III, вариант А контракта). Потребитель поэтому работает с версией через две
операции — «последняя» и «последняя заданной гранулярности», — и не знает, лежит она в локальном
артефакте прогона или в БД. Это не обобщение на вырост: без него требования FR-027…FR-031
невозможно проверить до появления внешнего эндпоинта.

## Формат локальной версии

Каталог `<as_of>_<grain>_<отпечаток[:12]>/` с двумя файлами: `rows.csv.gz` (строки в каноническом
порядке) и `meta.json`.

**Это формат архива, а не формат провода.** Здесь все 17 колонок в обеих гранулярностях, разделитель
`;` и BOM — чтобы версию можно было открыть руками при разборе расхождений. Сервис ждёт другого:
заголовок по гранулярности (9 или 17 колонок) и запятую (`publisher.rows_csv`). Прежняя редакция этой
докстроки обещала «тот же формат, поэтому публикация — отправка уже сформированного файла»; замер
реализации 2026-08-18 это опроверг. Едиными остаются **канонический порядок строк**
(`grains.sort_canonically`) и **нормализация значений** (`fingerprint.normalize`) — именно они
определяют отпечаток, и расщепить их означало бы получить два отпечатка на одних данных.

## Атомарность

Версия пишется во временный каталог и переименовывается по завершении. Недособранная версия невидима
потребителю (FR-020), а неудачная попытка не затирает предыдущую удачную (FR-021): переименование —
единственная операция, делающая версию видимой.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import logging
import shutil
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from src.capture import model
from src.capture.fingerprint import _FIELDS, normalize, wire_value
from src.capture.grains import sort_canonically
from src.capture.model import (
    CaptureMeta,
    CaptureRow,
    CheckResult,
    Checksum,
    Grain,
    ReadinessVerdict,
    SourceStamp,
)

logger = logging.getLogger("finplan")

_ROWS_FILE = "rows.csv.gz"
_META_FILE = "meta.json"
_TMP_PREFIX = ".building-"
_DELIMITER = ";"


class CaptureStore(Protocol):
    """Операции над версиями захвата, доступные потребителю (контракт §8)."""

    def save(self, meta: CaptureMeta, rows: list[CaptureRow]) -> CaptureMeta: ...

    def versions(self, grain: Grain | None = None) -> list[CaptureMeta]: ...

    def latest(self, grain: Grain | None = None) -> CaptureMeta | None: ...

    def rows(self, meta: CaptureMeta) -> list[CaptureRow]: ...


def _meta_to_json(meta: CaptureMeta) -> dict[str, object]:
    return {
        "capture_id": meta.capture_id,
        "as_of": meta.as_of.isoformat(),
        "grain": meta.grain,
        "as_of_source": meta.as_of_source,
        "status": meta.status,
        "row_count": meta.row_count,
        "fingerprint": meta.fingerprint,
        "created_at": meta.created_at.isoformat(),
        "created_by": meta.created_by,
        "tool_version": meta.tool_version,
        "unknown_group_codes": model.sorted_group_codes(meta.unknown_group_codes),
        "empty_group_rows": meta.empty_group_rows,
        "period_from_plan_rows": meta.period_from_plan_rows,
        "unresolved_period_rows": meta.unresolved_period_rows,
        "period_unresolved_zeroed_rows": meta.period_unresolved_zeroed_rows,
        "zero_mass_rows": meta.zero_mass_rows,
        # Окно 141: отброшенные условием «Остаток > 0» — той же конвенцией, что и zero_mass_rows.
        "negative_qty_rows": meta.negative_qty_rows,
        "zero_qty_rows": meta.zero_qty_rows,
        # А1 (окно 131): битая группа — металл fallback из `ОсновнойМеталл`. Версиям до окна ключа
        # нет; чтение ниже даёт 0 той же конвенцией, что и у остальных счётчиков.
        "metal_from_main_metal_rows": meta.metal_from_main_metal_rows,
        # Фича 008: NULL-руб и отсечённое окно — конвенция видимости та же.
        "null_rub_rows": meta.null_rub_rows,
        "future_period_cut_rows": meta.future_period_cut_rows,
        # Фича 008, круг 1 (verify): счётчики домена и окно периода — конвенция видимости та же.
        "unrecognized_registrar_rows": meta.unrecognized_registrar_rows,
        "adm_deleted_rows": meta.adm_deleted_rows,
        "period_from": meta.period_from.isoformat() if meta.period_from else None,
        "period_to": meta.period_to.isoformat() if meta.period_to else None,
        "sources": [
            {**asdict(s), "vintage": s.vintage.isoformat() if s.vintage else None}
            for s in meta.sources
        ],
        "checksums": {
            source: {
                "row_count": c.row_count,
                "sum_qty_pcs": str(c.sum_qty_pcs),
                "sum_mass_g": str(c.sum_mass_g),
                # Фича 008 (§4.7): руб-мера; null = «мера не объявлена» (grain без неё).
                "sum_rub": (str(c.sum_rub) if c.sum_rub is not None else None),
                # Окно 121: чистота — четвёртое слагаемое контрольных сумм. Ключа нет ТОЛЬКО у
                # версий, записанных до окна: их повторная запись (ретенция, `prune_rows`) обязана
                # оставаться legacy-версией — «мера не объявлена», а не «объявлен ноль».
                **(
                    {"sum_mass_fine_g": str(c.sum_mass_fine_g)} if c.mass_fine_declared else {}
                ),
            }
            for source, c in sorted(meta.checksums.items())
        },
        "readiness": {
            "overall": meta.readiness.overall,
            "decided_at": meta.readiness.decided_at.isoformat(),
            **{c.name: asdict(c) for c in meta.readiness.checks},
            # Раскрытие СВОЕВРЕМЕННОСТИ — вне `checks` (модель, `ReadinessVerdict.timeliness`), поэтому
            # цикл выше его не заносит. Без отдельного ключа повтор `save()` с тем же ключом
            # (FR-024, `LocalCaptureStore.save`) возвращал бы `existing` с `timeliness=None`, и паспорт
            # молча переключался бы с «просрочка N ч» на «сигнал ВЫКЛЮЧЕН» (окно 107, `docs/gates/106-review.md`,
            # deferred 1). `None`, если проба не выполнялась, — так же, как и в самом вердикте.
            "timeliness": (
                asdict(meta.readiness.timeliness) if meta.readiness.timeliness is not None else None
            ),
        },
    }


def _meta_from_json(data: Any) -> CaptureMeta:
    """Разобрать `meta.json`.

    Тип входа — `Any`: это результат `json.loads`, то есть внешние данные без гарантий формы.
    Расхождение формата обязано падать здесь, при разборе конкретного поля, а не превращаться в
    цепочку приведений, которые молча дадут объект с неверными значениями.
    """
    readiness = data["readiness"]
    checks = {
        name: CheckResult(**readiness[name]) for name in ("stability", "propagation", "thresholds")
    }
    # `.get`, а не `[...]`: версии, снятые до окна 107, ключа "timeliness" не имеют — читать это как
    # «проба не выполнялась» (`None`), а не падать, той же конвенцией, что и остальные поля ниже.
    timeliness_data = readiness.get("timeliness")
    timeliness = CheckResult(**timeliness_data) if timeliness_data is not None else None
    return CaptureMeta(
        capture_id=data["capture_id"],
        as_of=datetime.fromisoformat(data["as_of"]),
        grain=data["grain"],
        as_of_source=data["as_of_source"],
        status=data["status"],
        row_count=int(data["row_count"]),
        fingerprint=data["fingerprint"],
        created_at=datetime.fromisoformat(data["created_at"]),
        created_by=data["created_by"],
        tool_version=data["tool_version"],
        # `.get`, а не `[...]`: версии, снятые до 2026-08-18, поля не имеют, и падать на их чтении
        # означало бы потерять уже собранный аудит входов ради формальности.
        unknown_group_codes=dict(data.get("unknown_group_codes") or {}),
        empty_group_rows=int(data.get("empty_group_rows") or 0),
        period_from_plan_rows=int(data.get("period_from_plan_rows") or 0),
        unresolved_period_rows=int(data.get("unresolved_period_rows") or 0),
        period_unresolved_zeroed_rows=int(data.get("period_unresolved_zeroed_rows") or 0),
        zero_mass_rows=int(data.get("zero_mass_rows") or 0),
        # Окно 141: версии до окна ключей не имеют и читаются нулём (та же конвенция).
        negative_qty_rows=int(data.get("negative_qty_rows") or 0),
        zero_qty_rows=int(data.get("zero_qty_rows") or 0),
        # А1 (окно 131): битая группа — металл fallback из `ОсновнойМеталл`; версии до окна ключа
        # не имеют и читаются нулём — та же конвенция, что и у `zero_mass_rows` выше.
        metal_from_main_metal_rows=int(data.get("metal_from_main_metal_rows") or 0),
        # Фича 008: версии до фичи ключей не имеют, читаются нулём (та же конвенция).
        null_rub_rows=int(data.get("null_rub_rows") or 0),
        future_period_cut_rows=int(data.get("future_period_cut_rows") or 0),
        # Фича 008, круг 1 (verify): версии до круга ключей не имеют — нули/None той же конвенцией.
        unrecognized_registrar_rows=int(data.get("unrecognized_registrar_rows") or 0),
        adm_deleted_rows=int(data.get("adm_deleted_rows") or 0),
        period_from=(date.fromisoformat(data["period_from"]) if data.get("period_from") else None),
        period_to=(date.fromisoformat(data["period_to"]) if data.get("period_to") else None),
        sources=tuple(
            SourceStamp(
                **{
                    **s,
                    "tables": tuple(s["tables"]),
                    "vintage": datetime.fromisoformat(s["vintage"]) if s["vintage"] else None,
                }
            )
            for s in data["sources"]
        ),
        checksums={
            source: Checksum(
                row_count=int(c["row_count"]),
                sum_qty_pcs=Decimal(c["sum_qty_pcs"]),
                sum_mass_g=Decimal(c["sum_mass_g"]),
                # `.get`, а не `[...]`: версии до окна 121 меры не несут — читаем как «не объявлена»
                # (`mass_fine_declared=False`, сумма 0), INV-5 для них чистоту не проверяет.
                # Просто ноль без маркера был бы ложным «объявлен ноль».
                sum_mass_fine_g=Decimal(c.get("sum_mass_fine_g") or 0),
                mass_fine_declared=c.get("sum_mass_fine_g") is not None,
                # Фича 008: руб-мера; отсутствующий ключ/null = «мера не объявлена».
                sum_rub=(Decimal(c["sum_rub"]) if c.get("sum_rub") is not None else None),
            )
            for source, c in data["checksums"].items()
        },
        readiness=ReadinessVerdict(
            stability=checks["stability"],
            propagation=checks["propagation"],
            thresholds=checks["thresholds"],
            decided_at=datetime.fromisoformat(readiness["decided_at"]),
            timeliness=timeliness,
        ),
    )


def _row_to_record(row: CaptureRow, grain: Grain) -> list[str]:
    # Окно 140: у balances mass_fine_g — пустая ячейка (мера не объявлена, ТЗ §8.2): архив
    # согласован с проводом; чтение пустой ячейки уже даёт Decimal(0) (окно 110).
    return [normalize(wire_value(row, name, grain)) for name in _FIELDS]


def _record_to_row(record: dict[str, str], grain: Grain) -> CaptureRow:
    def ref(value: str) -> bytes | None:
        return bytes.fromhex(value) if value else None

    def text(value: str) -> str | None:
        return value if grain == "detail" else None

    return CaptureRow(
        period=date.fromisoformat(record["period"]) if record["period"] else None,
        channel=record["channel"],
        analytic_group_code=record["analytic_group_code"],
        analytic_group_name=record["analytic_group_name"],
        source_code=record["source_code"],
        contract_type_d=record["contract_type_d"] == "1",
        use_flag=record["use_flag"] == "1",
        qty_pcs=Decimal(record["qty_pcs"]),
        mass_g=Decimal(record["mass_g"]),
        # Окно 110 (Э1-Б): без этого поля round-trip терял опубликованную меру молча — запись есть
        # (write_rows_csv_gz идёт по _FIELDS, где mass_fine_g уже есть), чтение отставало (найдено
        # гейтом /speckit-verify, замерено расхождением отпечатка ДО/ПОСЛЕ сериализации).
        mass_fine_g=Decimal(record["mass_fine_g"]) if record.get("mass_fine_g") else Decimal(0),
        request_ref=ref(record["request_ref"]),
        request_name=text(record["request_name"]),
        plan_ref=ref(record["plan_ref"]),
        plan_name=text(record["plan_name"]),
        cw_ref=ref(record["cw_ref"]),
        cw_name=text(record["cw_name"]),
        nomenclature_ref=ref(record["nomenclature_ref"]),
        plan_type_name=text(record["plan_type_name"]),
    )


def write_rows_csv_gz(path: Path, rows: list[CaptureRow], grain: Grain) -> None:
    """Строки захвата → `CSV.gz` в каноническом порядке (формат публикации).

    UTF-8 **с BOM**: файл открывают руками при разборе расхождений, а Excel без BOM ломает кириллицу.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=_DELIMITER, lineterminator="\n")
    writer.writerow(_FIELDS)
    for row in sort_canonically(rows, grain):
        writer.writerow(_row_to_record(row, grain))
    path.write_bytes(gzip.compress(buffer.getvalue().encode("utf-8-sig")))


def read_rows_csv_gz(path: Path, grain: Grain) -> list[CaptureRow]:
    text = gzip.decompress(path.read_bytes()).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text), delimiter=_DELIMITER)
    return [_record_to_row(record, grain) for record in reader]


class LocalCaptureStore:
    """Версии захвата в каталоге прогона (`FINPLAN_CAPTURE_DIR`)."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _version_dir(self, meta: CaptureMeta) -> Path:
        stamp = meta.as_of.strftime("%Y%m%dT%H%M%S")
        return self.root / f"{stamp}_{meta.grain}_{meta.fingerprint[:12]}"

    def prune_rows(self, meta: CaptureMeta) -> bool:
        """Удалить **строки** версии, сохранив метаданные; `True`, если строки были.

        Удаляется только `rows.csv.gz`; `meta.json` остаётся и получает статус `pruned` (FR-030,
        контракт §9). Это не педантизм: записанный оперативный план ссылается на `capture_id`, и
        ответ «на каких входах он посчитан» должен переживать ретенцию — контрольные суммы и паспорта
        источников занимают килобайты, а строки — гигабайты.

        Публичная операция, потому что удаление — часть ретенции (FR-029), а не внутреннее дело
        хранилища: раскладка каталогов остаётся приватной, а право «убрать эту версию» принадлежит
        вызывающему.
        """
        version_dir = self._version_dir(meta)
        rows_file = version_dir / _ROWS_FILE
        if not rows_file.exists():
            return False
        rows_file.unlink()
        pruned = CaptureMeta(**{**meta.__dict__, "status": "pruned"})
        (version_dir / _META_FILE).write_text(
            json.dumps(_meta_to_json(pruned), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        logger.info(
            "Ретенция: строки версии %s удалены, метаданные сохранены", version_dir.name
        )
        return True

    def save(self, meta: CaptureMeta, rows: list[CaptureRow]) -> CaptureMeta:
        """Записать версию атомарно; повтор с тем же ключом возвращает существующую (FR-024)."""
        self.root.mkdir(parents=True, exist_ok=True)
        target = self._version_dir(meta)
        if target.exists():
            existing = self._read_meta(target)
            if existing.status == "pruned":
                # Ключ совпал с версией, у которой строки уже удалены ретенцией. Вернуть её как есть
                # нельзя: вызывающий получил бы «успех» и метаданные, а `rows()` упал бы на отсутствующем
                # файле. Пишем строки заново и возвращаем версию в рабочее состояние — данные те же
                # (ключ включает отпечаток содержимого), значит это восстановление, а не новая версия.
                write_rows_csv_gz(target / _ROWS_FILE, rows, meta.grain)
                (target / _META_FILE).write_text(
                    json.dumps(_meta_to_json(meta), ensure_ascii=False, indent=2), encoding="utf-8"
                )
                logger.info(
                    "Захват %s был усечён ретенцией — строки восстановлены из повторного прогона",
                    target.name,
                )
                return meta
            logger.info(
                "Захват уже существует (as_of=%s, grain=%s, отпечаток=%s) — версия не создаётся",
                meta.as_of, meta.grain, meta.fingerprint[:12],
            )
            return existing

        tmp = self.root / f"{_TMP_PREFIX}{target.name}"
        if tmp.exists():
            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        try:
            write_rows_csv_gz(tmp / _ROWS_FILE, rows, meta.grain)
            (tmp / _META_FILE).write_text(
                json.dumps(_meta_to_json(meta), ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.rename(target)  # ровно этот шаг делает версию видимой
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        logger.info("Захват сохранён: %s (строк=%d)", target.name, meta.row_count)
        return meta

    def _read_meta(self, version_dir: Path) -> CaptureMeta:
        data = json.loads((version_dir / _META_FILE).read_text(encoding="utf-8"))
        return _meta_from_json(data)

    def versions(self, grain: Grain | None = None) -> list[CaptureMeta]:
        """**Читаемые** версии, новые первыми.

        Недособранные (`.building-*`) невидимы по построению; версии со статусом `pruned` исключены —
        их строк больше нет, и отдать такую версию потребителю значило бы обещать данные, которых
        не существует. Для аудита они доступны через `audit_versions()`.
        """
        return [m for m in self.audit_versions(grain) if m.status == "accepted"]

    def audit_versions(self, grain: Grain | None = None) -> list[CaptureMeta]:
        """Все версии, включая `pruned` — метаданные и контрольные суммы для аудита и трендов (FR-030)."""
        if not self.root.exists():
            return []
        found: list[CaptureMeta] = []
        for path in sorted(self.root.iterdir()):
            if not path.is_dir() or path.name.startswith(_TMP_PREFIX):
                continue
            if not (path / _META_FILE).exists():
                continue
            meta = self._read_meta(path)
            if meta.status == "rejected":
                continue
            if grain is not None and meta.grain != grain:
                continue
            found.append(meta)
        return sorted(found, key=lambda m: (m.as_of, m.created_at), reverse=True)

    def latest(self, grain: Grain | None = None) -> CaptureMeta | None:
        """Последняя версия — всех гранулярностей или заданной.

        Разделение обязательно (контракт §8): в недельный день потребитель, которому нужна лёгкая
        `summary`, иначе получил бы `detail` на сотни тысяч строк.
        """
        versions = self.versions(grain)
        return versions[0] if versions else None

    def rows(self, meta: CaptureMeta) -> list[CaptureRow]:
        return read_rows_csv_gz(self._version_dir(meta) / _ROWS_FILE, meta.grain)
