"""Мутационные тесты инварианта баланса — FR-037.3, SC-014, REQ-A6.2.

**Зачем на живой БД.** Инвариант проверяет соответствие продуктивного расчёта независимому; подделать
это на фикстурах нельзя — в редакции 2026-08-04 тождество выполнялось алгебраически и юнит-тесты этого
не замечали (Δ = 0 сохранялась при перевёрнутом знаке `ВидДвижения`). Поэтому мутации вносятся в
**продуктивные** константы SQL и проверяется, что инвариант падает.

Правило: тест, который не падает на мутации, считается несуществующим. Поэтому каждая мутация здесь —
отдельный тест, и baseline (без мутации) тоже проверяется: иначе «падает всегда» выглядело бы как успех.

Скипаются без `MSSQL_HOST` (tests/conftest.py).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.config.settings import (
    load_as_of_thresholds,
    load_mssql_settings,
    load_retry_settings,
)
from src.db.connection import get_connection
from src.db.freshness import decide_as_of, snapshot
from src.extract.sources import balances_src
from src.models.errors import InvariantError
from src.models.run_metadata import PeriodParams
from src.reconcile import balance_terms
from src.reconcile.balance_terms import fetch_balance_terms, fetch_published_terms
from src.reconcile.invariants import (
    PublishedTerms,
    assert_block_identity,
    assert_published_identity,
    check_identity,
)
from tests.support.mutations import apply_symmetric

PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 5, 1), date2=date(2026, 6, 1), date3=date(2026, 7, 1),
    today=date(2026, 7, 24), shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
)


@pytest.fixture(scope="module")
def conn():  # type: ignore[no-untyped-def]
    with get_connection(load_mssql_settings(), load_retry_settings()) as c:
        yield c


@pytest.fixture(scope="module")
def as_of(conn) -> datetime:  # type: ignore[no-untyped-def]
    decision = decide_as_of(snapshot(conn), "strict", load_as_of_thresholds())
    assert decision.as_of is not None
    return decision.as_of


def _terms(conn, as_of_value: datetime, **kwargs: object):  # type: ignore[no-untyped-def]
    return fetch_balance_terms(
        conn, PERIOD, as_of_value, placement_from_docs=False, request_source="itogi", **kwargs  # type: ignore[arg-type]
    )


# --- Baseline ---------------------------------------------------------------------------------------

def test_identity_holds_without_mutation(conn, as_of) -> None:  # type: ignore[no-untyped-def]
    """Без мутаций тождество выполняется — иначе «падает на мутации» ничего не доказывает."""
    terms = _terms(conn, as_of)
    assert check_identity(terms) is None, (
        f"слева {terms.left}, справа {terms.right}: члены посчитаны на одном as_of, "
        "расхождение означало бы дефект формулы или грануляции населения"
    )


# --- Мутация 1: перевёрнутый знак ВидДвижения ------------------------------------------------------

def test_flipped_movement_sign_breaks_identity(  # type: ignore[no-untyped-def]
    conn, as_of, monkeypatch
) -> None:
    """Именно эта мутация проходила незамеченной в редакции 2026-08-04."""
    flipped = balances_src._REZ.replace(
        "CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END",
        "CASE WHEN ВидДвижения = 0 THEN -КоличествоШт ELSE КоличествоШт END",
    )
    assert flipped != balances_src._REZ, "мутация не применилась — тест ничего не проверяет"
    monkeypatch.setattr(balances_src, "_REZ", flipped)

    with pytest.raises(InvariantError):
        assert_block_identity([_terms(conn, as_of)])


def test_flipped_movement_sign_breaks_published_numbers(  # type: ignore[no-untyped-def]
    conn, as_of, monkeypatch
) -> None:
    """FR-037.2: та же мутация обязана ломать и сверку ОПУБЛИКОВАННЫХ чисел блока."""
    independent = fetch_published_terms(conn, PERIOD, as_of)

    flipped = balances_src._REZ.replace(
        "CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END",
        "CASE WHEN ВидДвижения = 0 THEN -КоличествоШт ELSE КоличествоШт END",
    )
    monkeypatch.setattr(balances_src, "_REZ", flipped)
    tab = balances_src.fetch_balances(conn, PERIOD, as_of, request_source="itogi")
    produced = {
        src: PublishedTerms(
            source=src,
            qty_pcs=sum((r.qty_pcs for r in tab if r.source == src), Decimal(0)),
            rows=sum(1 for r in tab if r.source == src),
        )
        for src in ("Остатки", "ОстаткиНепр")
    }
    with pytest.raises(InvariantError, match="не воспроизводятся независимым пересчётом"):
        assert_published_identity(produced, independent)


# --- Мутация 2: выброшен вычет «собрано» из размещения ---------------------------------------------

def test_placement_without_assembled_deduction_breaks_identity(  # type: ignore[no-untyped-def]
    conn, as_of, monkeypatch
) -> None:
    """Вторая мутация, которую прежний инвариант не замечал."""
    mutated = balances_src._SQL_TEMPLATE.replace(
        "(COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0))", "COALESCE(rzm.kol, 0)"
    )
    assert mutated != balances_src._SQL_TEMPLATE, "мутация не применилась"
    monkeypatch.setattr(balances_src, "_SQL_TEMPLATE", mutated)

    with pytest.raises(InvariantError):
        assert_block_identity([_terms(conn, as_of)])


# --- Мутация 4: ослаблен фильтр публикации (найдена гейтом formula-verifier) -----------------------

def test_relaxed_publication_filter_breaks_published_rows(  # type: ignore[no-untyped-def]
    conn, as_of, monkeypatch
) -> None:
    """`Поле1 > 0` → `>= 0`: суммы штук НЕ меняются, а состав публикуемых строк растёт втрое.

    Эта мутация проходила мимо обеих проверок, пока сверялись только суммы (замер гейта: 15 634 → 47 569
    строк при неизменных 104 840 / 6 361 шт). Поэтому инвариант публикуемого населения сверяет и число
    строк — тест закрепляет именно это.
    """
    independent = fetch_published_terms(conn, PERIOD, as_of)

    relaxed = balances_src._PUBLICATION_FILTER.replace("netto.pole1 > 0", "netto.pole1 >= 0")
    assert relaxed != balances_src._PUBLICATION_FILTER, "мутация не применилась"
    monkeypatch.setattr(balances_src, "_PUBLICATION_FILTER", relaxed)
    tab = balances_src.fetch_balances(conn, PERIOD, as_of, request_source="itogi")
    produced = {
        src: PublishedTerms(
            source=src,
            qty_pcs=sum((r.qty_pcs for r in tab if r.source == src), Decimal(0)),
            rows=sum(1 for r in tab if r.source == src),
        )
        for src in ("Остатки", "ОстаткиНепр")
    }
    with pytest.raises(InvariantError, match="строк"):
        assert_published_identity(produced, independent)


# --- Мутация 3: один член снят на другом as_of -----------------------------------------------------

def test_member_on_a_different_as_of_breaks_identity(conn, as_of) -> None:  # type: ignore[no-untyped-def]
    """FR-024: рассинхрон момента у одного члена обязан ронять тождество."""
    terms = _terms(conn, as_of, as_of_override={"reserve": as_of - timedelta(days=1)})
    violation = check_identity(terms)
    assert violation is not None, (
        "резерв на другом моменте не изменил сумму — либо резерв на этом as_of пуст, либо "
        "независимость членов утрачена; и то и другое требует разбора, а не зелёного теста"
    )
    with pytest.raises(InvariantError):
        assert_block_identity([terms])


# ====================================================================================================
# Фича 005 — класс «нарушение гранулярности» и СИММЕТРИЯ мутации (конституция 1.6.0, принцип X)
# ====================================================================================================
#
# Все мутации выше — АСИММЕТРИЧНЫЕ: они правят одну копию логики (`balances_src`), а независимый
# пересчёт (`balance_terms`) остаётся нетронутым. По конституции 1.6.0 такая мутация краснеет **по
# построению** — она доказывает лишь то, что копии различаются. Гейтом она не является.
#
# Ниже — мутации, вносимые ОДИНАКОВО во все копии через `apply_symmetric`. Ключевое ожидание
# разное по классам, и это не небрежность, а суть дела:
#   * класс (а) сопоставление  → тождество сумм НЕ падает (ошибка сокращается) → ловит СТРУКТУРНЫЙ гейт;
#   * классы (в), (г)          → падают и структурный гейт, и/или инвариант.
# Провал класса (а) при зелёных остальных = отсутствие гейта, а не частичный успех (FR-006, SC-003).


def test_symmetric_bridge_is_invisible_to_the_sum_identity(  # type: ignore[no-untyped-def]
    conn, as_of, monkeypatch
) -> None:
    """Класс (а), доказательство ПРИЧИНЫ: симметричный возврат моста НЕ виден тождеству сумм.

    Это не «тест на баг» — это фиксация того, почему дефект прожил в коде: одинаковая ошибка в обеих
    копиях сокращается, и Δ остаётся нулевой. Тест обязан быть здесь, иначе исчезнет обоснование, зачем
    вообще нужен структурный гейт, и кто-нибудь «упростит» его как дублирующий инвариант.
    """
    # Ключ подменён на другой РЕАЛЬНЫЙ столбец регистра, а не на «узкую» пару: так мутация остаётся
    # валидным SQL (алиас `ka` сохраняется, соединения не ломаются), но резерв начинает
    # сопоставляться по ключу, не являющемуся ключом единственности — суть формы (а).
    apply_symmetric(
        monkeypatch, "reserve-match",
        "КлючиАналитики AS ka", "Спецификация AS ka",
    )
    apply_symmetric(
        monkeypatch, "reserve-match",
        "GROUP BY Заявка, Номенклатура, КлючиАналитики",
        "GROUP BY Заявка, Номенклатура, Спецификация",
    )
    # `netto` (продуктивный путь) и `reserve` (независимый член) читают ОДИН И ТОТ ЖЕ текст CTE,
    # поэтому одинаковая ошибка меняет оба слагаемых на одну величину и Δ остаётся нулевой.
    assert check_identity(_terms(conn, as_of)) is None, (
        "тождество сумм упало на симметричной мутации — это опровергло бы обоснование структурного "
        "гейта; разберите ПОЧЕМУ, прежде чем править тест"
    )


def test_asymmetric_matching_breaks_identity(conn, as_of, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Класс (б): сопоставление по `ka` на одной стороне и по «узкому» ключу на другой.

    Асимметричная мутация — краснеет по построению, гейтом не является; включена как контроль того,
    что инвариант вообще реагирует на расхождение копий.
    """
    mutated = balance_terms._REZ.replace(
        "GROUP BY Заявка, Номенклатура, КлючиАналитики",
        "GROUP BY Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер",
    ).replace(
        "SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,",
        "SELECT Заявка AS req, Номенклатура AS nom, ИДХарактеристики AS idh, ПартияГарнитурНомер AS pgn,",
    )
    assert mutated != balance_terms._REZ, "мутация не применилась"
    monkeypatch.setattr(balance_terms, "_REZ", mutated)
    monkeypatch.setattr(
        balance_terms, "_REZ_JOIN",
        "rez.req = pop.req AND rez.nom = pop.nom AND rez.idh = pop.zakaz",
    )
    with pytest.raises(InvariantError):
        assert_block_identity([_terms(conn, as_of)])


def test_symmetric_series_condition_is_invisible_to_the_sum_identity(  # type: ignore[no-untyped-def]
    conn, as_of, monkeypatch
) -> None:
    """Класс (г), findings-тест: симметричная подмена `СерияНоменклатуры` НЕ видна тождеству сумм.

    Найдено при реализации фичи 005 и противоречит первоначальному ожиданию плана. Причина
    структурная: `right = netto + reserve + placement`, где `netto` берётся из ПРОДУКТИВНОГО пути,
    а `reserve` — из независимого, и **оба читают один и тот же текст CTE**. Одинаковая правка
    меняет оба слагаемых на одну величину.

    Следствие шире исходной постановки фичи: инвариант не покрывает симметрично НИ ОДНУ правку CTE
    резерва — ни ключ, ни фильтры. Поэтому фильтры объявлены явно и проверяются структурным гейтом
    (G5), а этот тест закрепляет саму причину, чтобы её не «починили» обратно.
    """
    apply_symmetric(
        monkeypatch, "reserve-match",
        "СерияНоменклатуры = ?",
        "СерияНоменклатуры <> ?",
    )
    assert check_identity(_terms(conn, as_of)) is None, (
        "тождество упало на симметричной правке фильтра — если это стало возможно, значит "
        "независимость членов изменилась; разберите ПОЧЕМУ, прежде чем править тест"
    )
