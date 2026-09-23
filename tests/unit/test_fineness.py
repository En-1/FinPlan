"""Формула чистоты (`mass_fine_g`) — окно 110, Э1-Б. T008 (specs/006-operator-sheets/tasks.md).

Границы диапазона (research.md R1/R2): основная проба — строго `50 < Содержание <= 100`; вне —
fallback по металлу строки (не номенклатуры — `metal_from_group_name`, research.md R3).
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.transform.fineness import fine_fraction, metal_from_group_name


class TestMetalFromGroupName:
    def test_serebro_substring_gives_serebro(self) -> None:
        assert metal_from_group_name("Серебро Акция") == "Серебро"
        assert metal_from_group_name("Серебро цепи") == "Серебро"

    def test_no_substring_defaults_to_zoloto(self) -> None:
        assert metal_from_group_name("Цепи") == "Золото"
        assert metal_from_group_name("_Комплектующие") == "Золото"
        assert metal_from_group_name("Бриллианты") == "Золото"

    def test_case_sensitive(self) -> None:
        """Регистрозависимо буквально (`Text.Contains` без `OrdinalIgnoreCase` — уточнено на
        `/speckit-verify`, 2026-09-24; более ранняя формулировка ошибочно утверждала обратное)."""
        assert metal_from_group_name("серебро цепи") == "Золото"  # строчное "серебро" НЕ совпадает
        assert metal_from_group_name("СЕРЕБРО АКЦИЯ") == "Золото"  # заглавное тоже НЕ совпадает
        assert metal_from_group_name("Серебро Акция") == "Серебро"  # точный регистр источника

    def test_total_function_never_none(self) -> None:
        assert metal_from_group_name("") == "Золото"


class TestFineFraction:
    @pytest.mark.parametrize(
        ("soderzhanie", "expected_fraction"),
        [
            (Decimal("58.5"), Decimal("0.585")),   # проба 585 ‰
            (Decimal("92.5"), Decimal("0.925")),   # проба 925 ‰
            (Decimal("99.9"), Decimal("0.999")),   # проба 999 ‰
            (Decimal("50.01"), Decimal("0.5001")),  # чуть выше нижней границы — измерено
            (Decimal("100"), Decimal("1")),         # верхняя граница включительно — измерено
        ],
    )
    def test_measured_within_range(self, soderzhanie: Decimal, expected_fraction: Decimal) -> None:
        result = fine_fraction(soderzhanie, "Золото")
        assert result.fraction == expected_fraction
        assert result.is_fallback is False

    def test_lower_bound_exactly_50_is_fallback_not_measured(self) -> None:
        """Порог строго `>`, не `>=` — Содержание=50 обязан уйти в fallback."""
        result = fine_fraction(Decimal("50"), "Золото")
        assert result.is_fallback is True
        assert result.fraction == Decimal("0.585")

    def test_upper_bound_over_100_is_fallback(self) -> None:
        """Мусорные записи классификатора (Содержание > 100) — тот же fallback, research.md R2."""
        result = fine_fraction(Decimal("150"), "Серебро")
        assert result.is_fallback is True
        assert result.fraction == Decimal("0.925")

    def test_zero_is_fallback(self) -> None:
        result = fine_fraction(Decimal("0"), "Золото")
        assert result.is_fallback is True
        assert result.fraction == Decimal("0.585")

    def test_null_is_fallback(self) -> None:
        result = fine_fraction(None, "Серебро")
        assert result.is_fallback is True
        assert result.fraction == Decimal("0.925")

    def test_fallback_gold_percent(self) -> None:
        assert fine_fraction(None, "Золото").fraction == Decimal("0.585")

    def test_fallback_silver_percent(self) -> None:
        assert fine_fraction(None, "Серебро").fraction == Decimal("0.925")
