"""Гейт «вычитаемое не отсечено строже уменьшаемого» (FR-035, правило 13, REQ-A4).

## Что именно запрещено

Не «вычитаемое старше уменьшаемого» — так бывает всегда, пока источники грузятся разными батчами, и
лечится это раскрытием остаточного разрыва (FR-036), а не отсечкой. Запрещено **удалять отсечкой
строки вычитаемого, современные уменьшаемому**: тогда из большего вычитается меньшее, и ошибка не
случайная, а систематическая.

Так родился измеренный дефект: при `as_of = MIN` (08:09:43) база B6 — снимок `ОстаткиЗаявок.Итоги`
(08:16:52) — читалась целиком, потому что откатить снимок нельзя, а вычитаемые (`РазмещениеВПланы.
Обороты` 08:17:07 и движения резерва) урезались на 08:09:43. Из наблюдённого роста `ОстаткиНепр`
+1 370 шт ровно +1 371 давало само правило `MIN`, причём фильтр `Поле1 > 0` усиливал арифметический
сдвиг в изменение состава строк ×6,7.

## Критерий

Для каждой формулы с вычитанием:

```text
horizon(уменьшаемое) = min(as_of, watermark) если оно отсекается, иначе watermark
applied(вычитаемое)  = as_of если оно отсекается, иначе None
    applied is None                       → ok (фильтра нет — ничего не удалено)
    applied >= watermark(вычитаемое)       → ok (фильтр есть, но строк новее него в таблице нет)
    applied >= horizon(уменьшаемое)        → ok (удалено только то, что уменьшаемому не современно)
    иначе                                 → НАРУШЕНИЕ → падение прогона (код возврата 15)
```

Второе условие важно, чтобы гейт не «кричал волк»: у движений резерва отсечка формально стоит на
`as_of`, но их батч прошёл раньше — удалять нечего, и это остаточный разрыв (FR-036), а не дефект.

При `as_of >= MAX(watermark)` не-откатываемых (правило 12) условие выполняется автоматически — то есть
гейт не «ещё одна проверка», а исполняемая формулировка того, почему `as_of` считается по `MAX`.

Из нескольких таблиц уменьшаемого берётся **максимальный** горизонт: выбор консервативный (гейт
срабатывает раньше). Ложное срабатывание возможно только там, где уменьшаемое само собрано из снимка и
отсекаемой таблицы, — а это состояние и должно ронять прогон.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from src.config.source_registry import (
    TABLE_CORRECTION_ITEMS,
    TABLE_PLACEMENT_TURNOVERS,
    TABLE_PLAN_HEADER,
    TABLE_PLAN_ITEMS,
    TABLE_REQUEST_BALANCES_MOVES,
    TABLE_REQUEST_BALANCES_TOTALS,
    TABLE_REQUEST_ITEMS,
    TABLE_RESERVE_MOVES,
)
from src.db.cutoff import cutoff_as_of
from src.models.errors import CutoffOrderError
from src.models.freshness import humanize_lag

logger = logging.getLogger("finplan")


@dataclass(frozen=True)
class SubtractionFormula:
    """Формула отчёта с вычитанием: из чего вычитаем (`minuend`) и что (`subtrahend`)."""

    block: str
    description: str
    minuend: tuple[str, ...]
    subtrahend: tuple[str, ...]


#: Источник остатков заявок для блока B6 (`REQUEST_BALANCES_SOURCE`) → таблица-уменьшаемое.
#: Имена — константами реестра: строковый литерал с опечаткой вывел бы формулу из-под гейта молча.
_REQUEST_SOURCE_TABLES: dict[str, tuple[str, ...]] = {
    "itogi": (TABLE_REQUEST_BALANCES_TOTALS,),
    "moves": (TABLE_REQUEST_BALANCES_MOVES,),
    "itogi_plus_delta": (TABLE_REQUEST_BALANCES_TOTALS, TABLE_REQUEST_BALANCES_MOVES),
}

_RESERVE = TABLE_RESERVE_MOVES
_PLACEMENT = TABLE_PLACEMENT_TURNOVERS
_REQUEST_ITEMS = TABLE_REQUEST_ITEMS
_PLAN_ITEMS = TABLE_PLAN_ITEMS
_CORRECTION_ITEMS = TABLE_CORRECTION_ITEMS


def formulas_for(
    *, placement_from_docs: bool, request_source: str = "itogi"
) -> tuple[SubtractionFormula, ...]:
    """Формулы с вычитанием для фактически выбранных источников прогона.

    Объявление ведётся руками и намеренно: гейт обязан отражать то, что реально считает SQL, а вывести
    состав членов из текста запроса нельзя — `Поле1` собирается в CTE из нескольких таблиц.
    Соответствие «объявлено ↔ SQL» держит тест `tests/unit/test_cutoff_gate.py`.
    """
    ost = _REQUEST_SOURCE_TABLES[request_source]
    b6 = SubtractionFormula(
        block="B6",
        description=(
            "Поле1 = Заказ − Корр − Собрано − Отправлено − резерв − (размещение − собрано_разм)"
        ),
        minuend=ost,
        # `Заявка.Товары` остаётся частью вычитаемого и ПОСЛЕ удаления моста (фича 005): из него
        # считается CTE `zt` (средняя масса) и — в диагностическом режиме — воспроизведение моста.
        # Урезание этой таблицы уменьшает вычитаемое, то есть завышает результат ровно так же, как
        # урезание самого резерва. Прежнее обоснование ссылалось на `kamap`, который сопоставлял
        # ключи резерва; мост удалён, вывод остался прежним, но по другой причине.
        subtrahend=(
            (_RESERVE, _REQUEST_ITEMS, _PLAN_ITEMS, _PLACEMENT)
            if placement_from_docs
            else (_RESERVE, _REQUEST_ITEMS, _PLACEMENT)
        ),
    )
    b9a = (
        SubtractionFormula(
            block="B9a",
            description="ОстатокПланов = размещение(план-документы) − собрано(регистр)",
            minuend=(_PLAN_ITEMS, TABLE_PLAN_HEADER),
            subtrahend=(_PLACEMENT,),
        )
        if placement_from_docs
        else SubtractionFormula(
            block="B9a",
            description="ОстатокПланов = КоличествоШт − КоличествоШтСобрано (одна таблица регистра)",
            minuend=(_PLACEMENT,),
            subtrahend=(_PLACEMENT,),
        )
    )
    b5 = SubtractionFormula(
        block="B5",
        description="ЗаяФакт = Заявка.Товары − КорректировкаЗаявки.Товары",
        minuend=(_REQUEST_ITEMS,),
        subtrahend=(_CORRECTION_ITEMS,),
    )
    return (b6, b9a, b5)


@dataclass(frozen=True)
class CutoffOrderViolation:
    """Вычитаемое отсечено строже уменьшаемого — систематическая ошибка баланса."""

    block: str
    description: str
    minuend: str
    minuend_horizon: datetime
    subtrahend: str
    subtrahend_cutoff: datetime

    @property
    def loss_seconds(self) -> int:
        return int((self.minuend_horizon - self.subtrahend_cutoff).total_seconds())


def check_cutoff_order(
    formulas: tuple[SubtractionFormula, ...],
    as_of: datetime | None,
    watermarks: Mapping[str, datetime | None],
    applied: Mapping[str, datetime | None] | None = None,
) -> tuple[CutoffOrderViolation, ...]:
    """Найти нарушения правила 13. `as_of is None` (политика `latest`) — отсечки нет, нарушений нет.

    `applied` позволяет подать фактические отсечки по таблицам (для теста REQ-A4: искусственно
    урезанное вычитаемое обязано ронять гейт).
    """
    if as_of is None:
        return ()
    # Отсечка по каждой таблице берётся из ЕДИНОЙ точки правды (`cutoff_as_of` по реестру) — там же
    # таблица вне реестра роняет прогон, поэтому «неизвестное имя = отсечки нет» здесь невозможно.
    cutoffs = {
        t: (applied.get(t, cutoff_as_of(t, as_of)) if applied is not None else cutoff_as_of(t, as_of))
        for f in formulas
        for t in (*f.minuend, *f.subtrahend)
    }
    violations: list[CutoffOrderViolation] = []
    for f in formulas:
        horizons: list[tuple[str, datetime]] = []
        for table in f.minuend:
            mark = watermarks.get(table)
            if mark is None:
                # Без замера горизонт уменьшаемого неизвестен, и гейт оказался бы «есть, но не
                # работает» — тот же режим отказа, против которого он написан. Значит отказ, не тишина.
                raise CutoffOrderError(
                    f"{f.block}: нет замера свежести таблицы {table!r} — горизонт уменьшаемого "
                    "неизвестен, проверка правила 13 невыполнима. Пропустить формулу мимо гейта нельзя"
                )
            cut = cutoffs[table]
            horizons.append((table, min(cut, mark) if cut is not None else mark))
        minuend, horizon = max(horizons, key=lambda p: p[1])
        for table in f.subtrahend:
            cut = cutoffs[table]
            if cut is None or cut >= horizon:
                continue
            mark = watermarks.get(table)
            if mark is not None and cut >= mark:
                # Фильтр стоит, но строк новее него в таблице нет — удалять нечего. Это остаточный
                # разрыв источника (FR-036), он раскрывается в отчёте, а не роняет прогон.
                continue
            violations.append(
                CutoffOrderViolation(
                    block=f.block, description=f.description,
                    minuend=minuend, minuend_horizon=horizon,
                    subtrahend=table, subtrahend_cutoff=cut,
                )
            )
    return tuple(violations)


def assert_cutoff_order(
    formulas: tuple[SubtractionFormula, ...],
    as_of: datetime | None,
    watermarks: Mapping[str, datetime | None],
    applied: Mapping[str, datetime | None] | None = None,
) -> None:
    """Блокирующая проверка правила 13: нарушение роняет прогон, а не выдаёт предупреждение (FR-035)."""
    violations = check_cutoff_order(formulas, as_of, watermarks, applied)
    if not violations:
        logger.info(
            "Гейт отсечки: вычитаемое не строже уменьшаемого во всех формулах (%d)", len(formulas)
        )
        return
    details = "; ".join(
        f"{v.block}: уменьшаемое {v.minuend} читается до "
        f"{v.minuend_horizon:%Y-%m-%d %H:%M:%S}, а вычитаемое {v.subtrahend} отсечено на "
        f"{v.subtrahend_cutoff:%Y-%m-%d %H:%M:%S} (строже на {humanize_lag(v.loss_seconds)})"
        for v in violations
    )
    raise CutoffOrderError(
        "Отсечка режет вычитаемое строже уменьшаемого — результат содержал бы систематическое "
        "завышение, поэтому прогон остановлен (правило 13 docs/data-freshness.md; так возникал рост "
        "B6 на +1 371 шт при as_of = MIN). " + details
    )
