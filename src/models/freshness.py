"""Модели свежести источников и момента данных `as_of` — specs/003-*/data-model.md.

Рамка — принцип IX конституции («Единый момент данных»): отчёт описывает ОДИН момент по оси
`AdmInserted` (время загрузки в BI), а не смесь срезов. Свежесть каждой таблицы фиксируется, чтобы
неполноту нельзя было скрыть (принцип V).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

SourceKindClass = Literal["fact", "dimension"]
"""fact — документы/регистры (входят в MIN при расчёте as_of); dimension — справочники (не входят)."""

AsOfPolicy = Literal["strict", "latest"]
"""strict — as_of = MIN по фактовым таблицам + отсечка; latest — без выравнивания (диагностика)."""

AsOfSource = Literal["min_fact", "cli", "none"]

PropagationStatus = Literal["ok", "lag", "no_data"]

LoadMode = Literal["incremental", "snapshot"]
"""incremental — строки добавляются (отсечка корректна); snapshot — таблица перезаписывается целиком."""

Cadence = Literal["intraday", "daily"]
"""Наблюдаемая каденция загрузки в BI (три независимых замера + замер №4)."""

InvariantScope = Literal["block", "row"]


def humanize_lag(seconds: int | None) -> str:
    """Отставание в человекочитаемом виде. `None` — свежесть неопределима (таблица пуста)."""
    if seconds is None:
        return "нет данных"
    days, rem = divmod(int(timedelta(seconds=seconds).total_seconds()), 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days} сут {hours} ч {minutes} мин"
    if hours:
        return f"{hours} ч {minutes} мин"
    if minutes:
        return f"{minutes} мин {secs} с"
    return f"{secs} с"


@dataclass(frozen=True)
class SourceFreshness:
    """Свежесть одной таблицы-источника: `MAX(AdmInserted)` на момент замера."""

    table: str
    kind: SourceKindClass
    vintage: datetime | None
    measured_at: datetime
    blocks: tuple[str, ...] = ()
    in_as_of: bool = True
    load_mode: LoadMode = "incremental"
    note: str | None = None

    def __post_init__(self) -> None:
        if self.vintage is not None and self.vintage > self.measured_at:
            raise ValueError(
                f"{self.table}: свежесть {self.vintage} новее момента замера {self.measured_at} — "
                "ошибка данных источника"
            )

    @property
    def lag_seconds(self) -> int | None:
        """Отставание в секундах; None — если свежесть неопределима (таблица пуста)."""
        if self.vintage is None:
            return None
        return int((self.measured_at - self.vintage).total_seconds())

    @property
    def is_empty(self) -> bool:
        return self.vintage is None


@dataclass(frozen=True)
class AsOfDecision:
    """Итог решения о моменте данных прогона: политика, as_of, чем он ограничен, предупреждения."""

    policy: AsOfPolicy
    as_of: datetime | None
    source: AsOfSource
    measured_at: datetime
    freshness: tuple[SourceFreshness, ...]
    limiting_tables: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def lag_seconds(self) -> int | None:
        if self.as_of is None:
            return None
        return int((self.measured_at - self.as_of).total_seconds())

    @property
    def is_consistent_slice(self) -> bool:
        """False для политики `latest` — срез несогласован и годен только для диагностики."""
        return self.policy == "strict"

    def fact_freshness(self) -> tuple[SourceFreshness, ...]:
        return tuple(f for f in self.freshness if f.in_as_of)

    def dimension_freshness(self) -> tuple[SourceFreshness, ...]:
        return tuple(f for f in self.freshness if not f.in_as_of)


@dataclass(frozen=True)
class PropagationResult:
    """Результат проверки доезда движений по паре «документ → регистр» (FR-021)."""

    document: str
    register: str
    documents_checked: int
    documents_with_movements: int
    oldest_missing: datetime | None = None

    @property
    def status(self) -> PropagationStatus:
        if self.documents_checked == 0:
            return "no_data"
        return "ok" if self.documents_with_movements == self.documents_checked else "lag"

    @property
    def is_ok(self) -> bool:
        """`no_data` НЕ считается `ok` — проверка в этом случае неинформативна (FR-021)."""
        return self.status == "ok"


@dataclass(frozen=True)
class InvariantViolation:
    """Нарушение тождества баланса: `block` — блокирующее, `row` — диагностика (FR-023, FR-024a)."""

    scope: InvariantScope
    block: str
    left: Decimal
    right: Decimal
    period: str | None = None
    key: str | None = None

    @property
    def delta(self) -> Decimal:
        return self.left - self.right

    @property
    def is_blocking(self) -> bool:
        return self.scope == "block" and self.delta != 0
