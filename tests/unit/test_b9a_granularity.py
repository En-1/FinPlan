"""Мутационное зондирование блока B9a `ОстатокПланов` — задача Ш9.

## Что здесь доказывается

Правка Ш9 сняла нарушение гранулярности формы **(б)**: в пути регистра свёртки не было ВОВСЕ.
`Период` — измерение `РегистрыНакопления.РазмещениеВПланы.Обороты`, поэтому у одного ключа
потребления лежит несколько исторических строк, а нетто считалось построчно. Пара «разместили» →
«собрали» друг друга не гасила: `transform/aggregate.py` фильтрует `КоличествоШт > 0` ДО агрегации
`#таб3`, значит отрицательная строка «собрали» выбрасывалась, а положительная «разместили»
публиковалась целиком.

Замер на живом BI 2026-09-04 (`as_of` 09:01:43): 12 371 построчная строка давала **93 851 шт**
против **80 355 шт** на 6 508 ключах после свёртки; на ключе заявка `СЛ00056207` / план `436802` —
**978 против 4** при составе плана 978 шт, из которых 974 уже собрано.

Приёмочный случай живой и потому смертный (`tests/integration/test_plan_balances_netto.py` даёт
громкий `SKIP` при вырождении). **Постоянную защиту несут мутации в этом файле**: они не зависят от
содержимого BI.

## Симметрия (конституция 1.7.0, принцип X)

**Копия логики одна — модуль `plan_balances_src`; различие «симметричная / асимметричная»
неприменимо.** Проверено: `_B9B` читает ДРУГОЙ источник (снимок `ОстаткиПланов.Итоги@3999`,
ресурс `КоличествоШтКПоступлению`) и вычитания не содержит вовсе; независимого пересчёта инварианта
для B9a не существует (`reconcile/balance_terms.py` — только B6); `balances_src._RZM_REG` /
`balance_terms._RZM` читают тот же регистр, но это ДРУГАЯ единица — размещение блока B6 с двумя
отдельными ресурсами и ключом, включающим `КлючиАналитики` (объявленный пробел фичи 005).

В реестре у единицы `b9a-placement-netto` тем не менее ДВЕ записи, и это не дублирование: текст CTE
физически существует дважды — как исходная константа `_RZM_NETTO` (её сверяет G5 на константах) и
как часть собранного запроса `_B9A_REG` (его разбирают G1–G3). Конкатенация выполняется на импорте,
поэтому подстановка только в константу оставила бы исполняемый запрос чистым, и «красный» доказывал
бы лишь расхождение копий, а не работу правила.

## Объявленные пределы покрытия (принцип V)

1. **Размножение через `LEFT JOIN fdp` структурный гейт не проверяет и проверять не может:**
   однозначность `fdp` — свойство ДАННЫХ, а не текста. Она измерена (2026-09-04: 6 899 строк на
   6 899 планов, планов с более чем одной строкой — 0) и утверждается приёмочным тестом на живом BI.
   Гейт закрывает соседний класс: население нельзя молча превратить в присоединённый член
   (`role="population"`, мутация M-B9A-4).
2. **Порядок связывания параметров** гейт не читает — он сверяет значения. Порядок проверяет
   `test_binding_of_the_run_parameters` ниже.
"""

from __future__ import annotations

import pathlib
from dataclasses import replace
from datetime import date, datetime

import pytest

from src.extract.sources import plan_balances_src
from src.models.run_metadata import PeriodParams
from src.reconcile import granularity_gate
from src.reconcile.granularity_gate import (
    DECLARED_TERMS_B9A_DOCS,
    DECLARED_TERMS_B9A_REG,
    OUTER_NOT_DECLARED,
    RUN_PARAM,
    DeclaredQuery,
    DeclaredTerm,
    GranularityViolation,
    assert_granularity,
)
from src.reconcile.granularity_gate import _QUERY_SHAPES
from tests.support.mutations import LOGIC_COPIES, apply_symmetric

#: Корень репозитория: скан от `cwd` был бы пуст при запуске pytest не из корня.
_REPO = pathlib.Path(__file__).resolve().parents[2]

AS_OF = datetime(2026, 9, 4, 9, 1, 43)


def _sql(*, from_docs: bool = False, as_of: datetime | None = None) -> str:
    return plan_balances_src.build_b9a_sql(as_of, from_docs=from_docs)


def _query(*, from_docs: bool = False) -> DeclaredQuery:
    branch = "docs" if from_docs else "register"
    return _QUERY_SHAPES[f"plan_balances_src (B9a ОстатокПланов)/{branch}"]


def _gate(*, from_docs: bool = False, as_of: datetime | None = None) -> None:
    """Прогон гейта РОВНО в той форме, в какой он идёт в проде.

    `query=` передаётся всегда (задача П1): без него хелпер проверял бы меньше, чем
    `assert_granularity_all_copies`, и мутация внешнего текста осталась бы зелёной в тесте, будучи
    красной в проде. Расхождение теста с продуктивным вызовом — тот же класс, что и сам пробел
    покрытия: «проверено» означало бы «проверено не то».
    """
    terms = DECLARED_TERMS_B9A_DOCS if from_docs else DECLARED_TERMS_B9A_REG
    assert_granularity(
        _sql(from_docs=from_docs, as_of=as_of),
        terms=terms,
        as_of=as_of,
        query=_query(from_docs=from_docs),
    )


# --- M-B9A-0: baseline ------------------------------------------------------------------------------

@pytest.mark.parametrize("from_docs", [False, True])
@pytest.mark.parametrize("as_of", [None, AS_OF])
def test_baseline_gate_is_green(from_docs: bool, as_of: datetime | None) -> None:
    """Без мутаций гейт проходит во ВСЕХ конфигурациях — иначе «падает всегда» выглядело бы успехом.

    Обе ветки источника размещения и оба состояния отсечки: ложный красный на легальном прогоне
    вреден так же, как пропуск, — он приучает обходить гейт.
    """
    _gate(from_docs=from_docs, as_of=as_of)


def test_the_defect_is_gone_from_the_group_key() -> None:
    """Свёртка регистра существует и стоит на ключе ПОТРЕБЛЕНИЯ — предмет задачи Ш9."""
    assert "GROUP BY Заявка, Номенклатура, План" in plan_balances_src._RZM_NETTO
    assert "SUM(КоличествоШт - КоличествоШтСобрано) AS kol" in plan_balances_src._RZM_NETTO
    # Ключ не шире потребления: `КлючиАналитики` и `Период` наружу не проецируются.
    assert "КлючиАналитики" not in plan_balances_src._RZM_NETTO
    assert "Период" not in plan_balances_src._RZM_NETTO
    # И построчного нетто в собранном запросе больше нет.
    assert "ob.КоличествоШт - ob.КоличествоШтСобрано" not in plan_balances_src._B9A_REG


def test_the_docs_variant_shares_the_consumption_key() -> None:
    """Путь план-документов свёрнут по тому же ключу потребления (REQ-4)."""
    assert "GROUP BY pt.Заявка, pt.Номенклатура, pt.Ссылка" in plan_balances_src._B9A_PLC
    assert "GROUP BY Заявка, Номенклатура, План" in plan_balances_src._B9A_SOB
    assert "КлючиАналитики" not in plan_balances_src._B9A_PLC
    assert "КлючиАналитики" not in plan_balances_src._B9A_SOB
    assert "sob.ka = plc.ka" not in plan_balances_src._B9A_DOCS


# --- Мутации пути регистра: возврат дефекта и его соседей -------------------------------------------

def test_dropping_the_collapse_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-1: `GROUP BY` снят — ровно исходный дефект Ш9 (свёртки нет вовсе).

    **Краснеет `G5`, а не `G1`, и это записано, а не умолчано.** `_check_declared_shape` (allow-list
    текста CTE на ИСХОДНЫХ константах) стоит в `assert_granularity` ПЕРВЫМ, поэтому подмена
    константы упирается в него и до сверки ключа правилом `G1` дело не доходит. Доказано ровно то,
    что написано: возврат дефекта в текст CTE не проходит молча. Само правило `G1` для этой единицы
    доказано отдельно — тестами `..._is_proven_red_by_g1` (окно 103, REQ-2).
    """
    apply_symmetric(
        monkeypatch,
        "b9a-placement-netto",
        "\n    GROUP BY Заявка, Номенклатура, План",
        "",
    )
    with pytest.raises(GranularityViolation, match=r"^G5 \[b9a-placement-netto\]: константа"):
        _gate()


def test_a_wider_collapse_key_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-2: ключ ШИРЕ ключа потребления (`+ КлючиАналитики`).

    Именно эта форма и оставляет дефект живым: строки, гасящие друг друга, остаются отдельными и
    погибают в фильтре `КоличествоШт > 0` до агрегации. Замер: +21 шт и 10 775 строк против 6 508.

    **Краснеет `G5`, а не `G1`, и это записано, а не умолчано.** `_check_declared_shape` (allow-list
    текста CTE на ИСХОДНЫХ константах) стоит в `assert_granularity` ПЕРВЫМ, поэтому подмена
    константы упирается в него и до сверки ключа правилом `G1` дело не доходит. Доказано ровно то,
    что написано: возврат дефекта в текст CTE не проходит молча. Само правило `G1` для этой единицы
    доказано отдельно — тестами `..._is_proven_red_by_g1` (окно 103, REQ-2).
    """
    apply_symmetric(
        monkeypatch,
        "b9a-placement-netto",
        "GROUP BY Заявка, Номенклатура, План",
        "GROUP BY Заявка, Номенклатура, КлючиАналитики, План",
    )
    with pytest.raises(GranularityViolation, match=r"^G5 \[b9a-placement-netto\]: константа"):
        _gate()


def test_a_narrower_collapse_key_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-3: ключ УЖЕ ключа потребления (без `План`) — в одну строку сложились бы разные планы.

    **Краснеет `G5`, а не `G1`, и это записано, а не умолчано.** `_check_declared_shape` (allow-list
    текста CTE на ИСХОДНЫХ константах) стоит в `assert_granularity` ПЕРВЫМ, поэтому подмена
    константы упирается в него и до сверки ключа правилом `G1` дело не доходит. Доказано ровно то,
    что написано: возврат дефекта в текст CTE не проходит молча. Само правило `G1` для этой единицы
    доказано отдельно — тестами `..._is_proven_red_by_g1` (окно 103, REQ-2).
    """
    apply_symmetric(
        monkeypatch,
        "b9a-placement-netto",
        "GROUP BY Заявка, Номенклатура, План",
        "GROUP BY Заявка, Номенклатура",
    )
    with pytest.raises(GranularityViolation, match=r"^G5 \[b9a-placement-netto\]: константа"):
        _gate()


def test_turning_the_population_into_a_joined_member_reddens_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-B9A-4: население уведено в присоединённый член, ведущей таблицей стал `fdp`.

    Это возвращённое размножение: строка размещения множилась бы на строки `fdp`. Мутация лежит
    ТОЛЬКО в собранном запросе, поэтому сверка констант её не видит и краснеет именно G1 — то
    правило, которое роль `population` и вводит.
    """
    apply_symmetric(
        monkeypatch,
        "b9a-reg-join",
        "FROM rzm ob\nJOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = ob.plan_ref",
        "FROM fdp\nJOIN rzm ob ON ob.plan_ref = fdp.plan_ref\n"
        "JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = ob.plan_ref",
    )
    with pytest.raises(
        GranularityViolation, match=r"^G1 \[b9a-placement-netto\]: CTE 'rzm' объявлен населением"
    ):
        _gate()


def test_flipping_the_sign_of_the_collected_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-5: знак `КоличествоШтСобрано` перевёрнут — вместо остатка публиковалась бы сумма."""
    apply_symmetric(
        monkeypatch,
        "b9a-placement-netto",
        "SUM(КоличествоШт - КоличествоШтСобрано)",
        "SUM(КоличествоШт + КоличествоШтСобрано)",
    )
    with pytest.raises(GranularityViolation, match="G5"):
        _gate()


def test_added_predicate_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-6: ДОБАВЛЕННЫЙ предикат — класс, который не ловит «объявленный предикат на месте»."""
    apply_symmetric(
        monkeypatch,
        "b9a-placement-netto",
        "WHERE AdmDeleted IS NULL{cut_rzm}",
        "WHERE AdmDeleted IS NULL AND КоличествоШт > 1{cut_rzm}",
    )
    with pytest.raises(GranularityViolation, match="G5"):
        _gate()


def test_a_predicate_dressed_as_a_cutoff_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-7: предикат, ОДЕТЫЙ В ФОРМУ ОТСЕЧКИ, — известный класс обхода нормализации.

    К `РазмещениеВПланы.Обороты` отсечка не применяется вовсе (upsert-агрегат, решает реестр
    источников), поэтому «отсечка» в этом CTE — это добавленный фильтр под чужим именем.
    """
    apply_symmetric(
        monkeypatch,
        "b9a-placement-netto",
        "WHERE AdmDeleted IS NULL{cut_rzm}",
        "WHERE AdmDeleted IS NULL AND AdmInserted <= '2026-01-01'{cut_rzm}",
    )
    with pytest.raises(GranularityViolation, match="G5"):
        _gate(as_of=AS_OF)


# --- Мутации пути план-документов -------------------------------------------------------------------

def test_dropping_the_docs_collapse_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-8: свёртка населения план-документов снята.

    **Краснеет `G5`, а не `G1`, и это записано, а не умолчано.** `_check_declared_shape` (allow-list
    текста CTE на ИСХОДНЫХ константах) стоит в `assert_granularity` ПЕРВЫМ, поэтому подмена
    константы упирается в него и до сверки ключа правилом `G1` дело не доходит. Доказано ровно то,
    что написано: возврат дефекта в текст CTE не проходит молча. Само правило `G1` для этой единицы
    доказано отдельно — тестами `..._is_proven_red_by_g1` (окно 103, REQ-2).
    """
    apply_symmetric(
        monkeypatch,
        "b9a-docs-placement",
        "\n    GROUP BY pt.Заявка, pt.Номенклатура, pt.Ссылка",
        "",
    )
    with pytest.raises(GranularityViolation, match=r"^G5 \[b9a-docs-placement\]: константа"):
        _gate(from_docs=True)


def test_returning_ka_to_the_docs_key_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-9: `КлючиАналитики` возвращены в ключ свёртки вычитаемого — дефект Ш9 в ветке docs.

    **Краснеет `G5`, а не `G1`, и это записано, а не умолчано.** `_check_declared_shape` (allow-list
    текста CTE на ИСХОДНЫХ константах) стоит в `assert_granularity` ПЕРВЫМ, поэтому подмена
    константы упирается в него и до сверки ключа правилом `G1` дело не доходит. Доказано ровно то,
    что написано: возврат дефекта в текст CTE не проходит молча. Само правило `G1` для этой единицы
    доказано отдельно — тестами `..._is_proven_red_by_g1` (окно 103, REQ-2).
    """
    apply_symmetric(
        monkeypatch,
        "b9a-docs-collected",
        "GROUP BY Заявка, Номенклатура, План",
        "GROUP BY Заявка, Номенклатура, КлючиАналитики, План",
    )
    with pytest.raises(GranularityViolation, match=r"^G5 \[b9a-docs-collected\]: константа"):
        _gate(from_docs=True)


def test_returning_ka_to_the_docs_join_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-10: `КлючиАналитики` возвращены в УСЛОВИЕ СОЕДИНЕНИЯ — свёртка и соединение разошлись."""
    apply_symmetric(
        monkeypatch,
        "b9a-docs-join",
        "sob.req = plc.req AND sob.nom = plc.nom AND sob.plan_ref = plc.plan_ref",
        "sob.req = plc.req AND sob.nom = plc.nom AND sob.ka = plc.ka "
        "AND sob.plan_ref = plc.plan_ref",
    )
    with pytest.raises(
        GranularityViolation, match=r"^G1 \[b9a-docs-collected\]: соединение идёт парами"
    ):
        _gate(from_docs=True)


def test_swapped_pairing_of_the_docs_join_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-11: перепутанная парность равенств — те же имена колонок, другой смысл."""
    apply_symmetric(
        monkeypatch,
        "b9a-docs-join",
        "sob.req = plc.req AND sob.nom = plc.nom AND sob.plan_ref = plc.plan_ref",
        "sob.req = plc.nom AND sob.nom = plc.req AND sob.plan_ref = plc.plan_ref",
    )
    with pytest.raises(
        GranularityViolation, match=r"^G1 \[b9a-docs-collected\]: соединение идёт парами"
    ):
        _gate(from_docs=True)


def test_docs_join_to_a_foreign_cte_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-12: соединение уведено на чужой CTE — «источник один» этого не отличает."""
    apply_symmetric(
        monkeypatch,
        "b9a-docs-join",
        "sob.req = plc.req AND sob.nom = plc.nom AND sob.plan_ref = plc.plan_ref",
        "sob.req = fdp.plan_ref AND sob.nom = fdp.period_field "
        "AND sob.plan_ref = fdp.plan_ref",
    )
    with pytest.raises(GranularityViolation, match=r"^G1 \[b9a-docs-collected\]: член присоединён к"):
        _gate(from_docs=True)


def test_dropping_the_docs_cutoff_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-13: отсечка `as_of` вырезана из населения — реестр источников велит ей быть."""
    apply_symmetric(
        monkeypatch,
        "b9a-docs-placement",
        "WHERE pt.AdmDeleted IS NULL{cut_plc}",
        "WHERE pt.AdmDeleted IS NULL",
    )
    with pytest.raises(GranularityViolation, match="G5"):
        _gate(from_docs=True, as_of=AS_OF)


def test_substituted_plan_type_value_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B9A-14: подменено ЗНАЧЕНИЕ связываемого параметра — текст CTE об этом молчит.

    `pl.ВидПлана <> ?` совпадает дословно при любом виде плана, поэтому смысл предиката задаётся
    значением, а оно живёт отдельно от SQL.
    """
    apply_symmetric(
        monkeypatch,
        "b9a-plan-type-param",
        bytes.fromhex("94150025904c71d711e42e75214c6b1d"),
        bytes.fromhex("94150025904c71d711e42e75214c6b1e"),
    )
    with pytest.raises(GranularityViolation, match="G5"):
        _gate(from_docs=True)


# --- Роль `population`: расширение грамматики обязано падать ----------------------------------------
#
# Гейт заявлен как гейт корректности расчёта, значит и его новое правило обязано доказать, что
# падает. Роль вводится ради того, чтобы население можно было объявить вообще; она не должна стать
# способом вывести присоединённый член из-под G1.

_POP_TERM = DeclaredTerm(
    unit="b9a-placement-netto",
    cte_alias="rzm",
    role="population",
    join_pairs=(),
    population_sources=(),
    group_key=("Заявка",),
    rationale="объявление для проверки самой роли",
)


def test_population_role_rejects_a_joined_cte() -> None:
    """Объявлено «население», а CTE присоединяется — отказ, а не проход."""
    sql = "WITH rzm AS (\n SELECT Заявка FROM t\n GROUP BY Заявка\n)\nSELECT * FROM pop\nJOIN rzm r ON r.Заявка = pop.Заявка"
    with pytest.raises(
        GranularityViolation,
        match=r"^G1 \[b9a-placement-netto\]: CTE 'rzm' объявлен населением",
    ):
        assert_granularity(sql, terms=(_POP_TERM,), as_of=None)


def test_population_role_rejects_two_reads() -> None:
    """Население читается дважды — гейт отказывает: проверен был бы один `FROM`, исполнялись бы оба."""
    sql = (
        "WITH rzm AS (\n SELECT Заявка FROM t\n GROUP BY Заявка\n)\n"
        "SELECT * FROM rzm a\nUNION ALL\nSELECT * FROM rzm b"
    )
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity(sql, terms=(_POP_TERM,), as_of=None)


def test_population_role_rejects_a_contradictory_declaration() -> None:
    """Роль `population` вместе с `join_pairs` — противоречивое объявление, а не «на всякий случай»."""
    with pytest.raises(ValueError, match="population"):
        DeclaredTerm(
            unit="x", cte_alias="rzm", role="population",
            join_pairs=(("req", "req"),), population_sources=("pop",),
            group_key=("Заявка",), rationale="…",
        )


def test_unknown_role_is_rejected() -> None:
    """Незнакомая роль роняет объявление: гейт fail-closed и в собственном реестре."""
    with pytest.raises(ValueError, match="неизвестная роль"):
        DeclaredTerm(
            unit="x", cte_alias="rzm", role="popluation",
            join_pairs=(), population_sources=(), group_key=("Заявка",), rationale="…",
        )


# --- Объявление членов: связь с реестром копий и объявленные пределы --------------------------------

def test_symmetry_verdict_is_recorded_as_data() -> None:
    """Вердикт «копия логики одна» записан ДАННЫМИ, а не только в комментарии.

    Все копии единиц B9a живут в ОДНОМ модуле (`plan_balances_src`) либо, для значений параметров,
    в `resolved_params`. Появится независимый пересчёт B9a — тест упадёт, и это правильно: вердикт
    перестанет быть верным, а мутация обязана будет стать симметричной.
    """
    text_units = (
        "b9a-placement-netto", "b9a-reg-join", "b9a-reg-outer",
        "b9a-docs-placement", "b9a-docs-collected", "b9a-docs-join", "b9a-docs-outer",
    )
    for unit in text_units:
        modules = {module for module, _ in LOGIC_COPIES[unit]}
        assert modules == {plan_balances_src}, (
            f"{unit}: копии разъехались по модулям {sorted(m.__name__ for m in modules)} — "
            "вердикт «копия логики одна» больше не действует"
        )
    for unit in ("b9a-plan-state-param", "b9a-org-zis-param", "b9a-org-silverlight-param",
                 "b9a-plan-type-param", "b9a-plan-date-property-param"):
        assert len(LOGIC_COPIES[unit]) == 1, (
            f"{unit}: у значения появилась вторая копия — мутация обязана стать симметричной"
        )


def test_binding_of_the_run_parameters() -> None:
    """Параметры прогона населения `plc` связываются в объявленном порядке.

    Гейт сверяет ЗНАЧЕНИЯ, но не ПОРЯДОК связывания (объявленный предел, принцип V). Значит порядок
    обязан проверяться здесь: сдвиг связывания меняет числа отчёта, не роняя прогон.
    """
    period = PeriodParams(
        date0=date(2018, 10, 1), date1=date(2026, 6, 1), date2=date(2026, 7, 1),
        date3=date(2026, 8, 1), today=date(2026, 9, 4),
        shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
    )
    sql = _sql(from_docs=True)
    params = plan_balances_src.b9a_params(period, from_docs=True)
    assert sql.count("?") == len(params), (
        "число `?` в тексте B9a разошлось с числом связываемых значений — порядок связывания "
        "молча сдвинулся бы, а это меняет числа отчёта, не роняя прогон"
    )
    # `fdp` связывает два первых значения, дальше — население `plc`.
    assert params[2] == period.shipping_end1, "в `pl.Дата > ?` связывается не граница периода"
    assert params[4] == period.today, "в `ДатаОкончанияОтгрузки >= DATEADD(day, -1, ?)` не ТД"

    # Предел объявлен и НАЗВАН — молчание читалось бы как «покрыто».
    term = next(t for t in DECLARED_TERMS_B9A_DOCS if t.unit == "b9a-docs-placement")
    for param in term.bound_params:
        if param.expected is RUN_PARAM:
            assert param.covered_by, f"{param.predicate}: предел объявлен, но не назван"


# --- Задача П1: G6 — allow-list ВНЕШНЕГО текста собранного запроса ----------------------------------
#
# До П1 гейт разбирал запрос ПО CTE, а всё вне CTE не сверялось ни с чем: внешние соединения,
# `WHERE`, выражения `SELECT` и литералы в них. Литерал в собранном тексте неотличим от кода, и
# проверка проходила мимо. Замеренная цена: фича 005 — +1 895 шт при зелёных гейте и обоих
# инвариантах; Ш9 — внешний запрос B9a целиком вне allow-list, мутанты `verify` по нему зелёные
# (`deferred` в обоих вердиктах Ш9).
#
# Каждая мутация ниже краснеет ИМЕННО `G6` — узкий `match=`. Это требование, а не стиль: находка
# ревью Ш9 состояла в том, что все мутации констант краснели на `G5`, и правило, ради которого
# тест писался, красным доказано не было.

_G6 = r"^G6 \[plan_balances_src \(B9a ОстатокПланов\)/(register|docs)\]: внешний текст запроса"


@pytest.mark.parametrize("from_docs", [False, True])
def test_added_predicate_in_an_outer_join_reddens_g6(
    monkeypatch: pytest.MonkeyPatch, from_docs: bool
) -> None:
    """M-П1-1: во внешнее соединение добавлен фильтр — членов он не касается, числа меняет.

    Это ровно тот класс, что дал +1 895 шт на фиче 005: предикат стоит ВНЕ CTE, поэтому ни один
    член его не видит, а тождество сумм не видит симметричную правку по построению.
    """
    unit = "b9a-docs-outer" if from_docs else "b9a-reg-outer"
    apply_symmetric(
        monkeypatch,
        unit,
        "LEFT JOIN fdp ON fdp.plan_ref =",
        "LEFT JOIN fdp ON fdp.period_field IS NOT NULL AND fdp.plan_ref =",
    )
    with pytest.raises(GranularityViolation, match=_G6):
        _gate(from_docs=from_docs)


def test_dropping_the_outer_join_to_fdp_reddens_g6(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-П1-2: соединение с `fdp` снято — `period` стал бы `NULL` у всех строк блока.

    Ни один член про это соединение не знает: `fdp` не объявлен членом (свёртки у него нет), а
    внешние соединения до G6 не сверялись. INV-9 поймал бы пустой период уже в захвате, но в отчёте
    `period` — часть ключа агрегации, и там пустое значение стало бы отдельной группой.
    """
    apply_symmetric(
        monkeypatch,
        "b9a-reg-outer",
        "\nLEFT JOIN fdp ON fdp.plan_ref = ob.plan_ref",
        "",
    )
    with pytest.raises(GranularityViolation, match=_G6):
        _gate()


def test_a_literal_substituted_for_a_bound_parameter_reddens_g6(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-П1-3: `?` заменён ЛИТЕРАЛОМ — предмет класса в чистом виде.

    Литерал в собранном тексте неотличим от кода: `pl.ВидПлана <> 0x94…` читается как обычный
    предикат. Значение при этом больше не приходит из `resolved_params`, то есть `G5-param`
    сверяет константу, которая ни на что не влияет, и остаётся зелёным.
    """
    apply_symmetric(
        monkeypatch,
        "b9a-reg-outer",
        "AND pl.ВидПлана <> ?",
        "AND pl.ВидПлана <> 0x94150025904c71d711e42e75214c6b1d",
    )
    with pytest.raises(GranularityViolation, match=_G6):
        _gate()


def test_a_changed_mass_expression_in_the_outer_select_reddens_g6(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-П1-4: подменено выражение массы во внешнем `SELECT` — числа меняет, члены молчат."""
    apply_symmetric(
        monkeypatch,
        "b9a-reg-outer",
        "CAST(ob.kol * nom.СредняяМасса AS numeric(38,3)) AS qty_mass",
        "CAST(ob.kol * nom.СредняяМасса * 2 AS numeric(38,3)) AS qty_mass",
    )
    with pytest.raises(GranularityViolation, match=_G6):
        _gate()


def test_the_zero_date_guard_of_fdp_is_inside_the_allow_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-П1-5: снятие фильтра нулевой даты 1С из CTE `fdp` краснеет на G6.

    `fdp` членом не объявлен — свёртки у него нет, и объявлять его членом было бы неправдой.
    Поэтому его текст держит именно allow-list внешнего запроса: до G6 выражение периода блока
    можно было переписать целиком, не тронув ни одного члена.
    """
    apply_symmetric(
        monkeypatch,
        "period-plan-date-attribute",
        "CASE WHEN tp.ЗначениеОснования_T >= {min_real_date}\n"
        "                THEN CAST(DATEADD(month, DATEDIFF(month, 0,"
        " tp.ЗначениеОснования_T), 0) AS date) END AS period_field",
        "CAST(DATEADD(month, DATEDIFF(month, 0, tp.ЗначениеОснования_T), 0) AS date)"
        " AS period_field",
    )
    with pytest.raises(GranularityViolation, match=_G6):
        _gate()
    with pytest.raises(GranularityViolation, match=_G6):
        _gate(from_docs=True)


# --- Задача П1: значения параметров ВНЕШНЕГО текста (G5-param) --------------------------------------

def test_substituted_plan_date_property_reddens_g5_param(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-П1-6: подменено значение `tp.СвойствоОснования = ?` — свойство «дата плана».

    До П1 эти два `?` CTE `fdp` не были объявлены НИ У ОДНОЙ ветки B9a: они живут во внешнем тексте,
    а `bound_params` были только у членов. Подмена свойства меняет `period` всего блока и текст не
    меняет вовсе.

    `match=` узкий и по правилу, и по имени копии: мутация обязана доказывать `G5-param`, а не
    соседнюю проверку.
    """
    apply_symmetric(
        monkeypatch,
        "b9a-plan-date-property-param",
        bytes.fromhex("a2d70cc47a4d832911ea0089fa36e184"),
        bytes.fromhex("a2d70cc47a4d832911ea0089fa36e185"),
    )
    with pytest.raises(
        GranularityViolation,
        match=r"^G5-param \[plan_balances_src \(B9a ОстатокПланов\)/register\]: значение",
    ):
        _gate()
    with pytest.raises(
        GranularityViolation,
        match=r"^G5-param \[plan_balances_src \(B9a ОстатокПланов\)/docs\]: значение",
    ):
        _gate(from_docs=True)


def test_every_bound_parameter_of_the_outer_text_is_declared() -> None:
    """У КАЖДОГО `?` внешнего текста есть объявление, и параметров прогона названо, чем покрыты.

    Правило fail-closed проверяет `DeclaredQuery.__post_init__`; здесь фиксируется РЕЗУЛЬТАТ — то,
    что пробел Ш9 (шесть необъявленных `?` у ветки регистра, два у ветки план-документов) закрыт, а
    не переехал.
    """
    for from_docs, expected in ((False, 6), (True, 2)):
        query = _query(from_docs=from_docs)
        assert isinstance(query.outer_shape, str)
        assert query.outer_shape.count("?") == expected
        assert len(query.bound_params) == expected
        for param in query.bound_params:
            if param.expected is RUN_PARAM:
                assert param.covered_by, f"{query.name}: {param.predicate} — предел не назван"
            else:
                assert param.constants, f"{query.name}: {param.predicate} — константы не названы"


# --- Задача П1: G1 доказан красным ИМЕННО им -------------------------------------------------------

def test_the_population_key_is_proven_red_by_g1(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ревью Ш9: все мутации констант краснели на `G5`, поэтому сверка ключа населения правилом
    `G1` красным НЕ была доказана.

    Причина в порядке: `_check_declared_shape` (G5 на исходных константах) стоит ПЕРВЫМ, и любая
    правка константы упирается в него. Чтобы доказать `G1`, мутация вносится ВМЕСТЕ с обновлением
    объявленной формы — тогда G5 проходит, и красный обязан прийти именно от `G1`.

    Это не ослабление гейта: `required_shape` подменяется в ТЕСТЕ, а не в объявлении. В проде
    обе проверки стоят на месте, и порядок ровно тот же.
    """
    old, new = "GROUP BY Заявка, Номенклатура, План", "GROUP BY Заявка, Номенклатура"
    apply_symmetric(monkeypatch, "b9a-placement-netto", old, new)

    term = DECLARED_TERMS_B9A_REG[0]
    assert term.unit == "b9a-placement-netto"
    assert isinstance(term.required_shape, str)
    patched = replace(term, required_shape=term.required_shape.replace(old, new))

    with pytest.raises(
        GranularityViolation,
        match=r"^G1 \[b9a-placement-netto\]: ключ свёртки населения",
    ):
        assert_granularity(_sql(), terms=(patched,), as_of=None)


def test_the_docs_population_key_is_proven_red_by_g1(monkeypatch: pytest.MonkeyPatch) -> None:
    """Сверка ключа свёртки НАСЕЛЕНИЯ ветки docs правилом `G1` — доказана красным (окно 103, REQ-2).

    Мутации `M-B9A-8` и `M-B9A-3` краснеют на `G5` (allow-list константы стоит первым), поэтому до
    окна 103 у этой единицы «красный есть» означало «красный не тот». Метод — тот же, что у
    `test_the_population_key_is_proven_red_by_g1`: мутация вносится ВМЕСТЕ с обновлением объявленной
    формы, `G5` проходит, и красный обязан прийти от `G1`. `required_shape` подменяется в ТЕСТЕ, а
    не в объявлении: в проде обе проверки стоят на месте и в том же порядке.
    """
    old = "GROUP BY pt.Заявка, pt.Номенклатура, pt.Ссылка"
    new = "GROUP BY pt.Заявка, pt.Номенклатура"
    apply_symmetric(monkeypatch, "b9a-docs-placement", old, new)

    term = next(t for t in DECLARED_TERMS_B9A_DOCS if t.unit == "b9a-docs-placement")
    assert isinstance(term.required_shape, str)
    patched = replace(term, required_shape=term.required_shape.replace(old, new))
    assert patched.required_shape != term.required_shape, (
        "объявленная форма не изменилась — G5 краснел бы первым, и G1 остался бы недоказан"
    )

    with pytest.raises(
        GranularityViolation,
        match=r"^G1 \[b9a-docs-placement\]: ключ свёртки населения",
    ):
        assert_granularity(_sql(from_docs=True), terms=(patched,), as_of=None)


def test_the_docs_collected_key_is_proven_red_by_g1(monkeypatch: pytest.MonkeyPatch) -> None:
    """Сверка ключа свёртки ЧЛЕНА ветки docs правилом `G1` — доказана красным (окно 103, REQ-2).

    Отдельно от населения: у члена `G1` задаёт три вопроса (сторона, парность, ключ), и красный от
    первых двух ничего не говорит о третьем. Мутация — возврат дефекта Ш9 (`КлючиАналитики` в ключ
    свёртки); условие соединения живёт во ВНЕШНЕМ тексте и не трогается, поэтому вопросы про
    сторону и парность проходят, и `match=` пришпиливает именно сверку ключа.
    """
    old = "GROUP BY Заявка, Номенклатура, План"
    new = "GROUP BY Заявка, Номенклатура, КлючиАналитики, План"
    apply_symmetric(monkeypatch, "b9a-docs-collected", old, new)

    term = next(t for t in DECLARED_TERMS_B9A_DOCS if t.unit == "b9a-docs-collected")
    assert isinstance(term.required_shape, str)
    patched = replace(term, required_shape=term.required_shape.replace(old, new))
    assert patched.required_shape != term.required_shape, (
        "объявленная форма не изменилась — G5 краснел бы первым, и G1 остался бы недоказан"
    )

    with pytest.raises(
        GranularityViolation, match=r"^G1 \[b9a-docs-collected\]: ключ свёртки "
    ):
        assert_granularity(_sql(from_docs=True), terms=(patched,), as_of=None)


# --- Задача П1: объявление внешней формы обязано быть fail-closed -----------------------------------

def test_a_copy_without_a_declared_outer_shape_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Копия без записи в `_QUERY_SHAPES` отвергается, а не проверяется нулём правил.

    Иначе добавленный завтра запрос молча остался бы вне allow-list — ровно так внешний текст B9a
    и просуществовал вне гейта всю задачу Ш9.
    """
    shapes = dict(_QUERY_SHAPES)
    shapes.pop("plan_balances_src (B9a ОстатокПланов)/register")
    monkeypatch.setattr(granularity_gate, "_QUERY_SHAPES", shapes)
    with pytest.raises(GranularityViolation, match=r"^G4: у копии .* не объявлена внешняя форма"):
        granularity_gate.copies_with_terms(None)


def test_the_productive_call_never_omits_the_outer_shape() -> None:
    """НИ ОДИН вызов `assert_granularity` в `src/**` не опускает `query` — G6 не выключить умолчанием.

    `assert_granularity(..., query=None)` существует ради тестов, проверяющих одно правило на
    синтетическом тексте. Умолчание — это ровно тот «молчаливый способ остаться вне allow-list»,
    против которого написан fail-closed `_QUERY_SHAPES`, только на уровне ВЫЗОВА (найдено гейтом
    `review` окна 101). Этим тестом держится решение оставить `query=None` умолчанием, поэтому он
    обязан покрывать ровно то, что обещает.

    **Прежняя редакция обещала больше, чем проверяла** (окно 103, REQ-3): она читала исходник
    ОДНОЙ функции `assert_granularity_all_copies` и ловила только `ast.Name`. Вызов через атрибут
    (`granularity_gate.assert_granularity(...)`) и вызов из ЛЮБОГО другого модуля `src/**` проходили
    мимо — то есть «продуктивный вызов всегда передаёт форму» было бы зелёным ровно до того дня,
    когда появился бы второй вызов. Теперь сканируется всё дерево `src/**/*.py`, обе формы вызова.

    Путь берётся от корня репозитория, а не от `cwd`: скан от текущего каталога был бы пуст при
    запуске `pytest` не из корня, и полнота вышла бы вакуумной.
    """
    import ast

    def _is_target(func: ast.expr) -> bool:
        # Обе формы вызова: по имени (`assert_granularity(...)`) и через атрибут модуля
        # (`granularity_gate.assert_granularity(...)`). Ловить только первую — это и есть обещание
        # шире проверки: вторая форма законна, встречается в проекте и прошла бы мимо.
        if isinstance(func, ast.Name):
            return func.id == "assert_granularity"
        return isinstance(func, ast.Attribute) and func.attr == "assert_granularity"

    src_root = _REPO / "src"
    scanned: list[pathlib.Path] = sorted(src_root.rglob("*.py"))
    assert scanned, f"скан не нашёл ни одного модуля в {src_root} — «полнота» теста вакуумна"

    calls: list[str] = []
    missing: list[str] = []
    for path in scanned:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not _is_target(node.func):
                continue
            where = f"{path.relative_to(_REPO).as_posix()}:{node.lineno}"
            calls.append(where)
            if not any(kw.arg == "query" for kw in node.keywords):
                missing.append(where)

    assert calls, (
        "в `src/**` не найдено НИ ОДНОГО вызова `assert_granularity` — скан ищет не то, и «G6 "
        "нельзя выключить умолчанием» доказано пустым множеством"
    )
    assert not missing, (
        f"вызовы {missing} не передают `query` — правило G6 выключено умолчанием, и внешний текст "
        "запроса снова вне allow-list. Передайте объявленную форму из `copies_with_terms()`"
    )


def test_an_undeclared_gap_must_name_what_covers_it() -> None:
    """Сентинел `OUTER_NOT_DECLARED` без `covered_by` — отказ, а не тихое выключение allow-list."""
    with pytest.raises(ValueError, match="ЧЕМ копия покрыта"):
        DeclaredQuery(name="x", outer_shape=OUTER_NOT_DECLARED)


def test_an_undeclared_gap_cannot_carry_declarations() -> None:
    """Пробел с параметрами — противоречивое объявление: сверять их не с чем."""
    with pytest.raises(ValueError, match="перечислены отсечки или"):
        DeclaredQuery(
            name="x",
            outer_shape=OUTER_NOT_DECLARED,
            covered_by="что-то",
            cut_slots=((None, ("z",)),),
        )


def test_a_cut_marker_without_a_description_is_rejected() -> None:
    """Маркер отсечки без описания подставить нечем — отказ на объявлении, а не в прогоне."""
    with pytest.raises(ValueError, match="маркеры отсечки в форме"):
        DeclaredQuery(name="x", outer_shape="SELECT 1 <CUT:1>")


def test_an_undeclared_placeholder_in_the_outer_shape_is_rejected() -> None:
    """`?` во внешней форме без объявленного значения — отказ (тот же fail-closed, что у члена)."""
    with pytest.raises(ValueError, match="связываемых параметров"):
        DeclaredQuery(name="x", outer_shape="SELECT 1 WHERE a = ?")


def test_all_declared_gaps_are_named_and_justified() -> None:
    """Каждый объявленный пробел allow-list называет, чем копия покрыта (принцип V).

    Пробелы B6 (фича 005) и B3 (Ш10) остаются — их закрытие в мандат П1 не входит. Но они обязаны
    быть ВИДИМЫ и обязаны сослаться на то, чем копия покрыта вместо allow-list. Молчание здесь
    читалось бы как «покрыто».
    """
    gaps = {
        name: query
        for name, query in _QUERY_SHAPES.items()
        if query.outer_shape is OUTER_NOT_DECLARED
    }
    assert gaps, "объявленных пробелов нет — обновите тест вместе с реестром"
    for name, query in gaps.items():
        # Порог длины — грубый прокси против отписки в два слова, а не мера качества: содержание
        # проверяет ревьюер. Задача порога — сделать «covered_by='—'» невозможным молча.
        assert len(query.covered_by) > 100, f"{name}: пробел объявлен, но не объяснён"
    assert not any(name.startswith("plan_balances_src") for name in gaps), (
        "B9a — предмет задачи П1: его внешний текст обязан быть объявлен, а не оставлен пробелом"
    )
