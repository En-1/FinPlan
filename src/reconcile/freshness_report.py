"""Разделы отчёта о сверке: момент данных, свежесть источников, доезд, диагностика инвариантов.

Контракт формата — specs/003-edinyj-moment-as-of/contracts/freshness-report.md (порядок разделов
фиксирован, на него опираются contract-тесты). Назначение — принцип V конституции: неполноту и
остаточную несогласованность не скрывать, а печатать.
"""

from __future__ import annotations

from src.models.freshness import (
    AsOfDecision,
    InvariantViolation,
    PropagationResult,
    SourceFreshness,
    humanize_lag,
)

_DT = "%Y-%m-%d %H:%M:%S"


__all__ = [
    "humanize_lag",
    "render_all",
    "render_as_of_header",
    "render_freshness_table",
    "render_invariant_diagnostics",
    "render_propagation",
]

def render_as_of_header(
    decision: AsOfDecision, *, error_hours: float, warn_hours: float, result_valid: bool
) -> str:
    """Шапка «Момент данных (as_of)» — первый раздел отчёта о сверке (FR-016)."""
    as_of = decision.as_of.strftime(_DT) if decision.as_of else "не применён (политика latest)"
    lines = [
        "=== Момент данных (as_of) ===",
        f"as_of                : {as_of}"
        + (" (серверное время BI)" if decision.as_of else ""),
        f"политика             : {decision.policy}"
        + (" (as_of = MIN по фактовым таблицам)" if decision.policy == "strict" else ""),
        f"источник as_of       : {decision.source}",
        f"замер выполнен       : {decision.measured_at.strftime(_DT)}",
        f"отставание as_of     : {humanize_lag(decision.lag_seconds)}"
        f"  (порог warn {warn_hours:g} ч / отказ {error_hours:g} ч)",
        f"as_of опустили       : {', '.join(decision.limiting_tables) or '—'}",
        f"результат валиден    : {'да' if result_valid else 'НЕТ — свежесть изменилась к финалу'}",
    ]
    for w in decision.warnings:
        lines += ["", f"ПРЕДУПРЕЖДЕНИЕ: {w}"]
    return "\n".join(lines)


def render_freshness_table(freshness: tuple[SourceFreshness, ...]) -> str:
    """Раздел «Свежесть источников»: сначала fact, затем dimension; отставшие сверху (FR-015)."""
    def sort_key(f: SourceFreshness) -> tuple[int, float]:
        # None-свежесть — в самое начало своей группы: это причина отказа, а не «свежая таблица».
        return (0 if f.in_as_of else 1, -1.0 if f.vintage is None else f.vintage.timestamp())

    rows = ["=== Свежесть источников ===", f"{'класс':<10} {'режим':<12} {'таблица':<62} {'свежесть':<20} {'отставание':<18} блоки"]
    for f in sorted(freshness, key=sort_key):
        vintage = f.vintage.strftime(_DT) if f.vintage else "нет данных"
        suffix = "" if f.in_as_of else "  (в as_of не входит)"
        rows.append(
            f"{f.kind:<10} {f.load_mode:<12} {f.table:<62} {vintage:<20} "
            f"{humanize_lag(f.lag_seconds):<18} {','.join(f.blocks)}{suffix}"
        )
    return "\n".join(rows)


def render_propagation(results: tuple[PropagationResult, ...]) -> str:
    """Раздел «Доезд движений» (FR-022). `no_data` печатается явно и не считается `ok`."""
    rows = [
        "=== Доезд движений (propagation-check) ===",
        f"{'документ':<48} {'регистр':<56} {'проверено':>9} {'доехали':>8}  статус",
    ]
    for r in results:
        extra = (
            f" (старейший не доехавший: {r.oldest_missing.strftime(_DT)})"
            if r.oldest_missing
            else (" — свежих проведённых документов нет, проверка неинформативна"
                  if r.status == "no_data" else "")
        )
        rows.append(
            f"{r.document:<48} {r.register:<56} {r.documents_checked:>9} "
            f"{r.documents_with_movements:>8}  {r.status}{extra}"
        )
    return "\n".join(rows)


def render_invariant_diagnostics(
    violations: tuple[InvariantViolation, ...] | None,
) -> str:
    """Раздел построчной диагностики тождества — не блокирует прогон (FR-024a).

    `None` означает «проверка не выполнялась» и печатается именно так. Печатать «расхождений нет» для
    невыполненной проверки нельзя: это утверждение о проверке, которой не было (принцип V).
    """
    header = "=== Диагностика тождества баланса (построчно, не блокирует) ==="
    if violations is None:
        return f"{header}\nне выполнялась (построчные члены тождества не снимались)"
    if not violations:
        return f"{header}\nрасхождений нет"
    total = sum(abs(v.delta) for v in violations)
    top = sorted(violations, key=lambda v: abs(v.delta), reverse=True)[:5]
    detail = "; ".join(f"{v.key or v.block}: {v.delta:+}" for v in top)
    return (
        f"{header}\n"
        f"блок  расходящихся строк  Σ|Δ|, шт  топ-5 ключей по |Δ|\n"
        f"{violations[0].block:<5} {len(violations):>18} {total:>9}  {detail}"
    )


def render_all(
    decision: AsOfDecision,
    propagation: tuple[PropagationResult, ...],
    row_violations: tuple[InvariantViolation, ...] | None,
    *,
    error_hours: float,
    warn_hours: float,
    result_valid: bool,
) -> str:
    """Все разделы фичи 003 в фиксированном порядке (contracts/freshness-report.md)."""
    return "\n\n".join(
        [
            render_as_of_header(
                decision, error_hours=error_hours, warn_hours=warn_hours, result_valid=result_valid
            ),
            render_freshness_table(decision.freshness),
            render_propagation(propagation),
            render_invariant_diagnostics(row_violations),
        ]
    )
