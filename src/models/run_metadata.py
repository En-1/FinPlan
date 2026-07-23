"""Метаданные прогона — contracts/extraction-output.md, раздел «Метаданные прогона».

Пишутся в каждый выходной артефакт (выгрузка + отчёт о сверке), чтобы результат был прослеживаем до
конкретной версии резолвленных параметров (принцип I конституции: «числа == источник»).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Literal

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
    period_params: PeriodParams
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    run_timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    resolved_guid_params_version: str = RESOLVED_GUID_PARAMS_VERSION
    coverage_status: CoverageStatus = "full"
