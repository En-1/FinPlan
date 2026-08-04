"""Инварианты баланса — блокирующий assert на уровне блока + построчная диагностика (FR-023, FR-024a).

Цель — превратить класс дефектов «правдоподобно, но неверно» в громкий отказ. Тождество остатков
заявок по четырём ресурсам регистра:

    Заказ − Корректировка − Собрано − Отправлено  ==  нетто + резерв + (размещение − собрано_разм)

Проверка имеет смысл только потому, что стороны считаются **независимыми** запросами: левая — из
источника остатков, правая — из результата блока плюс отдельные агрегаты резерва и размещения. Если
хотя бы один член посчитан на другом `as_of`, суммы разойдутся — именно это и требуется поймать
(FR-024). Считать обе стороны из одного выражения было бы тавтологией: тождество выполнялось бы
алгебраически всегда и не поймало бы ничего.

Уровень блокирующей проверки — **агрегат блока × периода** (решение владельца, /speckit-clarify).
Построчные расхождения выводятся в отчёт о сверке как диагностика (FR-024a): на агрегате взаимно
компенсирующиеся ошибки по строкам не видны, и молча терять эту информацию нельзя (принцип V).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal

from src.models.errors import InvariantError
from src.models.freshness import InvariantViolation

logger = logging.getLogger("finplan")

# Допуск по штукам — 0: КоличествоШт в 1С целочисленный, «почти сходится» здесь не бывает.
PCS_TOLERANCE = Decimal(0)


@dataclass(frozen=True)
class BalanceTerms:
    """Члены тождества баланса, посчитанные независимо друг от друга, на ОДНОМ `as_of`."""

    block: str
    ordered: Decimal
    corrected: Decimal
    assembled: Decimal
    shipped: Decimal
    netto: Decimal
    reserve: Decimal
    placement: Decimal
    period: str | None = None
    key: str | None = None

    @property
    def left(self) -> Decimal:
        return self.ordered - self.corrected - self.assembled - self.shipped

    @property
    def right(self) -> Decimal:
        return self.netto + self.reserve + self.placement


def check_identity(terms: BalanceTerms, *, scope: str = "block") -> InvariantViolation | None:
    """Проверить тождество для одного набора членов. `None` — тождество выполняется."""
    if abs(terms.left - terms.right) <= PCS_TOLERANCE:
        return None
    return InvariantViolation(
        scope="block" if scope == "block" else "row",
        block=terms.block,
        left=terms.left,
        right=terms.right,
        period=terms.period,
        key=terms.key,
    )


def assert_block_identity(terms: list[BalanceTerms]) -> None:
    """Блокирующая проверка тождества на агрегатах блоков (FR-023). Нарушение → `InvariantError`."""
    violations = [v for v in (check_identity(t, scope="block") for t in terms) if v is not None]
    if not violations:
        logger.info("Инварианты баланса: тождество выполняется по всем блокам (%d)", len(terms))
        return
    details = "; ".join(
        f"{v.block}"
        + (f"/{v.period}" if v.period else "")
        + f": слева {v.left}, справа {v.right}, Δ={v.delta}"
        for v in violations
    )
    raise InvariantError(
        "Нарушено тождество баланса на уровне блока — результат недостоверен и не публикуется. "
        "Наиболее вероятная причина: члены формулы посчитаны на разных as_of. " + details
    )


def row_diagnostics(terms: list[BalanceTerms]) -> tuple[InvariantViolation, ...]:
    """Построчные расхождения того же тождества — диагностика, прогон НЕ роняет (FR-024a)."""
    violations = tuple(
        v for v in (check_identity(t, scope="row") for t in terms) if v is not None
    )
    if violations:
        total = sum((abs(v.delta) for v in violations), Decimal(0))
        logger.warning(
            "Инварианты баланса (построчно): расходящихся строк=%d, Σ|Δ|=%s — диагностика, "
            "прогон не остановлен",
            len(violations), total,
        )
    return violations
