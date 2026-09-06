"""Мутационное зондирование блока B3 `ЗаяУтв` — задача Ш10.

## Что здесь доказывается

Правка Ш10 сняла нарушение гранулярности формы (в): CTE резерва сворачивался по ключу УЖЕ ключа
соединения, и `LEFT JOIN rez` физически размножал строку населения, из-за чего нетто-ветка
`заявка − коррект`, от резерва не зависящая вовсе, публиковалась умноженной на число документов
резервирования. Замер на живом BI (2026-09-03): заявка ЗС00377286 — состав документа 70 шт /
152,490 г, отчёт давал 79 шт / 171,760 г, то есть БОЛЬШЕ документа-источника; по срезу блока
−12 шт / −23,71 г после правки.

Приёмочный случай живой и потому смертный (`tests/integration/test_zaya_utv_fanout.py` даёт громкий
skip, когда он вырождается). **Постоянную защиту несут мутации в этом файле**: они не зависят от
содержимого BI.

## Симметрия (конституция 1.7.0, принцип X)

**Копия одна, различие неприменимо.** Логика сопоставления резерва с заявкой в B3 существует в
единственном экземпляре — `requests_src._REZ` / `_REZ_JOIN`. Единственный другой читатель
`Документы.РезервированиеТоваровСоСклада.Товары` — `src/extract/reservations.py`, и это другая
единица: `SELECT DISTINCT (Заявка, Номенклатура)` для булева признака `has_reservation`, без
количеств и без `КонтрагентСклад`, в конвейере US2 `RequestLine`. Независимого пересчёта инварианта
для B3 не существует (`reconcile/balance_terms.py` — только B6). При одной копии «симметричная» и
«асимметричная» мутации совпадают, и вердикт «копия одна» законен — так вышло у 50 из 57 мутаций
этапа 2.5. Мутации всё равно вносятся через `apply_symmetric`: оснастка проверяет, что подстановка
ФАКТИЧЕСКИ применилась (`MutationNotApplied`), — без этого «зелёный» прогон не доказывал бы ничего.

## Объявленный предел покрытия (принцип V)

Структурный гейт читает **текст CTE и условие соединения**. Форму выражения нетто
(`CASE` снаружи `SUM`, а не внутри) он не проверяет и проверять не должен: это не ключ, а
арифметика. Поэтому мутация возврата прежней формы краснеет не гейтом, а
`test_netto_branch_lives_outside_the_aggregate` — отдельным утверждением о тексте `_B3`. Молчание
здесь не означало бы «покрыто», поэтому предел записан.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from src.extract.sources import requests_src
from src.reconcile.granularity_gate import (
    DECLARED_TERMS_B3,
    RUN_PARAM,
    GranularityViolation,
    assert_granularity,
)
from tests.support.mutations import LOGIC_COPIES, apply_symmetric


def _sql() -> str:
    return requests_src.build_zaya_utv_sql(None)


def _gate() -> None:
    assert_granularity(_sql(), terms=DECLARED_TERMS_B3, as_of=None)


# --- M-B3-0: baseline -------------------------------------------------------------------------------

def test_baseline_gate_is_green() -> None:
    """Без мутаций гейт проходит — иначе «падает всегда» выглядело бы как успех."""
    _gate()


def test_the_defect_is_gone_from_the_group_key() -> None:
    """Ключ свёртки CTE резерва больше не содержит ссылку на документ резервирования.

    Это предмет задачи, а не деталь: `rt.Ссылка` наружу не проецировалась вовсе и работала
    исключительно как источник размножения строки населения.
    """
    assert "GROUP BY rt.Заявка, rt.Номенклатура, rh.КонтрагентСклад" in requests_src._REZ
    assert "rt.Ссылка AS res_doc" not in requests_src._REZ


def _assert_case_outside_aggregate(sql: str) -> None:
    """Форма проверки, общая для позитивного теста и мутации M-B3-2 — не звонить тест из теста.

    Вынесена отдельной функцией (should_fix 4 ревью Ш10): раньше мутационный тест вызывал ДРУГОЙ
    тест напрямую и ловил его `AssertionError` — приём работал, но `pytest.raises(AssertionError)`
    без `match` поймал бы и падение не того `assert`, а связь «тест вызывает тест» рвётся при `-k`
    и переименовании функции.
    """
    for column in ("rqty", "rmass"):
        assert f"CASE WHEN z.Авторезервирование = 0x01 THEN SUM(rez.{column})" in sql, (
            f"нетто-ветка {column} снова под агрегатом — размножение вернётся при любом "
            "расширении ключа свёртки CTE"
        )
    assert "SUM(CASE WHEN z.Авторезервирование" not in sql, (
        "нетто-ветка снова под агрегатом — размножение вернётся при любом расширении ключа "
        "свёртки CTE"
    )


def test_netto_branch_lives_outside_the_aggregate() -> None:
    """Нетто-ветка — скаляр группы, а не слагаемое под `SUM`.

    `z.Авторезервирование`, `zaya.zqty/zmass`, `kor.kqty/kmass` стоят во внешнем `GROUP BY`, значит
    внутри группы это константы, и `CASE` обязан быть СНАРУЖИ агрегата. Тогда независимость
    нетто-ветки от числа совпавших строк резерва — свойство выражения, а не следствие ключа CTE:
    следующее расширение ключа не вернёт дефект молча.
    """
    _assert_case_outside_aggregate(_sql())


# --- Мутации: возврат дефекта и его соседей ---------------------------------------------------------

def test_returning_the_document_to_the_group_key_reddens_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-B3-1: `rt.Ссылка` возвращена в ключ свёртки — ровно исходный дефект Ш10.

    **Краснеет `G5`, а не `G1`, и это не оговорка.** `_check_declared_shape` (allow-list текста CTE
    на ИСХОДНЫХ константах) стоит в `assert_granularity` ПЕРВЫМ, поэтому подмена константы упирается
    в него и до сверки ключа правилом `G1` дело не доходит. Здесь доказано ровно то, что написано:
    возврат дефекта в текст CTE не проходит молча. Само правило `G1` для этой единицы доказано
    отдельно — `test_the_zaya_reserve_key_is_proven_red_by_g1` ниже (окно 103, REQ-2).
    """
    apply_symmetric(
        monkeypatch,
        "zaya-reserve-match",
        "GROUP BY rt.Заявка, rt.Номенклатура, rh.КонтрагентСклад",
        "GROUP BY rt.Заявка, rt.Номенклатура, rt.Ссылка, rh.КонтрагентСклад",
    )
    with pytest.raises(GranularityViolation, match=r"^G5 \[zaya-reserve-match\]: константа"):
        _gate()


def test_returning_the_case_into_the_aggregate_reddens_the_form_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-B3-2: `CASE` возвращён внутрь `SUM` — форма, при которой дефект воспроизводится."""
    apply_symmetric(
        monkeypatch,
        "zaya-netto-branch",
        "CAST(CASE WHEN z.Авторезервирование = 0x01 THEN SUM(rez.rqty)",
        "CAST(SUM(CASE WHEN z.Авторезервирование = 0x01 THEN rez.rqty",
    )
    with pytest.raises(AssertionError, match="снова под агрегатом"):
        _assert_case_outside_aggregate(_sql())


def test_unposted_reserve_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B3-3: подменён фильтр проведённости — гейт сравнивает текст CTE целиком."""
    apply_symmetric(
        monkeypatch, "zaya-reserve-match", "rh.Проведен = 0x01", "rh.Проведен = 0x00"
    )
    with pytest.raises(GranularityViolation, match="G5"):
        _gate()


def test_added_predicate_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B3-4: ДОБАВЛЕННЫЙ предикат — класс, который не ловит «объявленный предикат на месте».

    Проверка наличия объявленных предикатов ничего не говорит о добавленных, поэтому allow-list
    сравнивает текст CTE ЦЕЛИКОМ (та же находка, что на фиче 005).
    """
    apply_symmetric(
        monkeypatch,
        "zaya-reserve-match",
        "WHERE rt.AdmDeleted IS NULL",
        "WHERE rt.AdmDeleted IS NULL AND rt.КоличествоШт > 1",
    )
    with pytest.raises(GranularityViolation, match="G5"):
        _gate()


def test_swapped_pairing_of_the_join_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B3-5: перепутанная парность равенств — те же имена колонок, другой смысл."""
    apply_symmetric(
        monkeypatch,
        "zaya-reserve-join",
        "rez.req = zaya.req AND rez.nom = zaya.nom",
        "rez.req = zaya.nom AND rez.nom = zaya.req",
    )
    with pytest.raises(
        GranularityViolation, match=r"^G1 \[zaya-reserve-match\]: соединение идёт парами"
    ):
        _gate()


def test_join_to_a_foreign_cte_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B3-6: соединение уведено на чужой CTE — «источник один» этого не отличает."""
    apply_symmetric(
        monkeypatch,
        "zaya-reserve-join",
        "rez.req = zaya.req AND rez.nom = zaya.nom",
        "rez.req = kor.req AND rez.nom = kor.nom",
    )
    with pytest.raises(GranularityViolation, match=r"^G1 \[zaya-reserve-match\]: член присоединён к"):
        _gate()


def test_the_zaya_reserve_key_is_proven_red_by_g1(monkeypatch: pytest.MonkeyPatch) -> None:
    """Сверка ключа свёртки члена B3 правилом `G1` — доказана красным (окно 103, REQ-2).

    До окна 103 все мутации ключа этой единицы краснели на `G5`: allow-list исходной константы стоит
    первым, и `G1` до ключа не добирался. «Красный есть» означало «красный не тот» — ровно тот
    дефект, который ревью Ш9 нашло у `b9a-placement-netto`.

    Метод тот же, что у `test_the_population_key_is_proven_red_by_g1`: мутация вносится ВМЕСТЕ с
    обновлением объявленной формы, тогда `G5` проходит и красный обязан прийти от `G1`. Это не
    ослабление гейта — `required_shape` подменяется в ТЕСТЕ, а не в объявлении; в проде обе
    проверки стоят на месте и в том же порядке.

    Мутация — исходный дефект Ш10: `rt.Ссылка` возвращена в ключ свёртки. Условие соединения живёт
    во ВНЕШНЕМ тексте и не трогается, поэтому вопросы `G1` про сторону и парность проходят, и
    красный приходит именно от сверки ключа. `match=` узкий: у `G1` пять разных сообщений, и без
    него соседнее правило зачлось бы за целевое.
    """
    old = "GROUP BY rt.Заявка, rt.Номенклатура, rh.КонтрагентСклад"
    new = "GROUP BY rt.Заявка, rt.Номенклатура, rt.Ссылка, rh.КонтрагентСклад"
    apply_symmetric(monkeypatch, "zaya-reserve-match", old, new)

    term = next(t for t in DECLARED_TERMS_B3 if t.unit == "zaya-reserve-match")
    assert isinstance(term.required_shape, str)
    patched = replace(term, required_shape=term.required_shape.replace(old, new))
    assert patched.required_shape != term.required_shape, (
        "объявленная форма не изменилась — G5 краснел бы первым, и G1 остался бы недоказан"
    )

    with pytest.raises(
        GranularityViolation, match=r"^G1 \[zaya-reserve-match\]: ключ свёртки "
    ):
        assert_granularity(_sql(), terms=(patched,), as_of=None)


def test_dropping_the_cutoff_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-B3-7: отсечка `as_of` вырезана — реестр источников велит ей быть.

    Отсечка ложится на ДВЕ таблицы CTE, поэтому её точный текст зависит от алиасов
    (`DeclaredTerm.cutoff_aliases`). Мутация проверяет, что объявление алиасов не декоративно.
    """
    from datetime import datetime

    as_of = datetime(2026, 9, 3, 8, 0, 0)
    apply_symmetric(
        monkeypatch, "zaya-reserve-match", "WHERE rt.AdmDeleted IS NULL{cut_rez}",
        "WHERE rt.AdmDeleted IS NULL",
    )
    with pytest.raises(GranularityViolation, match="G5"):
        assert_granularity(
            requests_src.build_zaya_utv_sql(as_of), terms=DECLARED_TERMS_B3, as_of=as_of
        )


# --- Объявление члена: связь с реестром копий и объявленный предел ----------------------------------

def test_declared_unit_is_registered_with_exactly_one_copy() -> None:
    """Вердикт симметрии записан ДАННЫМИ, а не только в комментарии.

    Если у единицы появится вторая копия, тест упадёт — и это правильно: вердикт «копия одна»
    перестанет быть верным, и мутацию нужно будет объявить симметричной.
    """
    for unit in ("zaya-reserve-match", "zaya-reserve-join", "zaya-netto-branch"):
        copies = LOGIC_COPIES[unit]
        assert len(copies) == 1, (
            f"{unit}: копий стало {len(copies)} — вердикт «копия одна, различие неприменимо» "
            "больше не действует, мутация обязана стать симметричной"
        )
        assert copies[0][0] is requests_src


def test_binding_of_the_run_parameter() -> None:
    """`rh.Дата > ?` связывается с `PeriodParams.date0` — и это объявленный предел гейта.

    Гейт сверяет ЗНАЧЕНИЯ связываемых параметров с константами модулей. У этого `?` константы нет:
    границу периода задаёт оператор ключом CLI. Предел объявлен сентинелом `RUN_PARAM`, а сам
    порядок связывания проверяется здесь — иначе «параметр прогона» было бы способом молча
    вывести значение из-под любой проверки.
    """
    from datetime import date

    from src.models.run_metadata import PeriodParams

    term = next(t for t in DECLARED_TERMS_B3 if t.unit == "zaya-reserve-match")
    param = next(p for p in term.bound_params if p.predicate == "rh.Дата > ?")
    assert param.expected is RUN_PARAM
    assert param.covered_by, "предел объявлен, но не назван"

    period = PeriodParams(
        date0=date(2018, 10, 1), date1=date(2026, 6, 1), date2=date(2026, 7, 1),
        date3=date(2026, 8, 1), today=date(2026, 9, 3),
        shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
    )
    sql = requests_src.build_zaya_utv_sql(None)
    params = requests_src.zaya_utv_params(period)
    assert sql.count("?") == len(params), (
        "число `?` в тексте B3 разошлось с числом связываемых значений — порядок связывания "
        "молча сдвинулся бы, а это меняет числа отчёта, не роняя прогон"
    )
    # Позиция `?` резерва: после параметров `kor` (7) и `zaya` (5) — см. `zaya_utv_params`.
    assert params[12] == period.date0, (
        "в `rh.Дата > ?` связывается не `date0` — граница периода резерва сдвинута"
    )
