"""Мутационное зондирование блока B9b `ОстатокПланов` — окно 102.

## Что здесь доказывается

Блок читает снимок `РегистрыНакопления.ОстаткиПланов.Итоги@3999`. До окна 102 у него было три
дефекта, и все три — тихие:

1. **Свёртки не было ВОВСЕ** — форма (б) класса «нарушение гранулярности». Эталон
   (`Выборка.sql`, стр. 512-516) читает снимок подзапросом
   `SELECT План, Номенклатура, SUM(КоличествоШтКПоступлению) … GROUP BY План, Номенклатура`; порт
   соединялся с `.Итоги` напрямую. Ключом единственности снимка `(План, Номенклатура)` не является:
   замер 2026-09-05 даёт 373 845 таких ключей, из них 40 881 (10,9 %) лежат более чем одной строкой,
   максимум — **105** строк на ключе `План 0x83EE00155D04191011EC6259C8F9B81B` /
   `Номенклатура 0x83EE00155D04191011EC62586552F032`, сумма ресурса по нему **0**. После свёртки это
   одна строка со значением 0; до свёртки блок опубликовал бы 105 строк, и знакопеременные из них
   друг друга не гасили бы — отрицательные гибнут в фильтре `КоличествоШт > 0` в
   `transform/aggregate.py` ДО агрегации `#таб3` (тот же механизм, что нашла задача Ш9 в B9a).
2. **Копия не входила в `copies_with_terms()`** — fail-closed `G6`, введённый окном 101, до неё не
   дотягивался, и весь внешний текст запроса был вне allow-list.
3. **«Блок дал ноль» снаружи не отличалось от «блока нет»** — пустой B9b просто не добавлял строк.

## Δ на публикуемых числах СЕГОДНЯ — ноль, и это измерено

Население блока пусто, и причина установлена (Phase 0 окна 102, гипотеза **(б)** — мёртвая ветка
эталона): в `РегистрыНакопления.ОстаткиПланов.Итоги` **нет ни одной строки** по планам вида
«на склад 14» — ни в одном периоде, без фильтров по дате, организации и `AdmDeleted`
(0 строк, 0 планов, `MIN/MAX(Период) = NULL`, замер 2026-09-05). То же и у соседнего вида
«на склад 14 СЛ». Порт при этом верен: GUID вида разрешается так же, как в эталоне
(`Выборка.sql`, стр. 66-67 — точное наименование `на склад 14` →
`0x94150025904C71D711E42E75214C6B1D`), планов такого вида 3 134 и они живые
(`MAX(pl.Дата) = 2026-09-07`). Таблицы движений регистра в BI нет вовсе — реплицируется только
`.Итоги`, то есть эталонный запрос на этих данных дал бы ровно тот же ноль.

Отсюда и роль этого файла: постоянную защиту несут мутации, а не живой приёмочный случай — живого
случая для B9b сегодня не существует, и «зелёный» на данных не доказывал бы ничего.

## Симметрия (конституция, принцип X)

**Копия логики одна — модуль `plan_balances_src`; различие «симметричная / асимметричная»
неприменимо.** Второго читателя снимка в проекте нет, независимого пересчёта инварианта для B9b не
существует (`reconcile/balance_terms.py` — только B6). В реестре `LOGIC_COPIES` у единицы
`b9b-snapshot` тем не менее ДВЕ записи, и это не дублирование: текст CTE физически существует дважды
— как константа `_B9B_SNAPSHOT` (её сверяет G5 на константах) и как часть собранного `_B9B`
(его разбирают G1-G3). Конкатенация выполняется на импорте, поэтому подстановка только в константу
оставила бы исполняемый запрос чистым.

## Объявленные пределы покрытия (принцип V)

1. **Порядок связывания параметров** гейт не читает — он сверяет значения. Порядок проверяет
   `test_binding_of_the_run_parameters` ниже.
2. **Однозначность соединения с шапкой плана** (`JOIN Документы.План`) — свойство ДАННЫХ (`Ссылка`
   первичен), структурным гейтом не проверяется и проверяться не может.
3. **Противоречивость ветки `OR (pl.Организация = @орг2 AND ng.АналитическаяГруппа = @ЦепиС)`**
   (внешнее `ng.АналитическаяГруппа = @АналГр` уже стоит, поэтому ветка недостижима) — свойство
   ЭТАЛОНА, воспроизведённое портом дословно. Здесь оно зафиксировано, а не исправлено: правка
   разошлась бы с эталоном, и это отдельное решение владельца.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from src.config import onec_conventions, resolved_params
from src.extract.sources import fact_plan, plan_balances_src
from src.extract.sources.plan_balances_src import (
    DECLARED_BLOCKS,
    BlockCensus,
    PlanBalances,
    b9b_params,
    build_b9b_sql,
    fetch_plan_balances,
)
from src.models.run_metadata import PeriodParams
from src.reconcile import granularity_gate
from src.reconcile.granularity_gate import (
    DECLARED_TERMS_B9B,
    GranularityViolation,
    assert_granularity,
)
from src.reconcile.granularity_gate import _QUERY_SHAPES
from tests.support.mutations import apply_symmetric

AS_OF = datetime(2026, 9, 4, 9, 1, 43)
SHAPE_KEY = "plan_balances_src (B9b ОстатокПланов)"

PERIOD = PeriodParams(
    date0=date(2026, 1, 1), date1=date(2026, 6, 1), date2=date(2026, 9, 1),
    date3=date(2026, 12, 31), today=date(2026, 9, 4),
    shipping_end1=date(2026, 6, 1), shipping_end2=date(2026, 12, 31),
)


def _check(as_of: datetime | None = AS_OF) -> None:
    """Прогнать гейт по копии B9b ровно так, как это делает продуктивный путь."""
    assert_granularity(
        build_b9b_sql(as_of),
        terms=DECLARED_TERMS_B9B,
        as_of=as_of,
        query=_QUERY_SHAPES[SHAPE_KEY],
    )


def test_the_copy_passes_as_written() -> None:
    """Опора всех мутаций ниже: без подстановок копия зелёная — иначе красный ничего не значил бы."""
    _check()
    _check(None)


# --- Ключ свёртки доказан красным ИМЕННО правилом ключа ---------------------------------------------

def test_the_population_key_is_proven_red_by_g1(monkeypatch: pytest.MonkeyPatch) -> None:
    """Находка ревью Ш9: мутация константы упирается в `G5` (он стоит первым), и правило ключа
    остаётся недоказанным.

    Чтобы красный пришёл ИМЕННО от `G1`, мутация вносится вместе с обновлением объявленной формы —
    так поступил бы автор, меняющий ключ намеренно. `required_shape` подменяется В ТЕСТЕ, а не в
    объявлении: в проде обе проверки стоят на месте и в том же порядке.
    """
    old, new = "GROUP BY План, Номенклатура", "GROUP BY План"
    apply_symmetric(monkeypatch, "b9b-snapshot", old, new)

    term = DECLARED_TERMS_B9B[0]
    assert term.unit == "b9b-snapshot"
    assert isinstance(term.required_shape, str)
    patched = replace(term, required_shape=term.required_shape.replace(old, new))

    with pytest.raises(
        GranularityViolation, match=r"^G1 \[b9b-snapshot\]: ключ свёртки населения"
    ):
        assert_granularity(build_b9b_sql(None), terms=(patched,), as_of=None)


def test_a_wider_key_is_red_by_the_same_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ключ ШИРЕ ключа потребления — тот же дефект с другой стороны: строки остаются раздельными."""
    old, new = "GROUP BY План, Номенклатура", "GROUP BY План, Номенклатура, Период"
    apply_symmetric(monkeypatch, "b9b-snapshot", old, new)

    term = DECLARED_TERMS_B9B[0]
    assert isinstance(term.required_shape, str)
    patched = replace(term, required_shape=term.required_shape.replace(old, new))

    with pytest.raises(
        GranularityViolation, match=r"^G1 \[b9b-snapshot\]: ключ свёртки населения"
    ):
        assert_granularity(build_b9b_sql(None), terms=(patched,), as_of=None)


def test_the_rollup_removed_entirely_is_red(monkeypatch: pytest.MonkeyPatch) -> None:
    """`GROUP BY` снят из CTE снимка — обязан быть красным, а не зелёным.

    **Это НЕ «возврат к состоянию до окна 102»**, как говорила прежняя редакция докстринга: до 102
    отдельного CTE снимка не было вовсе, а мутация оставляет CTE на месте и убирает из него только
    свёртку. Разница не филологическая — она называет, что именно доказано красным: разбор требует
    РОВНО ОДИН `GROUP BY` в объявленном CTE, а не «прежняя форма запроса не вернулась».

    Объявленная форма подменяется вместе с текстом по той же причине, что и в проверке ключа выше:
    иначе красный приходит от `G5` (он стоит первым), и отсутствие свёртки правилом разбора
    доказано не будет.
    """
    old, new = "\n    GROUP BY План, Номенклатура\n", "\n"
    apply_symmetric(monkeypatch, "b9b-snapshot", old, new)

    term = DECLARED_TERMS_B9B[0]
    assert isinstance(term.required_shape, str)
    patched = replace(
        term, required_shape=term.required_shape.replace(" GROUP BY План, Номенклатура", ""),
    )
    with pytest.raises(
        GranularityViolation, match=r"^G4 \[b9b-snapshot\]: ожидался ровно один GROUP BY"
    ):
        assert_granularity(build_b9b_sql(None), terms=(patched,), as_of=None)


def test_the_population_cannot_become_a_joined_member(monkeypatch: pytest.MonkeyPatch) -> None:
    """Население, превращённое в присоединённый член, размножало бы строки — роль это запрещает."""
    apply_symmetric(
        monkeypatch, "b9b-outer",
        "FROM opn op\nJOIN",
        "FROM bigsoft5_bi_storage.dbo.[Документы.План] pl2\nJOIN opn op ON 1 = 1\nJOIN",
    )
    with pytest.raises(
        GranularityViolation, match=r"^G1 \[b9b-snapshot\]: CTE 'opn' объявлен населением"
    ):
        _check(None)


def test_the_resource_expression_is_under_allow_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """Подменённое выражение ресурса меняет числа и обязано краснеть на allow-list текста CTE."""
    apply_symmetric(
        monkeypatch, "b9b-snapshot",
        "SUM(КоличествоШтКПоступлению)", "SUM(КоличествоШтКПоступлению) * 2",
    )
    with pytest.raises(GranularityViolation, match=r"^G5 \[b9b-snapshot\]"):
        _check(None)


def test_an_added_predicate_inside_the_rollup_is_red(monkeypatch: pytest.MonkeyPatch) -> None:
    """Добавленный фильтр внутри свёртки — тот же класс: allow-list сверяет ВЕСЬ текст CTE."""
    apply_symmetric(
        monkeypatch, "b9b-snapshot",
        "WHERE Период = ? AND AdmDeleted IS NULL",
        "WHERE Период = ? AND AdmDeleted IS NULL AND КоличествоШтКПоступлению > 0",
    )
    with pytest.raises(GranularityViolation, match=r"^G5 \[b9b-snapshot\]"):
        _check(None)


def test_the_soft_delete_filter_inside_the_rollup_is_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Снятый `AdmDeleted IS NULL` внутри свёртки обязан краснеть.

    Место фильтра — именно внутри: после агрегации этой колонки не существует, и «перенести наружу»
    здесь не значит «оставить как было».
    """
    old, new = "WHERE Период = ? AND AdmDeleted IS NULL", "WHERE Период = ?"
    apply_symmetric(monkeypatch, "b9b-snapshot", old, new)

    term = DECLARED_TERMS_B9B[0]
    assert isinstance(term.required_shape, str)
    patched = replace(term, required_shape=term.required_shape.replace(old, new))
    with pytest.raises(
        GranularityViolation,
        match=r"^G5 \[b9b-snapshot\]: в CTE 'opn' отсутствует объявленный предикат",
    ):
        assert_granularity(build_b9b_sql(None), terms=(patched,), as_of=None)


# --- G6: внешний текст запроса под allow-list -------------------------------------------------------

def test_an_added_predicate_in_the_outer_where_is_red(monkeypatch: pytest.MonkeyPatch) -> None:
    apply_symmetric(
        monkeypatch, "b9b-outer",
        "WHERE pl.ДатаОкончанияОтгрузки >= ? AND pl.Номер > 10000",
        "WHERE pl.ДатаОкончанияОтгрузки >= ? AND pl.Номер > 20000",
    )
    with pytest.raises(
        GranularityViolation,
        match=r"^G6 \[plan_balances_src \(B9b ОстатокПланов\)\]: внешний текст запроса",
    ):
        _check(None)


def test_a_dropped_join_is_red(monkeypatch: pytest.MonkeyPatch) -> None:
    """Соединение с шапкой плана, ослабленное до `LEFT`, меняет население блока."""
    apply_symmetric(
        monkeypatch, "b9b-outer",
        "JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON",
        "LEFT JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON",
    )
    with pytest.raises(
        GranularityViolation,
        match=r"^G6 \[plan_balances_src \(B9b ОстатокПланов\)\]: внешний текст запроса",
    ):
        _check(None)


def test_a_literal_substituted_for_a_placeholder_is_red(monkeypatch: pytest.MonkeyPatch) -> None:
    """Литерал в собранном тексте неотличим от кода — ровно то, ради чего G6 и существует."""
    apply_symmetric(
        monkeypatch, "b9b-outer",
        "AND pl.ВидПлана = ? AND", "AND pl.ВидПлана = 0x94150025904C71D711E42E75214C6B1D AND",
    )
    with pytest.raises(
        GranularityViolation,
        match=r"^G6 \[plan_balances_src \(B9b ОстатокПланов\)\]: внешний текст запроса",
    ):
        _check(None)


def test_a_copy_without_a_declared_outer_shape_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Копия B9b без записи в `_QUERY_SHAPES` отвергается — так же, как копии B9a (окно 101).

    До окна 102 её здесь не было вовсе, и fail-closed молчал не потому, что копия покрыта, а потому,
    что до неё не доходил.
    """
    shapes = dict(_QUERY_SHAPES)
    shapes.pop(SHAPE_KEY)
    monkeypatch.setattr(granularity_gate, "_QUERY_SHAPES", shapes)
    with pytest.raises(GranularityViolation, match=r"^G4: у копии .* не объявлена внешняя форма"):
        granularity_gate.copies_with_terms(None)


def test_the_copy_is_actually_under_the_gate() -> None:
    """Копия B9b обязана быть В СПИСКЕ копий: без этого все проверки выше проверяли бы только себя."""
    assert SHAPE_KEY in granularity_gate.copies_with_terms(None)


# --- G5-param: значения связываемых параметров ------------------------------------------------------

def test_the_plan_type_value_is_red_by_its_own_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """Подмена значения краснеет правилом ПАРАМЕТРА и называет ИМЕННО свой предикат.

    Находка ревью Ш9: красный «где-то рядом» не доказывает, что проверено то самое. Поэтому `match=`
    включает текст предиката, а не только имя правила.
    """
    apply_symmetric(
        monkeypatch, "b9a-plan-type-param",
        resolved_params.PLAN_TYPE_WAREHOUSE_14, bytes.fromhex("00" * 16),
    )
    with pytest.raises(
        GranularityViolation,
        match=(
            r"^G5-param \[plan_balances_src \(B9b ОстатокПланов\)\]: значение, связываемое с "
            r"'pl\.ВидПлана = \?'"
        ),
    ):
        _check(None)


def test_the_analytic_group_value_is_red_by_its_own_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    apply_symmetric(
        monkeypatch, "b9b-analytic-group-param",
        resolved_params.ANALYTIC_GROUP_CHAINS, bytes.fromhex("11" * 16),
    )
    with pytest.raises(
        GranularityViolation,
        match=(
            r"^G5-param \[plan_balances_src \(B9b ОстатокПланов\)\]: значение, связываемое с "
            r"'ng\.АналитическаяГруппа = \? — внешняя аналитическая группа"
        ),
    ):
        _check(None)


def test_the_silver_chains_value_is_red_by_its_own_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """Соседний параметр той же колонки — отдельное объявление и отдельный красный."""
    apply_symmetric(
        monkeypatch, "b9b-silver-chains-param",
        resolved_params.ANALYTIC_GROUP_SILVER_CHAINS, bytes.fromhex("22" * 16),
    )
    with pytest.raises(
        GranularityViolation,
        match=(
            r"^G5-param \[plan_balances_src \(B9b ОстатокПланов\)\]: значение, связываемое с "
            r"'ng\.АналитическаяГруппа = \? — ветка второй организации"
        ),
    ):
        _check(None)


def test_the_snapshot_sentinel_is_red_by_the_terms_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """`Период = ?` живёт ВНУТРИ свёртки, поэтому его значение объявлено у члена, а не у запроса.

    Подмена сентинеля увела бы блок на другой срез итогов, а текст запроса не изменился бы ни на
    символ: `?` совпадает дословно при любом значении.
    """
    apply_symmetric(
        monkeypatch, "b9b-sentinel-param", onec_conventions.SENTINEL_PERIOD_SQL, "2026-01-01"
    )
    with pytest.raises(
        GranularityViolation,
        match=r"^G5-param \[b9b-snapshot\]: значение, связываемое с 'Период = \?",
    ):
        _check(None)


# --- Порядок связывания (объявленный предел гейта) --------------------------------------------------

def test_binding_of_the_run_parameters() -> None:
    """Гейт сверяет ЗНАЧЕНИЯ, но не ПОРЯДОК связывания — порядок проверяется здесь.

    Первый `?` принадлежит свёртке (`Период = ?` внутри CTE `opn`), остальные шесть — внешнему
    запросу. Перестановка любых двух не меняет текста и гейтом не видна.
    """
    assert build_b9b_sql(AS_OF).count("?") == 7
    assert b9b_params(PERIOD) == (
        onec_conventions.SENTINEL_PERIOD_SQL,
        PERIOD.today,
        resolved_params.PLAN_TYPE_WAREHOUSE_14,
        resolved_params.ANALYTIC_GROUP_CHAINS,
        resolved_params.ORG_ZOLOTO_I_STIL,
        resolved_params.ORG_SILVERLIGHT,
        resolved_params.ANALYTIC_GROUP_SILVER_CHAINS,
    )
    assert len(b9b_params(PERIOD)) == build_b9b_sql(AS_OF).count("?")


# --- Наблюдаемость: «блок дал ноль» отличимо от «блока нет» -----------------------------------------

def _fake_row() -> SimpleNamespace:
    return SimpleNamespace(
        qty_pcs=Decimal(1), qty_mass=Decimal(2), contract_type_ref=None, analytic_group_ref=None,
        nomenclature_ref=b"\x01", period=None, request_ref=None, plan_ref=None,
        auto_placement=None, auto_reservation=None, cw_ref=None, actuality_date=None,
    )


def _patch_fetch(monkeypatch: pytest.MonkeyPatch, *, b9a: int, b9b: int) -> None:
    """Подменить обращение к БД: сколько строк отдаёт каждый блок, задаёт тест.

    Окно 131 (В1): `fetch_plan_balances` исполняет guard уникальности `fdp` ДО запроса
    (`assert_fdp_unique_per_plan` ходит через `fetch_all` модуля `fact_plan`) — мокаем и его:
    «дублей нет». Тесты переписи — про B9a/B9b, не про guard (guard покрыт `test_fdp_guard.py`).
    """

    def fake_fetch_all(_conn: Any, sql: str, _params: Any = None) -> list[SimpleNamespace]:
        count = b9b if "WITH opn AS" in sql else b9a
        return [_fake_row() for _ in range(count)]

    def fake_guard_fetch_all(_conn: Any, sql: str, _params: Any = None) -> list[SimpleNamespace]:
        assert "HAVING COUNT(*) > 1" in sql, "guard-запрос узнаётся по хвосту дедупликации"
        return []

    monkeypatch.setattr(plan_balances_src, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(fact_plan, "fetch_all", fake_guard_fetch_all)


def test_an_empty_b9b_is_named_in_the_census(monkeypatch: pytest.MonkeyPatch) -> None:
    """Пустой B9b обязан быть НАЗВАН, а не молча отсутствовать: строк он не даёт вовсе."""
    _patch_fetch(monkeypatch, b9a=3, b9b=0)
    result = fetch_plan_balances(object(), PERIOD, AS_OF)

    assert isinstance(result, PlanBalances)
    assert len(result.rows) == 3
    assert tuple(c.block for c in result.census) == DECLARED_BLOCKS
    assert {c.block: c.empty for c in result.census} == {"B9a": False, "B9b": True}
    assert {c.block: c.rows for c in result.census} == {"B9a": 3, "B9b": 0}


def test_a_non_empty_b9b_is_named_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """Обратная сторона: признак обязан различать ноль и не-ноль, а не быть константой."""
    _patch_fetch(monkeypatch, b9a=0, b9b=2)
    result = fetch_plan_balances(object(), PERIOD, AS_OF)
    assert {c.block: c.empty for c in result.census} == {"B9a": True, "B9b": False}


def test_a_census_that_forgets_a_block_is_rejected() -> None:
    """Мутация, которая валит наблюдаемость: блок выпал из переписи.

    Без этой проверки «наблюдаемость» можно было бы снять одной строкой, и снаружи всё выглядело бы
    по-прежнему — ровно то состояние, из которого окно 102 и начинало.
    """
    with pytest.raises(ValueError, match=r"перепись назвала блоки"):
        PlanBalances(rows=[], census=(BlockCensus("B9a", 0),))
