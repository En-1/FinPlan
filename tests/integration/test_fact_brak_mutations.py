"""Ш12, REQ-4: мутационное зондирование проверки населения B2 `ФактБрак`.

## Класс мутаций — под НАЙДЕННЫЙ механизм, а не под удобный реестр

Ш12 оказался не нарушением гранулярности: строка не удваивалась свёрткой, она **не доходила до
публикации** (у неё был нулевой брак на момент прогона). Поэтому класс здесь другой — **«потеря или
размножение строки фильтром либо соединением»**, и реестр `tests/support/mutations.py::LOGIC_COPIES`
намеренно НЕ расширен: он объявляет копии одной логики для симметричных мутаций гейта
гранулярности, а предмет проверки Ш12 — равенство продуктивного пути независимому пересчёту, где
вторая «копия» есть оракул, а не вторая реализация. Втискивать одно в другое ради галочки мандат
запрещает. От оснастки взято то, что к делу относится: тип `MutationNotApplied` и правило
«мутация обязана примениться, иначе прогон ничего не доказывает».

## Почему `match=` сужен до текста правила

Находка ревью Ш9: мутация, краснеющая НЕ ТЕМ правилом, о целевом не доказывает ничего — там все
мутации констант краснели на `G5`, и целевая сверка `G1` осталась недоказанной. Здесь `match`
сужен до `POPULATION_MISMATCH` — текста именно того утверждения, которое проверяет REQ-2. Красный
по любой другой причине (упавший запрос, пустое население, вырождение случая) этим `match` не
пройдёт.

## Асимметрия здесь — предмет, а не изъян

Мутация в продуктивный путь ОДИН обязана краснеть: проверка на то и стоит, чтобы ловить
разошедшееся с источником население. Мутация, внесённая **в оба** текста сразу (продуктивный путь и
пересчёт), обязана остаться ЗЕЛЁНОЙ — и это объявленный предел проверки, а не её провал: одинаково
неверное условие населения в продукте и в оракуле она не видит. Такой случай ловит операторская
приёмка «экран == документ 1С», а не этот тест. Обе стороны предъявлены ниже.

## Модуль помечен `data_dependent`

Мутации замеряются на живой BI: их эффект зависит от того, есть ли в населении строки,
чувствительные к снятому предикату. Правило разметки закрыто задачей Ш15.
"""

from __future__ import annotations

import pytest

from src.extract.sources import fact_plan
from tests.integration import test_fact_brak_line_coverage as cov
from tests.support.mutations import MutationNotApplied

pytestmark = pytest.mark.data_dependent

#: Мутации продуктивного пути: (атрибут модуля, пары подстановок).
#:
#: Замеры 2026-09-04, `as_of = 09:01:43`. База в каждой строке названа своя: население источника
#: шевелится при фиксированном `as_of` (см. докстринг `test_fact_brak_line_coverage`), поэтому
#: единого «база = N» на все замеры не существует, и приводить его было бы подгонкой.
#: A1 → 2 722 строк / 108 773 шт (база 7 581 / 113 632) · A2 → 4 676 / 14 075 (та же база) ·
#: A3 → 7 532 / 113 530 (та же база) · A4 → публикует 54 338 строк при 7 592 в источнике,
#: то есть размножает 46 746 (база 7 592).
ASYMMETRIC = [
    pytest.param(
        "_FROM_WHERE",
        (("  AND pt.AdmDeleted IS NULL{cut_main}",
          "  AND pt.AdmDeleted IS NULL AND pt.КоличествоШтБрак <> 1{cut_main}"),),
        id="A1-потеря-строки-фильтром",
    ),
    pytest.param(
        "_FROM_WHERE",
        (("LEFT JOIN ri ON ri.nom", "JOIN ri ON ri.nom"),),
        id="A2-потеря-строки-соединением-ri",
    ),
    pytest.param(
        "_FROM_WHERE",
        (("LEFT JOIN fdp ON fdp.plan_ref", "JOIN fdp ON fdp.plan_ref"),),
        id="A3-потеря-строки-соединением-fdp",
    ),
    pytest.param(
        "_FROM_WHERE",
        (("LEFT JOIN ri ON ri.nom = pt.Номенклатура AND ri.sz = pt.Размер",
          "LEFT JOIN ri ON ri.nom = pt.Номенклатура"),),
        id="A4-размножение-строки-неполным-ключом-соединения-ri",
    ),
]

#: ВЫЖИВШАЯ мутация — записана, а не выброшена. Снятие свёртки в CTE `ri`
#: (`AVG(СредняяМасса)` + `GROUP BY` → выбор значения без группировки) население НЕ сдвинуло:
#: замер 2026-09-04 дал ровно источник, потому что среди публикуемого населения не нашлось пары
#: (Номенклатура, Размер) более чем с одной строкой `РазмерыИзделия` при `СредняяМасса > 0`.
#: Мутация, не меняющая результат, ничего не доказывает — ни в плюс, ни в минус, — и выдавать её за
#: пройденное зондирование нельзя. Размножение через `ri` предъявлено иначе: неполным ключом
#: соединения (A4), где эффект измерен.
SURVIVED_NOTE = "снятие свёртки ri (AVG + GROUP BY) — эффект 0 на замере 2026-09-04"


def _mutate(monkeypatch, module, attr: str, pairs) -> None:  # type: ignore[no-untyped-def]
    """Внести подстановки в текст и УБЕДИТЬСЯ, что они применились (иначе прогон ложно-зелёный)."""
    original = getattr(module, attr)
    mutated = original
    for old, new in pairs:
        if old not in mutated:
            raise MutationNotApplied(
                f"{module.__name__}.{attr}: подстановка не найдена (искали {old!r}). "
                "Текст блока изменился — мутация не применилась, и прогон не доказывает ничего."
            )
        mutated = mutated.replace(old, new)
    if mutated == original:
        raise MutationNotApplied(f"{module.__name__}.{attr}: текст не изменился")
    monkeypatch.setattr(module, attr, mutated)


@pytest.fixture(scope="module")
def conn():  # type: ignore[no-untyped-def]
    from src.config.settings import load_mssql_settings, load_retry_settings
    from src.db.connection import get_connection

    with get_connection(load_mssql_settings(), load_retry_settings()) as c:
        yield c


@pytest.fixture(scope="module")
def as_of(conn):  # type: ignore[no-untyped-def]
    from src.config.settings import load_as_of_thresholds
    from src.db.freshness import decide_as_of, snapshot

    decision = decide_as_of(snapshot(conn), "strict", load_as_of_thresholds())
    if decision.as_of is None:
        pytest.skip("as_of не определён политикой strict — зондировать нечего на каком момент.")
    return decision.as_of


@pytest.mark.parametrize(("attr", "pairs"), ASYMMETRIC)
def test_asymmetric_mutation_reddens_the_population_rule(
    monkeypatch, conn, as_of, attr: str, pairs
) -> None:  # type: ignore[no-untyped-def]
    """REQ-4: мутация продуктивного пути краснеет ИМЕННО правилом REQ-2."""
    _mutate(monkeypatch, fact_plan, attr, pairs)
    with pytest.raises(AssertionError, match=cov.POPULATION_MISMATCH):
        cov.assert_population_matches(conn, as_of)


def test_oracle_only_mutation_also_reddens_the_population_rule(
    monkeypatch, conn, as_of
) -> None:  # type: ignore[no-untyped-def]
    """REQ-4, вторая сторона: проверка чувствительна и к ОРАКУЛУ, а не только к блоку.

    Конституция, принцип X, эвристика тавтологии: «если обе стороны сравнения выводятся из одного
    промежуточного результата одним путём — считать тавтологией по умолчанию, пока не показаны
    падающие мутации». Здесь падающие мутации показаны с ОБЕИХ сторон: A1-A4 ломают блок, эта —
    только пересчёт. Проверка, чувствительная к каждой стороне по отдельности, не выводит одну из
    другой; тавтологией она быть не может.
    """
    _mutate(
        monkeypatch, cov, "_RECOUNT",
        (("  AND pt.КоличествоШтБрак > 0",
          "  AND pt.КоличествоШтБрак > 1"),),
    )
    with pytest.raises(AssertionError, match=cov.POPULATION_MISMATCH):
        cov.assert_population_matches(conn, as_of)


def test_symmetric_mutation_stays_green_and_that_is_the_declared_limit(
    monkeypatch, conn, as_of
) -> None:  # type: ignore[no-untyped-def]
    """REQ-4, предел: одинаково неверное население в продукте и в оракуле проверке не видно.

    ## Отношение к конституции, принцип X

    Формулировка принципа X — «провал симметричной мутации при зелёных асимметричных не частичный
    успех, а отсутствие гейта» — на эту проверку **буквально не ложится, и это заявляется, а не
    обходится молчанием**.

    Обоснование самого принципа названо в конституции: правило ловит случаи, где «ошибка в общем
    предшественнике сокращается на обеих сторонах» (инвариант баланса фичи 003, сверка
    `detail == summary`, SC-001 этапа 2.5). Общего предшественника здесь нет: `_FROM_WHERE` и
    `cov._RECOUNT` — два независимо набранных текста SQL над одними исходными таблицами, и ОДНА
    ошибка физически не может проявиться в обоих. Симметричная мутация ниже — это ДВЕ правки,
    внесённые вручную в две несвязанные строки; она моделирует не единичный дефект, а согласованное
    изменение обоих текстов, то есть смену самой спецификации населения.

    Что при этом не остаётся необоснованным: тавтологичности здесь нет, и она доказана мутациями с
    ОБЕИХ сторон — блок (A1-A4) и оракул
    (`test_oracle_only_mutation_also_reddens_the_population_rule`) краснят проверку по отдельности.
    Именно это требует эвристика принципа X.

    Остаточный предел настоящий: если население блока и население оракула ОДИНАКОВО не соответствуют
    `.sel`, проверка молчит. Ловит это операторская приёмка «экран == документ 1С», а не этот тест.
    Предел закреплён тестом, а не строкой в документе, чтобы попытка выдать проверку за защиту от
    неверного населения натыкалась на явное «нет».
    """
    _mutate(
        monkeypatch, fact_plan, "_FROM_WHERE",
        (("  AND pt.AdmDeleted IS NULL{cut_main}",
          "  AND pt.AdmDeleted IS NULL AND pt.КоличествоШтБрак <> 1{cut_main}"),),
    )
    _mutate(
        monkeypatch, cov, "_RECOUNT",
        (("  AND pt.КоличествоШтБрак > 0",
          "  AND pt.КоличествоШтБрак > 0\n  AND pt.КоличествоШтБрак <> 1"),),
    )
    core = cov.assert_population_matches(conn, as_of)
    assert core > 0, (
        "симметричная мутация выродила население до нуля — прогон не показывает, что правило "
        "осталось зелёным ПРИ НЕПУСТОМ населении"
    )
