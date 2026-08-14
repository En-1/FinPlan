"""Модели свежести источников и момента данных `as_of` — specs/003-*/data-model.md.

Рамка — принцип IX конституции («Единый момент данных»): отчёт описывает ОДИН момент по оси времени
загрузки/изменения в BI, а не смесь срезов. Свежесть каждой таблицы фиксируется, чтобы неполноту
нельзя было скрыть (принцип V).

## Поправка 2026-08-06 (конституция 1.2.0, spec FR-032…FR-036)

1. Классов источников **три**, а не два: `incremental` | `snapshot` | `upsert_aggregate`. Снимки и
   upsert-агрегаты **не-откатываемые** — их прошлых значений в BI нет, поэтому отсечка не
   восстанавливает состояние на `as_of`, а лишь удаляет строки.
2. `as_of` = `MAX(watermark)` по не-откатываемым (правило `MIN` отменено).
3. У таблицы две метки времени: `vintage` = `MAX(AdmInserted)` (когда строки загружены) и
   `last_touch` = `MAX(COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted))` (когда их последний раз
   касались). Для решений используется `watermark` = `last_touch or vintage` — по той же оси, по
   которой выполняется отсечка; обе величины печатаются, потому что для upsert-таблиц они отвечают
   на разные вопросы.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

SourceKindClass = Literal["fact", "dimension"]
"""fact — документы/регистры (участвуют в расчёте as_of); dimension — справочники (не участвуют)."""

AsOfPolicy = Literal["strict", "latest"]
"""strict — as_of по правилу FR-032 + отсечка инкрементальных; latest — без выравнивания (диагностика)."""

AsOfSource = Literal["max_non_rollbackable", "min_incremental", "cli", "none"]
"""Чем определён as_of. `min_fact` (правило MIN) отменён поправкой 1.2.0 и удалён из типа намеренно:
оставленное значение позволило бы старому коду молча продолжать работать по отменённому правилу."""

PropagationStatus = Literal["ok", "lag", "no_data"]

LoadMode = Literal["incremental", "snapshot", "upsert_aggregate"]
"""incremental — строка = объект/движение, отсечка восстанавливает состояние на as_of;
snapshot — таблица перезаписывается целиком (одно значение `AdmInserted`), откат невозможен;
upsert_aggregate — агрегат регистра, строки-бакеты периодов переписываются на месте: прошлых значений
ресурсов в BI нет, поэтому отсечка не откатывает состояние, а только удаляет бакеты."""

NON_ROLLBACKABLE_MODES: frozenset[str] = frozenset({"snapshot", "upsert_aggregate"})
"""Классы, для которых откат к `as_of` невозможен → их момент диктует `as_of` (правило 12)."""

Cadence = Literal["intraday", "daily"]
"""Наблюдаемая каденция загрузки в BI (три независимых замера + замер №4)."""

InvariantScope = Literal["block", "row", "published"]
"""block — база блока (агрегат, блокирующий); row — построчная диагностика;
published — публикуемое население блока (`Поле1 > 0` + фильтр `ДатаАктуальности`), блокирующий:
тождество на базе не валидирует опубликованные числа (FR-037.2)."""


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
    """Свежесть одной таблицы-источника на момент замера.

    `vintage` — `MAX(AdmInserted)`: когда загружены самые новые строки.
    `last_touch` — `MAX(COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted))`: когда таблицу последний раз
    касались (у таблиц без этих колонок — `None`).

    **Две оси, и они разные.** `as_of` считается по `watermark = last_touch or vintage` — иначе момент
    upsert-агрегата занижался бы до времени первой загрузки его бакетов, и не-откатываемый источник
    объявлял бы момент, до которого уже успел измениться. **Отсечка** же идёт по оси создания
    (`AdmInserted`, конституция 1.4.0): строка, созданная до `as_of` и изменённая после, остаётся в
    выборке. Сведение осей — регресс: см. `src/db/cutoff.py`.
    """

    table: str
    kind: SourceKindClass
    vintage: datetime | None
    measured_at: datetime
    blocks: tuple[str, ...] = ()
    in_as_of: bool = True
    load_mode: LoadMode = "incremental"
    note: str | None = None
    last_touch: datetime | None = None

    def __post_init__(self) -> None:
        for label, value in (("свежесть", self.vintage), ("время изменения", self.last_touch)):
            if value is not None and value > self.measured_at:
                raise ValueError(
                    f"{self.table}: {label} {value} новее момента замера {self.measured_at} — "
                    "ошибка данных источника"
                )

    @property
    def watermark(self) -> datetime | None:
        """Момент, до которого таблица заведомо не менялась — ось отсечки и расчёта `as_of`."""
        return self.last_touch or self.vintage

    @property
    def is_rollbackable(self) -> bool:
        """Можно ли откатить таблицу к `as_of` отсечкой (правило 12 docs/data-freshness.md)."""
        return self.load_mode not in NON_ROLLBACKABLE_MODES

    @property
    def lag_seconds(self) -> int | None:
        """Отставание в секундах; None — если свежесть неопределима (таблица пуста)."""
        if self.watermark is None:
            return None
        return int((self.measured_at - self.watermark).total_seconds())

    @property
    def is_empty(self) -> bool:
        return self.vintage is None and self.last_touch is None

    def gap_seconds(self, as_of: datetime | None) -> int | None:
        """Остаточный разрыв `as_of − watermark` в секундах (FR-036).

        `None` — разрыва нет (таблица не старше `as_of`) либо `as_of` не применён. Отрицательный
        разрыв не бывает: таблица новее `as_of` отсекается, а не «опережает» его.
        """
        if as_of is None or self.watermark is None:
            return None
        gap = int((as_of - self.watermark).total_seconds())
        return gap if gap > 0 else None


@dataclass(frozen=True)
class SourceGap:
    """Остаточный разрыв одного источника: `as_of − watermark` (FR-036).

    Разрыв — не дефект реализации, а измеренная цена согласованности: источник грузится своим батчем и
    на объявленный момент отстаёт. Замалчивать его нельзя (принцип V), устранить отсечкой невозможно.
    """

    table: str
    load_mode: LoadMode
    gap_seconds: int
    watermark: datetime | None = None


@dataclass(frozen=True)
class AsOfDecision:
    """Итог решения о моменте данных прогона: политика, as_of, чем он определён, разрывы, предупреждения.

    `limiting_tables` — таблицы, ЗАДАВШИЕ `as_of` (с поправкой 2026-08-06 это самые новые
    не-откатываемые, а не самые отставшие фактовые: момент диктуют те, кого нельзя откатить).
    """

    policy: AsOfPolicy
    as_of: datetime | None
    source: AsOfSource
    measured_at: datetime
    freshness: tuple[SourceFreshness, ...]
    limiting_tables: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    residual_gaps: tuple[SourceGap, ...] = ()

    @property
    def lag_seconds(self) -> int | None:
        if self.as_of is None:
            return None
        return int((self.measured_at - self.as_of).total_seconds())

    @property
    def max_gap_seconds(self) -> int | None:
        """Максимальный остаточный разрыв по источникам — агрегат для шапки отчёта (FR-036)."""
        if not self.residual_gaps:
            return None
        return max(g.gap_seconds for g in self.residual_gaps)

    def watermark_of(self, table: str) -> datetime | None:
        for f in self.freshness:
            if f.table == table:
                return f.watermark
        return None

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
    """Нарушение тождества баланса: `block`/`published` — блокирующие, `row` — диагностика.

    FR-023, FR-024a, FR-037.2. `published` блокирует наравне с `block`: расхождение на публикуемом
    населении означает, что опубликованные числа не воспроизводятся независимым пересчётом, а это
    ровно тот класс дефектов, против которого написан принцип I.
    """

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
        return self.scope in ("block", "published") and self.delta != 0
