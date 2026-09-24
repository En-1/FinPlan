"""Масса в чистоте (`mass_fine_g`) — окно 110, Э1-Б.

Чистые функции, без обращения к BI: металл строки листа-источника и доля чистоты по пробе. Формула и
источники решений — specs/006-operator-sheets/research.md (R1–R3), data-model.md §3–§4.

Металл выводится из ИМЕНИ ГРУППЫ (не из `Справочники.Номенклатура.ОсновнойМеталл`) — подтверждено
PowerQuery-запросом, которым рабочий файл оператора сегодня собирается (владелец, 2026-09-23,
docs/contracts/operator-sheets-sample-powerquery-2026-09-23.txt). Более ранний вывод этого окна
(металл из `ОсновнойМеталл`) отменён — см. spec.md, «Clarifications».
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Literal

from src.config.resolved_params import (
    FALLBACK_GOLD_FRACTION,
    FALLBACK_SILVER_FRACTION,
    FINENESS_LOWER_BOUND,
    FINENESS_UPPER_BOUND,
)

if TYPE_CHECKING:
    from src.models.tab_row import TabRow
    from src.transform.context import TransformContext

Metal = Literal["Золото", "Серебро"]

_ONE_HUNDRED = Decimal("100")
#: Точность хранения меры — `numeric(18,3)`, как у `mass_g` (contract §4.1, `fingerprint.normalize`).
_MASS_SCALE = Decimal("0.001")


def metal_from_group_name(group_name: str) -> Metal:
    """Металл по имени аналитической группы — тотальная функция, третьего значения не бывает.

    `"Серебро"`, если имя группы содержит подстроку «Серебро» **с учётом регистра**, иначе `"Золото"`.

    Регистрозависимо буквально — `Text.Contains([Группа], "Серебро")` в PowerQuery оператора вызван
    БЕЗ явного `Comparer.OrdinalIgnoreCase`, а по умолчанию `Text.Contains` в Power Query M —
    ordinal-сравнение, регистрозависимое (уточнено на `/speckit-verify`, 2026-09-24: более ранний
    докстринг здесь утверждал обратное — это была фактическая ошибка, не решение). Перенос буквальный:
    поведение не «безопаснее», просто соответствует источнику, а не предположению о нём.
    """
    return "Серебро" if "Серебро" in group_name else "Золото"


@dataclass(frozen=True)
class FineResult:
    """Результат расчёта доли чистоты для одной номенклатуры."""

    fraction: Decimal   # доля [0, 1] — множитель для лигатурной массы
    is_fallback: bool    # True: подстановка по металлу, не измеренная проба (FR-010 — наблюдаемость)


def fine_fraction(soderzhanie: Decimal | None, metal: Metal) -> FineResult:
    """Доля чистоты по `Содержание` (процент, `Справочники.КлассификаторПроб.Содержание`).

    `Содержание` уже хранит процент напрямую (замер BI 2026-09-23, research.md R1) — доля = `/100`,
    без дополнительного перевода в промилле. Основная проба — строго `FINENESS_LOWER_BOUND <
    Содержание <= FINENESS_UPPER_BOUND`; вне диапазона (`0`, `NULL`, `> 100`) — fallback по металлу
    СТРОКИ (не номенклатуры, см. `metal_from_group_name`).

    Нижняя граница (`FINENESS_LOWER_BOUND`) с окна 113 — `0`, не `50`: любая измеренная ПОЛОЖИТЕЛЬНАЯ
    проба (375, 417, 585, 925 ‰ — что угодно из живого классификатора) считается основной, а не только
    проба `> 500 ‰`. Прежний порог `> 50` (research.md R1/R2) отправлял ЛЕГИТИМНЫЕ низкие пробы
    (375 ‰ и ниже — реальная, не мусорная, запись классификатора) в fallback золота (58,5 %), завышая
    их чистоту вместо использования настоящей более низкой измеренной пробы — подтверждено первым
    внешним эталоном чистоты (research.md R11, docs/contracts/operator-sheets-fineness-reference-2026-09-24.xlsx).
    """
    if soderzhanie is not None and FINENESS_LOWER_BOUND < soderzhanie <= FINENESS_UPPER_BOUND:
        return FineResult(fraction=soderzhanie / _ONE_HUNDRED, is_fallback=False)

    fallback = FALLBACK_GOLD_FRACTION if metal == "Золото" else FALLBACK_SILVER_FRACTION
    return FineResult(fraction=fallback, is_fallback=True)


def fine_mass(qty: Decimal, fraction: Decimal) -> Decimal:
    """`qty × fraction`, округлённое до `numeric(18,3)` (найдено на живом прогоне, T014, 2026-09-23).

    `fraction` — `Содержание / 100`, `Содержание` — `numeric(6,2)`, поэтому доля несёт до 4 знаков
    после запятой; произведение с `qty` (до 3 знаков) даёт больше 3 знаков почти всегда —
    `fingerprint.normalize()` отклоняет такое значение как несовместимое с колонкой БД. Единственная
    точка умножения+округления — чтобы `aggregate()` и `grains.py` (два места суммирования одной
    формулы, research.md R8/R9) не расходились в способе округления.
    """
    return (qty * fraction).quantize(_MASS_SCALE, rounding=ROUND_HALF_UP)


def group_name_of(analytic_group_ref: bytes | None, ctx: "TransformContext") -> str:
    """Резолв имени аналитической группы по ссылке — общая точка для `fineness.py`/`operator_sheets.py`

    (найдено на `/speckit-review`: тот же паттерн `ref → имя` был продублирован в
    `operator_sheets.py::_group_name` буквально — вынесено сюда, откуда оба места и так импортируют).
    Нерезолвленная/отсутствующая ссылка — пустая строка (`metal_from_group_name("")` тотально даёт
    `"Золото"`, не исключение).
    """
    ref = bytes(analytic_group_ref) if analytic_group_ref else None
    return ctx.analytic_group_names.get(ref, "") if ref else ""


def resolve_row_fine_result(r: "TabRow", ctx: "TransformContext") -> FineResult:
    """Доля чистоты одной строки `#таб` — единственное место, где металл/проба строки резолвятся.

    `aggregate()` (сумма `qty_fine` на `AggRow`) и `compute_fineness_observability()` (наблюдаемость
    fallback, FR-010) вызывают ЭТУ функцию, а не переизобретают резолв — одна копия логики, не две
    (принцип X: копия — одна, симметрия неприменима без независимого пересчёта, но и дублирования тоже
    нет).
    """
    metal = metal_from_group_name(group_name_of(r.analytic_group_ref, ctx))

    nom_ref = bytes(r.nomenclature_ref) if r.nomenclature_ref else None
    fineness = ctx.nom_fineness.get(nom_ref) if nom_ref else None
    soderzhanie = fineness.soderzhanie if fineness is not None else None

    return fine_fraction(soderzhanie, metal)


@dataclass(frozen=True)
class FinenessObservability:
    """Наблюдаемость fallback (FR-010) — счётчики строк/массы по подстановке и по измерению."""

    fallback_rows: int = 0
    fallback_mass_g: Decimal = Decimal(0)
    measured_rows: int = 0
    measured_mass_g: Decimal = Decimal(0)


def compute_fineness_observability(rows: list["TabRow"], ctx: "TransformContext") -> FinenessObservability:
    """Наблюдаемость fallback по всему населению `#таб` (та же выборка, что видит `aggregate()`).

    Строки с `qty_pcs <= 0`/`None` исключены тем же правилом, что и в `aggregate()` (`.sel`:
    `таб2.КоличествоШт > 0`) — иначе счётчик считал бы строки, которых нет в итоговом `AggRow`.
    """
    fallback_rows = 0
    measured_rows = 0
    fallback_mass_g = Decimal(0)
    measured_mass_g = Decimal(0)
    for r in rows:
        if r.qty_pcs is None or r.qty_pcs <= 0:
            continue
        result = resolve_row_fine_result(r, ctx)
        if result.is_fallback:
            fallback_rows += 1
            fallback_mass_g += r.qty
        else:
            measured_rows += 1
            measured_mass_g += r.qty
    return FinenessObservability(
        fallback_rows=fallback_rows, fallback_mass_g=fallback_mass_g,
        measured_rows=measured_rows, measured_mass_g=measured_mass_g,
    )
