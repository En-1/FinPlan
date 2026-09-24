"""Мутационное зондирование формулы чистоты — окно 110, Э1-Б. T009 (tasks.md), принцип X конституции.

Копия формулы — ОДНА (`tests/support/mutations.py::LOGIC_COPIES["fineness-percent-divisor"]`,
докстринг там же); эталона для независимого пересчёта нет (предусловие Э1-П2, FR-018 spec.md).
Симметрия неприменима — прецедент `zaya-reserve-match` (тот же файл). Каждая мутация здесь обязана
дать `FAIL` (несовпадение с корректным ожиданием), немутированный код — `PASS`; для констант
(`_ONE_HUNDRED`, `FALLBACK_*_FRACTION`) применение мутации подтверждается сверкой значения ДО/ПОСЛЕ
(FR-017) — иначе прогон ложно-зелёный.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.transform import fineness
from tests.support.mutations import apply_symmetric


def test_baseline_is_correct() -> None:
    """Немутированный код — PASS: контроль, что мутации ниже действительно меняют поведение."""
    assert fineness.fine_fraction(Decimal("58.5"), "Золото").fraction == Decimal("0.585")
    assert fineness.fine_fraction(Decimal("0"), "Золото").is_fallback is True
    # Окно 113 (research.md R11): проба 37.5 % (375 ‰) — легитимная, НЕ fallback с новой границей.
    assert fineness.fine_fraction(Decimal("37.5"), "Золото").is_fallback is False
    assert fineness.fine_fraction(Decimal("37.5"), "Золото").fraction == Decimal("0.375")
    assert fineness.fine_fraction(None, "Золото").is_fallback is True
    assert fineness.fine_fraction(None, "Золото").fraction == Decimal("0.585")
    assert fineness.fine_fraction(None, "Серебро").fraction == Decimal("0.925")


def test_class1_divisor_not_100_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """Класс 1: коэффициент `/ 100` заменён на `/ 1000` — измеренная доля обязана стать неверной."""
    before = fineness._ONE_HUNDRED
    apply_symmetric(monkeypatch, "fineness-percent-divisor", old=before, new=Decimal("1000"))
    assert fineness._ONE_HUNDRED == Decimal("1000"), "мутация не применилась (FR-017)"

    mutated = fineness.fine_fraction(Decimal("58.5"), "Золото")
    assert mutated.fraction != Decimal("0.585"), (
        "FAIL ожидался: при делителе 1000 доля обязана разойтись с корректным 0,585"
    )
    assert mutated.fraction == Decimal("0.0585")


def test_class2_lower_bound_off_by_one_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """Класс 2: нижняя граница `> 0` заменена на `>= 0` — Содержание=0 обязан стать «измерено».

    Граница обновлена окном 113 (research.md R11): нижний порог теперь `0`, не `50` — тест по-прежнему
    проверяет строгость оператора на границе, но граница другая.
    """

    def mutated_fine_fraction(soderzhanie: Decimal | None, metal: fineness.Metal) -> fineness.FineResult:
        if soderzhanie is not None and fineness.FINENESS_LOWER_BOUND <= soderzhanie <= fineness.FINENESS_UPPER_BOUND:
            return fineness.FineResult(fraction=soderzhanie / fineness._ONE_HUNDRED, is_fallback=False)
        fallback = fineness.FALLBACK_GOLD_FRACTION if metal == "Золото" else fineness.FALLBACK_SILVER_FRACTION
        return fineness.FineResult(fraction=fallback, is_fallback=True)

    original = fineness.fine_fraction
    monkeypatch.setattr(fineness, "fine_fraction", mutated_fine_fraction)
    assert fineness.fine_fraction is not original, "мутация не применилась (FR-017)"

    mutated_result = fineness.fine_fraction(Decimal("0"), "Золото")
    assert mutated_result.is_fallback is False, (
        "FAIL ожидался: мутант с `>=` обязан трактовать Содержание=0 как измеренное"
    )
    # Корректное поведение (немутированный код, для контраста в этом же прогоне) — через reference:
    monkeypatch.setattr(fineness, "fine_fraction", original)
    assert fineness.fine_fraction(Decimal("0"), "Золото").is_fallback is True


def test_class7_old_lower_bound_50_reddens_on_low_but_legitimate_proba(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Класс 7 (окно 113, research.md R11): старая граница `FINENESS_LOWER_BOUND=50` возвращена —

    легитимная проба 375 ‰ (`Содержание=37.5`, реальная действующая запись классификатора, не мусор —
    замер BI 2026-09-24, группа «Массовка») обязана НЕПРАВИЛЬНО уйти в fallback золота. Это и есть
    старое (дефектное) поведение, которое эталон `operator-sheets-fineness-reference-2026-09-24.xlsx`
    поймал: наша чистота была ровно на уровне fallback на всех 4 строках эталона, хотя реальная проба
    ниже. Мутация возвращает именно эту старую границу, показывает падение (`FAIL` ожидался — проба
    375 ‰ неверно трактуется как fallback), затем восстанавливает исправленную границу.
    """
    before = fineness.FINENESS_LOWER_BOUND
    monkeypatch.setattr(fineness, "FINENESS_LOWER_BOUND", Decimal("50"))
    assert fineness.FINENESS_LOWER_BOUND == Decimal("50"), "мутация не применилась (FR-017)"

    reverted = fineness.fine_fraction(Decimal("37.5"), "Золото")
    assert reverted.is_fallback is True, (
        "FAIL ожидался: со старой границей `> 50` легитимная проба 375 ‰ обязана уйти в fallback"
    )
    assert reverted.fraction == Decimal("0.585"), "старая граница подставляет fallback золота, не 0.375"

    monkeypatch.setattr(fineness, "FINENESS_LOWER_BOUND", before)
    fixed = fineness.fine_fraction(Decimal("37.5"), "Золото")
    assert fixed.is_fallback is False, "исправленная граница обязана использовать измеренную пробу"
    assert fixed.fraction == Decimal("0.375")


def test_class3_fallback_disabled_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """Класс 3: fallback выключен (ветка `else` отдаёт `fraction=0`, а не константу по металлу)."""

    def mutated_fine_fraction(soderzhanie: Decimal | None, metal: fineness.Metal) -> fineness.FineResult:
        if soderzhanie is not None and fineness.FINENESS_LOWER_BOUND < soderzhanie <= fineness.FINENESS_UPPER_BOUND:
            return fineness.FineResult(fraction=soderzhanie / fineness._ONE_HUNDRED, is_fallback=False)
        return fineness.FineResult(fraction=Decimal("0"), is_fallback=True)

    original = fineness.fine_fraction
    monkeypatch.setattr(fineness, "fine_fraction", mutated_fine_fraction)
    assert fineness.fine_fraction is not original, "мутация не применилась (FR-017)"

    mutated_result = fineness.fine_fraction(None, "Золото")
    assert mutated_result.fraction == Decimal("0"), "мутация обязана дать 0 (симуляция выключенного fallback)"
    assert mutated_result.fraction != Decimal("0.585"), (
        "FAIL ожидался: выключенный fallback обязан разойтись с корректным 0,585 — молча теряет массу"
    )


def test_class5_upper_bound_removed_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-016: верхняя граница `<= 100` снята — мусорная проба (>100) обязана перестать давать fallback.

    Найдено на `/speckit-verify` (2026-09-24): этот класс уже краснел на обычных юнит-тестах
    (`test_fineness.py::test_upper_bound_over_100_is_fallback`), но не имел ВЫДЕЛЕННОГО мутационного
    теста, хотя FR-016 называет его отдельным пунктом.
    """

    def mutated_fine_fraction(soderzhanie: Decimal | None, metal: fineness.Metal) -> fineness.FineResult:
        if soderzhanie is not None and soderzhanie > fineness.FINENESS_LOWER_BOUND:  # верхняя граница СНЯТА
            return fineness.FineResult(fraction=soderzhanie / fineness._ONE_HUNDRED, is_fallback=False)
        fallback = fineness.FALLBACK_GOLD_FRACTION if metal == "Золото" else fineness.FALLBACK_SILVER_FRACTION
        return fineness.FineResult(fraction=fallback, is_fallback=True)

    original = fineness.fine_fraction
    monkeypatch.setattr(fineness, "fine_fraction", mutated_fine_fraction)
    assert fineness.fine_fraction is not original, "мутация не применилась (FR-017)"

    mutated_result = fineness.fine_fraction(Decimal("150"), "Золото")
    assert mutated_result.is_fallback is False, (
        "FAIL ожидался: без верхней границы мусорная проба (150) обязана трактоваться как измеренная"
    )
    assert mutated_result.fraction == Decimal("1.5"), "доля > 1 — физически невозможное значение"


def test_class6_metal_substring_case_insensitive_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-016/FR-006.1: проверка подстроки «Серебро» ослаблена до регистронезависимой.

    Корректное поведение — регистрозависимое (research.md, уточнено на `/speckit-verify`, 2026-09-24:
    Power Query `Text.Contains` без `Comparer.OrdinalIgnoreCase` — ordinal, регистрозависимое сравнение
    по умолчанию). Мутация воспроизводит более раннюю (ошибочную) версию этого же кода.
    """
    from src.transform import fineness as fineness_module

    def mutated_metal_from_group_name(group_name: str) -> fineness.Metal:
        return "Серебро" if "серебро" in group_name.lower() else "Золото"

    original = fineness_module.metal_from_group_name
    monkeypatch.setattr(fineness_module, "metal_from_group_name", mutated_metal_from_group_name)
    assert fineness_module.metal_from_group_name is not original, "мутация не применилась (FR-017)"

    mutated_result = fineness_module.metal_from_group_name("серебро цепи")
    assert mutated_result == "Серебро", (
        "FAIL ожидался: ослабленная проверка обязана совпасть на строчном «серебро», "
        "тогда как корректное поведение (регистрозависимое) даёт «Золото»"
    )


def test_class4_fallback_metals_swapped_reddens(monkeypatch: pytest.MonkeyPatch) -> None:
    """Класс 4: `FALLBACK_GOLD_FRACTION`/`FALLBACK_SILVER_FRACTION` переставлены местами."""
    gold_before = fineness.FALLBACK_GOLD_FRACTION
    silver_before = fineness.FALLBACK_SILVER_FRACTION
    monkeypatch.setattr(fineness, "FALLBACK_GOLD_FRACTION", silver_before)
    monkeypatch.setattr(fineness, "FALLBACK_SILVER_FRACTION", gold_before)
    assert fineness.FALLBACK_GOLD_FRACTION == silver_before, "мутация не применилась (FR-017)"
    assert fineness.FALLBACK_SILVER_FRACTION == gold_before, "мутация не применилась (FR-017)"

    mutated_gold = fineness.fine_fraction(None, "Золото")
    assert mutated_gold.fraction != gold_before, (
        "FAIL ожидался: золото с переставленными константами обязано получить долю серебра"
    )
    assert mutated_gold.fraction == silver_before
