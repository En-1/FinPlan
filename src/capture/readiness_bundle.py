"""Бандл готовности поезда (М2): вердикт readiness и решение `as_of` между процессами прогона.

Поезд (`scheduled.run`) вычисляет готовность ОДИН раз и передаёт её трём сабпроцессам зерён файлом;
зерно 2/3 не перепроверяет свежесть после общего вердикта (решение владельца 8.12 20:45,
`docs/process/planning-handoff.md`). Бандл — внутренний артефакт прогона: переписывается каждым
поездом, не публикуется, соседям не обещается.

Форма блока `readiness` — ТА ЖЕ, что в `meta.json` версии (`store._meta_to_json`): одна точка правды
для JSON-формы вердикта, четвёртой расходящейся копии не заводим (форма записи `meta.json` не меняется
ни байтом — защищено контракт-тестами). Чтение различает две строгости ключа `timeliness`: бандл
обязан нести ключ (наша форма, пишем всегда); `meta.json` версий до окна 107 его не имеет и читается
толерантно — «проба не выполнялась», не падение (legacy-конвенция `store`).
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from src.capture.model import CheckResult, ReadinessVerdict
from src.models.errors import FinplanRunError, StaleDataError
from src.models.freshness import AsOfDecision, SourceFreshness, SourceGap

#: Дефолтный путь бандла поезда (рядом с журналом `out/`); env-переопределение —
#: `FINPLAN_READINESS_BUNDLE` (симметрия `FINPLAN_SYNC_JOURNAL`), сабпроцессам путь передаётся
#: CLI-флагом `--readiness`, не наследованием (research.md R2: env невидим и утекает в ручные прогоны).
DEFAULT_BUNDLE_PATH = "out/readiness-bundle.json"

#: Версия формы бандла. Несовпадение — явный отказ чтения (FR-007), не «прочитала как смогла».
BUNDLE_SCHEMA = 1


class ReadinessBundleError(FinplanRunError):
    """Бандл готовности не читается: отсутствует, бит или чужой формы. Тихого возврата к пробам нет."""

    exit_code = 10


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _from_iso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


def readiness_to_json(verdict: ReadinessVerdict) -> dict[str, object]:
    """Вердикт → JSON-форма. Единственная форма: `meta.json` версии и бандл поезда пишут её одинаково.

    Порядок ключей фиксирован (`overall`, `decided_at`, проверки, `timeliness`) — байтово совпадает с
    прежней записью `store._meta_to_json`.
    """
    return {
        "overall": verdict.overall,
        "decided_at": verdict.decided_at.isoformat(),
        **{c.name: asdict(c) for c in verdict.checks},
        "timeliness": asdict(verdict.timeliness) if verdict.timeliness is not None else None,
    }


def readiness_from_json(data: Any, *, legacy_timeliness: bool = False) -> ReadinessVerdict:
    """JSON-форма → вердикт. Расхождение формы падает при разборе конкретного поля (конвенция `store`).

    `legacy_timeliness=True` — чтение `meta.json` версий до окна 107: ключа `timeliness` нет, это
    «проба не выполнялась» (`None`), а не ошибка. Бандл (умолчание, строго) ключа быть не обязан
    только если поле легитимно `null` — отсутствующий ключ = битая форма.
    """
    checks = {
        name: CheckResult(**data[name]) for name in ("stability", "propagation", "thresholds")
    }
    raw_timeliness = data.get("timeliness") if legacy_timeliness else data["timeliness"]
    timeliness = CheckResult(**raw_timeliness) if raw_timeliness is not None else None
    return ReadinessVerdict(
        stability=checks["stability"],
        propagation=checks["propagation"],
        thresholds=checks["thresholds"],
        decided_at=datetime.fromisoformat(data["decided_at"]),
        timeliness=timeliness,
    )


def _freshness_to_json(f: SourceFreshness) -> dict[str, object]:
    return {
        "table": f.table,
        "kind": f.kind,
        "vintage": _iso(f.vintage),
        "measured_at": f.measured_at.isoformat(),
        "blocks": list(f.blocks),
        "in_as_of": f.in_as_of,
        "load_mode": f.load_mode,
        "note": f.note,
        "last_touch": _iso(f.last_touch),
    }


def _freshness_from_json(d: Any) -> SourceFreshness:
    return SourceFreshness(
        table=d["table"],
        kind=d["kind"],
        vintage=_from_iso(d["vintage"]),
        measured_at=datetime.fromisoformat(d["measured_at"]),
        blocks=tuple(d["blocks"]),
        in_as_of=bool(d["in_as_of"]),
        load_mode=d["load_mode"],
        note=d.get("note"),
        last_touch=_from_iso(d.get("last_touch")),
    )


def _gap_from_json(g: Any) -> SourceGap:
    return SourceGap(
        table=g["table"],
        load_mode=g["load_mode"],
        gap_seconds=int(g["gap_seconds"]),
        watermark=_from_iso(g.get("watermark")),
    )


def decision_to_json(decision: AsOfDecision) -> dict[str, object]:
    """Решение `as_of` → JSON: политика, момент, лимитирующие таблицы, предупреждения, разрывы и
    снимок свежести 44 таблиц (водяные знаки — вход гейта отсечки и паспортов источников)."""
    return {
        "policy": decision.policy,
        "as_of": _iso(decision.as_of),
        "source": decision.source,
        "measured_at": decision.measured_at.isoformat(),
        "limiting_tables": list(decision.limiting_tables),
        "warnings": list(decision.warnings),
        "residual_gaps": [
            {**asdict(g), "watermark": _iso(g.watermark)} for g in decision.residual_gaps
        ],
        "freshness": [_freshness_to_json(f) for f in decision.freshness],
    }


def decision_from_json(data: Any) -> AsOfDecision:
    """JSON → решение `as_of` (обратная к `decision_to_json`)."""
    return AsOfDecision(
        policy=data["policy"],
        as_of=_from_iso(data["as_of"]),
        source=data["source"],
        measured_at=datetime.fromisoformat(data["measured_at"]),
        freshness=tuple(_freshness_from_json(f) for f in data["freshness"]),
        limiting_tables=tuple(data["limiting_tables"]),
        warnings=tuple(data["warnings"]),
        residual_gaps=tuple(_gap_from_json(g) for g in data["residual_gaps"]),
    )


def save_bundle(
    path: str | Path, readiness: ReadinessVerdict, decision: AsOfDecision
) -> Path:
    """Записать бандл поезда (перед стартом зерён). Каталог создаётся, файл переписывается."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": BUNDLE_SCHEMA,
        "readiness": readiness_to_json(readiness),
        "decision": decision_to_json(decision),
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def load_bundle(path: str | Path) -> tuple[ReadinessVerdict, AsOfDecision]:
    """Прочитать бандл → (вердикт, решение). Битый/отсутствующий/чужой — явная ошибка (FR-007).

    Свежесть восстанавливается как `decision.freshness` — тот же кортеж, что возвращает
    `check_readiness` (решение несёт его без изменений с `decide_as_of`).
    """
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReadinessBundleError(f"бандл готовности не читается: {target} ({exc})") from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ReadinessBundleError(f"бандл готовности бит (не JSON): {target} ({exc})") from exc
    if not isinstance(data, dict) or data.get("schema") != BUNDLE_SCHEMA:
        seen = data.get("schema") if isinstance(data, dict) else type(data).__name__
        raise ReadinessBundleError(
            f"бандл готовности {target}: неизвестная форма (schema={seen!r}, ожидается {BUNDLE_SCHEMA})"
        )
    try:
        return readiness_from_json(data["readiness"]), decision_from_json(data["decision"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ReadinessBundleError(f"бандл готовности {target}: поля не совпадают с формой ({exc})") from exc


def bundle_period_guard(decision: AsOfDecision, period_end: date | None) -> None:
    """FR-019 для бандла: чужой момент не принимается вслепую против запрашиваемого периода.

    То же условие, что поднимает `decide_as_of(period_end=...)` для собственного замера; нужно зерну
    `capture` с `--readiness`: поезд считал вердикт для СВОЕГО периода, а ручной прогон может нести
    другой `--date3`.
    """
    if period_end is not None and decision.as_of is not None and decision.as_of.date() < period_end:
        # Тот же класс, что поднимает decide_as_of для собственного замера (FR-019): код 12,
        # «отчитываться за период, данных по которому нет, нельзя».
        raise StaleDataError(
            f"as_of {decision.as_of.date()} из бандла раньше границы запрашиваемого периода "
            f"{period_end}: бандл не подходит к этому --date3 (FR-019)"
        )
