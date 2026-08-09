"""Инварианты баланса — блокирующие проверки + построчная диагностика (FR-023, FR-024a, FR-037).

Цель — превратить класс дефектов «правдоподобно, но неверно» в громкий отказ. Тождество остатков
заявок по четырём ресурсам регистра:

    Заказ − Корректировка − Собрано − Отправлено  ==  нетто + резерв + (размещение − собрано_разм)

## Почему прежняя редакция ничего не ловила (и как это исправлено)

В редакции 2026-08-04 все члены считались «независимыми» запросами — но `netto` при этом выводился из
**того же выражения**, что и остальные члены. Такое тождество выполняется алгебраически при любой
ошибке, внесённой в формулу одинаково в обе части: проверка подстановкой ошибок показала Δ = 0 при
перевёрнутом знаке `ВидДвижения` и при размещении без вычета «собрано».

Поправка 2026-08-06 (FR-037) меняет конструкцию:

1. **`netto` берётся из продуктивного пути** расчёта блока (`balances_src.build_balances_netto_sql`) —
   того же SQL, который публикует числа. Левая часть, резерв и размещение считаются независимыми
   запросами (`reconcile/balance_terms.py`). Мутация в продуктивных CTE меняет `netto` и не меняет
   независимые члены → тождество расходится.
2. **Публикуемое население** (`assert_published_identity`): суммы фактически опубликованных строк
   `#таб` по видам (`Остатки` / `ОстаткиНепр`) сверяются с независимым пересчётом того же населения.
   Тождество на базе блока НЕ валидирует опубликованные числа: население базы шире, а фильтр
   `Поле1 > 0` меняет состав строк (замер 2026-08-06: база 179 073 шт против публикуемых 83 094 / 2 774;
   актуальные числа — `docs/data-freshness.md`, раздел «Замеры перехода на `as_of = MAX`»).
3. **Мутационные тесты обязательны** (`tests/integration/test_invariant_mutations.py`): перевёрнутый
   знак `ВидДвижения`, выброшенный вычет «собрано», сдвинутый `as_of` одного члена. Тест, который не
   падает на мутации, считается несуществующим — именно поэтому мутации гоняются, а не «проверены
   глазами».

Уровень блокирующей проверки на базе блока — **агрегат блока × периода** (решение владельца,
/speckit-clarify). Построчные расхождения выводятся в отчёт о сверке как диагностика (FR-024a): на
агрегате взаимно компенсирующиеся ошибки по строкам не видны, и молча терять эту информацию нельзя
(принцип V).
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
class PublishedTerms:
    """Сумма штук по виду публикуемых строк блока (`Остатки` / `ОстаткиНепр`) — FR-037.2."""

    source: str
    qty_pcs: Decimal
    rows: int = 0


@dataclass(frozen=True)
class BalanceTerms:
    """Члены тождества баланса на ОДНОМ `as_of`.

    Левая часть, `reserve` и `placement` — независимые запросы; `netto` — из продуктивного пути
    расчёта блока (FR-037.1). Их равенство и есть проверка: независимые члены не «знают» об ошибках,
    внесённых в продуктивную формулу.
    """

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
        "Возможные причины: ошибка в формуле блока (нетто взят из продуктивного пути, поэтому "
        "расхождение указывает на неё) либо члены посчитаны на разных as_of. " + details
    )


def assert_published_identity(
    produced: dict[str, PublishedTerms],
    independent: tuple[PublishedTerms, ...],
    *,
    block: str = "B6",
) -> None:
    """Сверить ОПУБЛИКОВАННЫЕ блока с независимым пересчётом: и суммы, и **число строк** (FR-037.2).

    `produced` — то, что фактически ушло в `#таб` (то, что увидит пользователь).
    `independent` — тот же расчёт, выполненный отдельной реализацией на том же `as_of`.

    Расхождение блокирует прогон: тождество на базе блока проверяет формулу, но не проверяет
    публикацию — фильтр `Поле1 > 0` превращает арифметический сдвиг в изменение состава строк
    (замерено усиление ×6,7), и именно опубликованные числа читает ответственный за планирование.

    **Почему сверяется и число строк.** Найдено гейтом `formula-verifier`: мутация фильтра публикации
    `Поле1 > 0` → `>= 0` даёт 47 569 строк вместо 15 634 (×3,04) при **тех же суммах штук** — нулевые
    строки сумму не меняют. Проверка только по суммам такую ошибку пропускала: на экран уходили
    31 935 лишних строк, и ни один гейт не падал.
    """
    expected = {p.source: p for p in independent}
    violations: list[InvariantViolation] = []
    for src in sorted(set(produced) | set(expected)):
        got = produced.get(src, PublishedTerms(src, Decimal(0)))
        exp = expected.get(src, PublishedTerms(src, Decimal(0)))
        if abs(got.qty_pcs - exp.qty_pcs) > PCS_TOLERANCE:
            violations.append(
                InvariantViolation(
                    scope="published", block=block, left=got.qty_pcs, right=exp.qty_pcs, key=src,
                )
            )
        if got.rows != exp.rows:
            violations.append(
                InvariantViolation(
                    scope="published", block=block,
                    left=Decimal(got.rows), right=Decimal(exp.rows), key=f"{src} (строк)",
                )
            )
    if not violations:
        logger.info(
            "Инвариант публикуемого населения: опубликованное == независимый пересчёт (%s)",
            ", ".join(f"{p.source}={p.qty_pcs} шт / {p.rows} строк" for p in independent) or "пусто",
        )
        return
    details = "; ".join(
        f"{v.key}: опубликовано {v.left}, независимый пересчёт {v.right}, Δ={v.delta}"
        for v in violations
    )
    raise InvariantError(
        "Опубликованные числа блока не воспроизводятся независимым пересчётом на том же as_of — "
        "результат недостоверен и не публикуется (FR-037.2). " + details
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
