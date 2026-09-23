"""Контракт метаданных версии захвата и формата хранения — FR-019, FR-020, FR-028.

Проверяется то, что обещано потребителям контрактом §5: состав метаданных, круговой обход
«сохранили → прочитали» и атомарность появления версии. Метаданные — это ответ на вопрос «на каких
входах построен план» (принцип III), поэтому их состав фиксируется тестом, а не соглашением.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from src.capture.model import (
    CaptureMeta,
    CaptureRow,
    CheckResult,
    Checksum,
    ReadinessVerdict,
    SourceStamp,
)
from src.capture.store import LocalCaptureStore

AS_OF = datetime(2026, 8, 14, 9, 0, 19)

REQUIRED_META_FIELDS = {
    "capture_id",
    "as_of",
    "grain",
    "as_of_source",
    "status",
    "row_count",
    "fingerprint",
    "sources",
    "checksums",
    "readiness",
    "created_at",
    "created_by",
    "tool_version",
}

REQUIRED_SOURCE_FIELDS = {
    "source_code",
    "tables",
    "load_class",
    "vintage",
    "residual_gap_seconds",
    "cutoff_applied",
    "threshold_seconds",
}


def _rows() -> list[CaptureRow]:
    return [
        CaptureRow(
            period=date(2026, 8, 1),
            channel="Остатки ОСП",
            analytic_group_code="00002",
            analytic_group_name="Массовка",
            source_code="ФактПлан",
            contract_type_d=False,
            use_flag=True,
            qty_pcs=Decimal("10.000"),
            mass_g=Decimal("20.500"),
        )
    ]


def _meta(fingerprint: str = "a" * 64) -> CaptureMeta:
    check = CheckResult(name="stability", status="passed", detail="две одинаковые пробы")
    return CaptureMeta(
        as_of=AS_OF,
        grain="summary",
        as_of_source="max_non_rollbackable",
        status="accepted",
        row_count=1,
        fingerprint=fingerprint,
        sources=(
            SourceStamp(
                source_code="ФактПлан",
                tables=("Документы.План", "Документы.План.Товары"),
                load_class="incremental",
                vintage=datetime(2026, 8, 14, 8, 55, 0),
                residual_gap_seconds=319,
                cutoff_applied=True,
                threshold_seconds=86400,
            ),
        ),
        checksums={
            "ФактПлан": Checksum(
                row_count=1, sum_qty_pcs=Decimal("10.000"), sum_mass_g=Decimal("20.500")
            )
        },
        readiness=ReadinessVerdict(
            stability=check,
            propagation=CheckResult(name="propagation", status="passed", detail="20/20"),
            thresholds=CheckResult(name="thresholds", status="passed", detail="разрыв 319 с"),
            decided_at=AS_OF,
        ),
        created_at=AS_OF,
        created_by="tester",
        tool_version="2.5.0",
    )


def test_meta_json_contains_every_contract_field(tmp_path: Path) -> None:
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())
    meta_file = next(tmp_path.glob("*/meta.json"))
    data = json.loads(meta_file.read_text(encoding="utf-8"))
    assert REQUIRED_META_FIELDS <= set(data)


def test_every_source_carries_class_and_residual_gap(tmp_path: Path) -> None:
    """Класс и разрыв по КАЖДОМУ источнику — обязательны (контракт §5, принцип IX)."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())
    data = json.loads(next(tmp_path.glob("*/meta.json")).read_text(encoding="utf-8"))
    for source in data["sources"]:
        assert REQUIRED_SOURCE_FIELDS <= set(source)


def test_readiness_records_successful_checks_too(tmp_path: Path) -> None:
    """«Проверка не проводилась» и «проверка прошла» обязаны различаться в аудите."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())
    data = json.loads(next(tmp_path.glob("*/meta.json")).read_text(encoding="utf-8"))
    readiness = data["readiness"]
    assert readiness["overall"] == "passed"
    for name in ("stability", "propagation", "thresholds"):
        assert readiness[name]["status"] == "passed"
        assert readiness[name]["detail"]


def test_meta_survives_a_round_trip(tmp_path: Path) -> None:
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())
    restored = store.latest("summary")
    assert restored is not None
    assert restored.as_of == AS_OF
    assert restored.checksums["ФактПлан"].sum_mass_g == Decimal("20.500")
    assert restored.sources[0].load_class == "incremental"
    assert restored.readiness.overall == "passed"


def test_rows_survive_a_round_trip(tmp_path: Path) -> None:
    store = LocalCaptureStore(tmp_path)
    meta = store.save(_meta(), _rows())
    assert store.rows(meta) == _rows()


def test_rows_file_is_gzipped_csv_with_header(tmp_path: Path) -> None:
    """Формат — тот же, что требует публикация: включение REQ-7 не должно менять сериализацию."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())
    raw = gzip.decompress(next(tmp_path.glob("*/rows.csv.gz")).read_bytes()).decode("utf-8-sig")
    header = raw.splitlines()[0]
    assert header.startswith("period;channel;analytic_group_code")
    assert header.count(";") == 17, "18 колонок контракта (окно 110: +mass_fine_g)"


def test_timeliness_survives_a_round_trip(tmp_path: Path) -> None:
    """Окно 107, `REQ-1`: своевременность сохраняется и восстанавливается — не только пропагация.

    Регрессия окна 106, круг 2 (`docs/gates/106-review.md`, deferred 1): `readiness` в `meta.json`
    собирался из `meta.readiness.checks`, а `timeliness` в `checks` сознательно не входит (модель,
    `ReadinessVerdict.timeliness`) — значит поле никогда не попадало в файл, и на повторе с тем же
    ключом `store.save` возвращал `existing`, прочитанный с диска, у которого `timeliness is None`.
    """
    check = CheckResult(
        name="timeliness",
        status="passed",
        detail="просрочка сверх срока есть: Документы.План → …Обороты: 19/20; срок 2026-08-14T08:30:00",
        facts={"due_by": "2026-08-14T08:30:00", "pairs": [{"document": "Документы.План"}]},
    )
    meta = replace(
        _meta(),
        readiness=ReadinessVerdict(
            stability=CheckResult("stability", "passed", "две одинаковые пробы"),
            propagation=CheckResult("propagation", "passed", "20/20"),
            thresholds=CheckResult("thresholds", "passed", "разрыв 319 с"),
            decided_at=AS_OF,
            timeliness=check,
        ),
    )
    store = LocalCaptureStore(tmp_path)
    store.save(meta, _rows())

    repeat = store.save(meta, _rows())
    assert repeat.readiness.timeliness is not None, (
        "повтор с тем же ключом вернул `existing` без своевременности — паспорт отдал бы «сигнал "
        "выключен» вместо просрочки"
    )
    assert repeat.readiness.timeliness.facts["due_by"] == "2026-08-14T08:30:00"
    assert repeat.readiness.timeliness.facts["pairs"] == [{"document": "Документы.План"}]

    restored = store.latest("summary")
    assert restored is not None and restored.readiness.timeliness is not None
    assert restored.readiness.timeliness.detail == check.detail


def test_a_verdict_without_a_timeliness_probe_restores_none(tmp_path: Path) -> None:
    """Проба не выполнялась (`timeliness=None`) — восстановление не выдумывает её, а не падает."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())
    restored = store.latest("summary")
    assert restored is not None
    assert restored.readiness.timeliness is None


def test_a_pre_107_meta_json_without_the_timeliness_key_at_all_still_reads(tmp_path: Path) -> None:
    """Совместимость — не с текущим писателем (тот всегда пишет ключ, даже `null`), а с АРХИВОМ.

    Найдено гейтом `review` окна 107: мутант `readiness["timeliness"]` вместо
    `readiness.get("timeliness")` в `_meta_from_json` давал **669 passed** — предыдущая версия теста
    проверяла только текущего писателя (ключ всегда есть, со значением `null`), а не артефакт,
    снятый ДО этого окна, где ключа "timeliness" в `meta.json` нет вовсе. Регресс без `.get` — не
    потеря сигнала, а `KeyError` на каждом уже лежащем на диске каталоге (`audit_versions`/`latest`).
    """
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())
    meta_file = next(tmp_path.glob("*/meta.json"))
    data = json.loads(meta_file.read_text(encoding="utf-8"))
    assert "timeliness" in data["readiness"], "фикстура уже не пишет ключ — тест придётся пересмотреть"
    del data["readiness"]["timeliness"]
    meta_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    restored = store.latest("summary")
    assert restored is not None, "разбор архива без ключа timeliness обязан не падать"
    assert restored.readiness.timeliness is None


def test_saving_the_same_capture_twice_does_not_create_a_second_version(tmp_path: Path) -> None:
    """Идемпотентность по (as_of, grain, отпечаток) — повтор после таймаута безопасен (FR-024)."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())
    store.save(_meta(), _rows())
    assert len(store.versions()) == 1


def test_different_fingerprint_makes_a_new_version(tmp_path: Path) -> None:
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(fingerprint="a" * 64), _rows())
    store.save(_meta(fingerprint="b" * 64), _rows())
    assert len(store.versions()) == 2


def test_unfinished_version_is_invisible(tmp_path: Path) -> None:
    """Недособранная версия не видна потребителю (FR-020): каталог `.building-*` игнорируется."""
    store = LocalCaptureStore(tmp_path)
    (tmp_path / ".building-20260814T090019_summary_deadbeef").mkdir(parents=True)
    assert store.versions() == []


def test_failed_save_does_not_destroy_the_previous_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Неудачный захват не затирает удачный предыдущий (FR-021).

    Сбой моделируется на записи строк — самом длинном шаге, где обрыв реально возможен (диск, память,
    прерывание задания). Важно проверить не сам сбой, а его последствия: прежняя версия цела, мусора
    не осталось.
    """
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())

    def explode(*_args: object, **_kwargs: object) -> None:
        raise OSError("диск закончился на середине записи")

    monkeypatch.setattr("src.capture.store.write_rows_csv_gz", explode)
    with pytest.raises(OSError):
        store.save(_meta(fingerprint="c" * 64), _rows())

    assert len(store.versions()) == 1
    assert not list(tmp_path.glob(".building-*")), "временный каталог должен быть убран"


def test_latest_respects_the_requested_grain(tmp_path: Path) -> None:
    """Иначе в недельный день потребитель `summary` получил бы `detail` на сотни тысяч строк."""
    store = LocalCaptureStore(tmp_path)
    store.save(_meta(), _rows())
    detail_meta = CaptureMeta(**{**_meta("d" * 64).__dict__, "grain": "detail"})
    store.save(detail_meta, _rows())

    assert store.latest("summary") is not None
    latest_summary = store.latest("summary")
    assert latest_summary is not None and latest_summary.grain == "summary"
    latest_detail = store.latest("detail")
    assert latest_detail is not None and latest_detail.grain == "detail"


def test_idempotency_key_includes_moment_and_grain() -> None:
    """Одинаковое содержимое на РАЗНЫХ моментах — две версии, а не повтор (например, выходные)."""
    meta = _meta()
    other_day = CaptureMeta(**{**meta.__dict__, "as_of": datetime(2026, 8, 15, 9, 0, 19)})
    assert meta.idempotency_key != other_day.idempotency_key
