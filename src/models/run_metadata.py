"""Метаданные прогона — contracts/extraction-output.md, раздел «Метаданные прогона».

Пишутся в каждый выходной артефакт (выгрузка + отчёт о сверке), чтобы результат был прослеживаем до
конкретной версии резолвленных параметров (принцип I конституции: «числа == источник»).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Literal

from src.models.freshness import AsOfDecision, PropagationResult, SourceFreshness

CoverageStatus = Literal["full", "partial"]

RESOLVED_GUID_PARAMS_VERSION = "params.md@2026-07-23"  # обновляется при каждой правке params.md (T040/verify)


@dataclass(frozen=True)
class PeriodParams:
    date0: date
    date1: date
    date2: date
    date3: date
    today: date
    shipping_end1: date
    shipping_end2: date


@dataclass(frozen=True)
class RunMetadata:
    """Метаданные прогона. С фичи 003 включают момент данных `as_of` и свежесть всех источников.

    `as_of_decision` — обязательная часть аудита входов (конституция, принципы III и IX): по ней
    видно, на какой момент построены числа, что этот момент опустило и какие предупреждения выданы.
    """

    period_params: PeriodParams
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    run_timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    resolved_guid_params_version: str = RESOLVED_GUID_PARAMS_VERSION
    coverage_status: CoverageStatus = "full"
    as_of_decision: AsOfDecision | None = None
    propagation: tuple[PropagationResult, ...] = ()
    freshness_end: tuple[SourceFreshness, ...] = ()
    result_valid: bool = True

    @property
    def as_of(self) -> datetime | None:
        return self.as_of_decision.as_of if self.as_of_decision else None

    def as_of_dict(self) -> dict[str, object]:
        """Сериализация момента данных для JSON-вывода CLI и отчётов (contracts/freshness-report.md)."""
        d = self.as_of_decision
        if d is None:
            return {"as_of": None, "as_of_policy": None, "as_of_source": "none"}
        return {
            "as_of": d.as_of.isoformat() if d.as_of else None,
            "as_of_policy": d.policy,
            "as_of_source": d.source,
            "as_of_measured_at": d.measured_at.isoformat(),
            "as_of_lag_seconds": d.lag_seconds,
            "limiting_tables": list(d.limiting_tables),
            "as_of_warnings": list(d.warnings),
            "source_freshness": [
                {
                    "table": f.table,
                    "kind": f.kind,
                    "load_mode": f.load_mode,
                    "in_as_of": f.in_as_of,
                    "vintage": f.vintage.isoformat() if f.vintage else None,
                    "lag_seconds": f.lag_seconds,
                }
                for f in d.freshness
            ],
            "propagation": [
                {
                    "document": p.document,
                    "register": p.register,
                    "checked": p.documents_checked,
                    "with_movements": p.documents_with_movements,
                    "status": p.status,
                }
                for p in self.propagation
            ],
            "result_valid": self.result_valid,
        }
