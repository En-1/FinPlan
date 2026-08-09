"""Гейт «вычитаемое не отсечено строже уменьшаемого» — FR-035, SC-013, REQ-A4.

Ключевой тест — `test_gate_fails_on_artificially_truncated_subtrahend`: гейт, который не падает на
искусственно урезанном вычитаемом, не является страховочной сетью. Второй по важности —
`test_gate_reproduces_the_measured_defect_of_the_min_rule`: он воспроизводит именно тот дефект, из-за
которого правило `as_of = MIN` было отменено (рост B6 на +1 371 шт).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from src.models.errors import CutoffOrderError
from src.reconcile.cutoff_gate import (
    assert_cutoff_order,
    check_cutoff_order,
    formulas_for,
)

SNAPSHOT = "РегистрыНакопления.ОстаткиЗаявок.Итоги"
PLACEMENT = "РегистрыНакопления.РазмещениеВПланы.Обороты"
RESERVE = "РегистрыНакопления.РезервированиеТоваровСоСклада"
REQUEST_ITEMS = "Документы.Заявка.Товары"
CORRECTION_ITEMS = "Документы.КорректировкаЗаявки.Товары"
PLAN_ITEMS = "Документы.План.Товары"

# Реальная картина батча 2026-08-06: снимок 08:04:53, upsert-агрегат 08:05:19, движения резерва 07:58.
SNAPSHOT_AT = datetime(2026, 8, 6, 8, 4, 53)
PLACEMENT_AT = datetime(2026, 8, 6, 8, 5, 19)
RESERVE_AT = datetime(2026, 8, 6, 7, 58, 10)
DOCS_AT = datetime(2026, 8, 6, 11, 37, 10)

WATERMARKS = {
    SNAPSHOT: SNAPSHOT_AT,
    PLACEMENT: PLACEMENT_AT,
    RESERVE: RESERVE_AT,
    REQUEST_ITEMS: DOCS_AT,
    CORRECTION_ITEMS: DOCS_AT,
    PLAN_ITEMS: DOCS_AT,
    "Документы.План": DOCS_AT,
    "РегистрыНакопления.ОстаткиЗаявок": DOCS_AT,
}

FORMULAS = formulas_for(placement_from_docs=False, request_source="itogi")

AS_OF_MAX = PLACEMENT_AT                      # действующее правило: MAX не-откатываемых
AS_OF_MIN = RESERVE_AT                        # отменённое правило: MIN фактовых


def test_gate_passes_under_the_max_rule() -> None:
    """При `as_of = MAX(watermark)` не-откатываемых правило 13 выполняется автоматически."""
    assert check_cutoff_order(FORMULAS, AS_OF_MAX, WATERMARKS) == ()
    assert_cutoff_order(FORMULAS, AS_OF_MAX, WATERMARKS)  # не поднимает


def test_gate_reproduces_the_measured_defect_of_the_min_rule() -> None:
    """`as_of = MIN` режет вычитаемое строже базы-снимка — измеренный дефект (+1 371 шт по B6)."""
    violations = check_cutoff_order(FORMULAS, AS_OF_MIN, WATERMARKS)
    assert violations, "гейт обязан ловить именно эту конфигурацию — иначе он бесполезен"
    b6 = [v for v in violations if v.block == "B6"]
    assert b6 and b6[0].minuend == SNAPSHOT
    assert {v.subtrahend for v in b6} == {REQUEST_ITEMS}, (
        "движения резерва на этом as_of строк не теряют (их батч прошёл раньше), а .Обороты в "
        "действующем реестре не отсекается вовсе — остаётся отсечка kamap, и она реальна: "
        "сопоставление ключей резерва теряло бы строки заявок, загруженные после as_of"
    )


def test_no_violation_when_the_filter_removes_nothing() -> None:
    """Гейт не «кричит волк»: у движений резерва отсечка есть, но строк новее неё в таблице нет."""
    violations = check_cutoff_order(
        (formulas_for(placement_from_docs=False, request_source="itogi")[0],),
        AS_OF_MIN,
        {**WATERMARKS, REQUEST_ITEMS: AS_OF_MIN},
    )
    assert violations == (), "остаточный разрыв источника — не дефект отсечки (FR-036)"


def test_cutoff_as_of_rejects_a_table_outside_the_registry() -> None:
    """Единая точка правды об отсечке: неизвестная таблица роняет прогон, а не «читается целиком»."""
    from src.db.cutoff import cutoff_as_of
    from src.models.errors import FreshnessError

    assert cutoff_as_of(RESERVE, AS_OF_MAX) == AS_OF_MAX
    assert cutoff_as_of(PLACEMENT, AS_OF_MAX) is None, "upsert-агрегат не отсекается"
    with pytest.raises(FreshnessError, match="отсутствует в реестре"):
        cutoff_as_of("РегистрыНакопления.РазмещениеВПлаы.Обороты", AS_OF_MAX)
    with pytest.raises(CutoffOrderError, match="строже уменьшаемого"):
        assert_cutoff_order(FORMULAS, AS_OF_MIN, WATERMARKS)


def test_gate_fails_on_artificially_truncated_subtrahend() -> None:
    """SC-013: искусственно урезанное вычитаемое ОБЯЗАНО ронять прогон (не предупреждение)."""
    truncated = {RESERVE: AS_OF_MAX - timedelta(minutes=30)}
    violations = check_cutoff_order(FORMULAS, AS_OF_MAX, WATERMARKS, applied=truncated)
    assert [v.subtrahend for v in violations] == [RESERVE]
    assert violations[0].loss_seconds > 0
    with pytest.raises(CutoffOrderError) as exc:
        assert_cutoff_order(FORMULAS, AS_OF_MAX, WATERMARKS, applied=truncated)
    assert RESERVE in str(exc.value)
    assert "B6" in str(exc.value)


def test_truncating_the_non_rollbackable_aggregate_is_caught() -> None:
    """Отсечка upsert-агрегата — ровно тот механизм, что искажал B6; гейт обязан её ловить."""
    violations = check_cutoff_order(
        FORMULAS, AS_OF_MAX, WATERMARKS, applied={PLACEMENT: SNAPSHOT_AT - timedelta(seconds=1)}
    )
    assert [v.subtrahend for v in violations] == [PLACEMENT]


def test_latest_policy_has_nothing_to_check() -> None:
    """В `latest` отсечки нет вовсе — значит и удалять строки вычитаемого нечем."""
    assert check_cutoff_order(FORMULAS, None, WATERMARKS) == ()


def test_unmeasured_table_is_a_failure_not_silence() -> None:
    """Нет замера — гейт «есть, но не работает». Это отказ, а не тишина (найдено на code-review)."""
    with pytest.raises(CutoffOrderError, match="нет замера свежести"):
        check_cutoff_order(FORMULAS, AS_OF_MAX, {})


def test_unknown_table_name_cannot_silently_disable_the_gate() -> None:
    """Опечатка в имени не должна выглядеть как «класс запрещает отсечку» — обязан быть отказ."""
    from src.models.errors import FreshnessError
    from src.reconcile.cutoff_gate import SubtractionFormula

    broken = (
        SubtractionFormula(
            block="B6", description="опечатка в имени вычитаемого",
            minuend=(SNAPSHOT,), subtrahend=("РегистрыНакопления.Опечатка",),
        ),
    )
    with pytest.raises(FreshnessError, match="отсутствует в реестре"):
        check_cutoff_order(broken, AS_OF_MAX, {**WATERMARKS, "РегистрыНакопления.Опечатка": DOCS_AT})


def test_formulas_follow_the_selected_sources() -> None:
    """Объявление формул обязано отражать фактически выбранные источники прогона."""
    docs = formulas_for(placement_from_docs=True, request_source="itogi")
    b9a_docs = next(f for f in docs if f.block == "B9a")
    assert b9a_docs.minuend == (PLAN_ITEMS, "Документы.План")
    assert b9a_docs.subtrahend == (PLACEMENT,)

    reg = formulas_for(placement_from_docs=False, request_source="moves")
    b6_moves = next(f for f in reg if f.block == "B6")
    assert b6_moves.minuend == ("РегистрыНакопления.ОстаткиЗаявок",)

    b5 = next(f for f in reg if f.block == "B5")
    assert b5.subtrahend == (CORRECTION_ITEMS,)


def test_every_declared_table_is_registered() -> None:
    """Формулы гейта не должны ссылаться на таблицы вне реестра — иначе горизонт не измерить."""
    from src.config.source_registry import BY_NAME

    for placement_from_docs in (False, True):
        for request_source in ("itogi", "moves", "itogi_plus_delta"):
            for f in formulas_for(
                placement_from_docs=placement_from_docs, request_source=request_source
            ):
                for table in (*f.minuend, *f.subtrahend):
                    assert table in BY_NAME, table
