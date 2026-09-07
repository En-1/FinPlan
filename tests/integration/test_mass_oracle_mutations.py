"""Оракул массы B1: эталонный пример, симметричная мутация «масса ×2» и граница тавтологии.

Окно 105, предмет 1 (`REQ-1`, `REQ-2`).

**Почему на живой БД.** Оракул сверяет нашу вычисленную массу с массой, которую 1С хранит сама
(`Документы.План.Товары.Количество`). Подделать это на фикстурах нельзя: тогда обе стороны сверки
писал бы один и тот же тест, то есть проверялась бы согласованность двух литералов, а не
независимость двух источников. Ровно тем и была прежняя «защита» массы — структурный гейт сверяет
ТЕКСТ запроса, и `* 2` он ловит как изменение символов, а не как удвоение величины.

**Почему `data_dependent`.** Допуск оракула (5 %) обоснован измеренным разбросом живых данных, а не
свойством кода: худший наблюдённый месяц дал 1,71 %. Тест сработает по качеству данных, если разброс
уедет, — значит он живёт в наборе данных, а не в наборе кода (`docs/process/testing-baseline.md`).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from src.config.settings import load_as_of_thresholds
from src.db.freshness import decide_as_of, snapshot
from src.extract.sources import balances_src, fact_plan, plan_balances_src
from src.extract.sources.fact_plan import fetch_fact_plan
from src.models.errors import InvariantError
from src.models.run_metadata import PeriodParams
from src.reconcile import mass_oracle
from src.reconcile.mass_oracle import MASS_TOLERANCE, assert_mass, check_mass
from tests.support.mutations import LOGIC_COPIES, apply_symmetric

pytestmark = pytest.mark.data_dependent

PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 5, 1), date2=date(2026, 6, 1), date3=date(2026, 7, 1),
    today=date(2026, 7, 24), shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
)

#: Узкий `match=` — именно правило оракула, а не соседнее. Без него «красный» мог бы прийти от `G6`
#: (allow-list текста), и мутация доказывала бы изменение символов вместо изменения величины.
_MASS = r"^MASS-1: масса штучных строк B1 не подтверждается"

# --- Эталонный числовой пример --------------------------------------------------------------------
#
# Выписан ВРУЧНУЮ до написания оракула (2026-09-07). Без него «оракул» неотличим от второй копии той
# же формулы: сравнивались бы два вычисления, а не вычисление и известное число.
#
#   План № 60184 от 14.05.2026, номенклатура код `298785` (артикул Т740021204),
#   размер 0x8b3b0015176c443711dd83be29f9f7f2:
#       КоличествоШт                       = 10
#       AVG(СредняяМасса) по размерному ряду = 2,05 г
#       ожидаемая масса (10 × 2,05)         = 20,50 г   ← посчитано вручную
#       Документы.План.Товары.Количество    = 20,50 г   ← масса, которую хранит 1С
#       Номенклатура.СредняяМасса           = 2,04 г    ← ОТКАТ, в этой строке не применяется
#
# Последняя строка важна отдельно: она показывает, что путь идёт через размерный ряд, а не через
# откат на карточку, — иначе пример не отличал бы два уровня формулы друг от друга.
_REF_PLAN_NO = 60184
_REF_NOM_CODE = "298785"
_REF_PCS = Decimal("10")
_REF_AVG_MASS_BY_SIZE = Decimal("2.05")
_REF_MASS_BY_HAND = Decimal("20.50")

_REF_SQL = """
WITH ri AS (
    SELECT Ссылка AS nom, Размер AS sz, AVG(СредняяМасса) AS avgmass
    FROM bigsoft5_bi_storage.dbo.[Справочники.Номенклатура_РазмерыИзделия]
    WHERE СредняяМасса > 0 AND AdmDeleted IS NULL
    GROUP BY Ссылка, Размер
)
SELECT CAST(pt.КоличествоШт AS numeric(38,3)) AS pcs,
       CAST(ri.avgmass AS numeric(38,3)) AS avgmass_size,
       CAST(nom.СредняяМасса AS numeric(38,3)) AS avgmass_card,
       CAST(pt.Количество AS numeric(38,3)) AS stored_mass
FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt
JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = pt.Ссылка
JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = pt.Номенклатура
LEFT JOIN ri ON ri.nom = pt.Номенклатура AND ri.sz = pt.Размер
WHERE pl.Номер = ? AND nom.Код = ? AND pt.AdmDeleted IS NULL
"""


@pytest.fixture(scope="module")
def as_of(conn) -> datetime:  # type: ignore[no-untyped-def]
    decision = decide_as_of(snapshot(conn), "strict", load_as_of_thresholds())
    assert decision.as_of is not None
    return decision.as_of


@pytest.fixture(scope="module")
def b1_rows(conn, as_of):  # type: ignore[no-untyped-def]
    """Строки B1 без мутаций — читаются ОДИН раз на модуль (одно население, один `as_of`)."""
    return fetch_fact_plan(conn, PERIOD, as_of)


# --- Эталон ---------------------------------------------------------------------------------------

def test_reference_key_matches_the_hand_written_mass(conn) -> None:  # type: ignore[no-untyped-def]
    """Ключ с известными КоличествоШт и СредняяМасса даёт массу, выписанную вручную.

    Это фундамент оракула: он показывает, что `Документы.План.Товары.Количество` — не наша величина,
    а величина 1С, и что на известном ключе они совпадают до последнего разряда. Пока такого примера
    нет, «оракул» неотличим от второй копии формулы.
    """
    from src.db.connection import fetch_all

    rows = fetch_all(conn, _REF_SQL, (_REF_PLAN_NO, _REF_NOM_CODE))
    assert len(rows) == 1, (
        f"эталонный ключ (план {_REF_PLAN_NO}, номенклатура {_REF_NOM_CODE}) дал {len(rows)} строк "
        "вместо одной — ключ перестал быть единственным носителем примера, выберите новый и "
        "пересчитайте массу ВРУЧНУЮ, а не подгоняйте константу"
    )
    row = rows[0]
    assert Decimal(row.pcs) == _REF_PCS, f"КоличествоШт эталонного ключа стало {row.pcs}"
    assert Decimal(row.avgmass_size) == _REF_AVG_MASS_BY_SIZE, (
        f"средняя масса размерного ряда стала {row.avgmass_size} вместо {_REF_AVG_MASS_BY_SIZE}"
    )
    assert Decimal(row.avgmass_card) != _REF_AVG_MASS_BY_SIZE, (
        "масса карточки совпала с массой размерного ряда — пример перестал различать уровень "
        "формулы и его откат"
    )
    assert _REF_PCS * _REF_AVG_MASS_BY_SIZE == _REF_MASS_BY_HAND, (
        "арифметика примера сломана в самом тесте"
    )
    assert Decimal(row.stored_mass) == _REF_MASS_BY_HAND, (
        f"1С хранит {row.stored_mass} г, а вручную посчитано {_REF_MASS_BY_HAND} г — независимость "
        "двух сторон оракула на эталонном ключе больше не подтверждается"
    )


# --- Baseline -------------------------------------------------------------------------------------

def test_oracle_holds_without_mutation(conn, as_of, b1_rows) -> None:  # type: ignore[no-untyped-def]
    """Без мутаций оракул проходит — иначе «краснеет на мутации» не доказывает ничего."""
    result = check_mass(conn, b1_rows, PERIOD, as_of)
    assert result.checked, (
        "оракул не выполнялся: штучных строк населения B1 нет. Это не успех — при пустом населении "
        "мутационные тесты ниже зелены по отсутствию данных, а не по корректности"
    )
    assert not result.is_violation, (
        f"наша масса {result.computed_mass} г против {result.stored_mass} г у 1С на {result.lines} "
        f"строках, отклонение {result.deviation * 100:.3f} % при допуске {MASS_TOLERANCE * 100:.1f} %"
    )


# --- REQ-1: симметричная мутация «масса ×2» --------------------------------------------------------

def test_qty_mass_unit_declares_all_six_copies() -> None:
    """Полнота объявления: шесть мест вывода `qty_mass`, а не пять и не одно.

    Замер, а не оценка (разведка на `9201bdd`). Неполное объявление — дефект того же класса, что и
    незащищённая масса: симметричная мутация не тронула бы забытую копию, и гейт остался бы зелёным.
    """
    copies = LOGIC_COPIES["qty-mass-product"]
    assert len(copies) == 6, f"объявлено {len(copies)} копий вывода массы вместо шести"
    assert {(m.__name__.rsplit(".", 1)[-1], attr) for m, attr in copies} == {
        ("fact_plan", "_B1_SELECT"),
        ("fact_plan", "_B2_SELECT"),
        ("balances_src", "_SQL_TEMPLATE"),
        ("plan_balances_src", "_B9A_REG"),
        ("plan_balances_src", "_B9A_DOCS"),
        ("plan_balances_src", "_B9B"),
    }


def _double_mass(monkeypatch: pytest.MonkeyPatch) -> None:
    """Удвоить массу ОДИНАКОВО во всех шести копиях (`S1`–`S2`: не применилось — падение оснастки)."""
    apply_symmetric(
        monkeypatch,
        "qty-mass-product",
        (
            "THEN pt.КоличествоШт * COALESCE(ri.avgmass, nom.СредняяМасса)",
            "THEN pt.КоличествоШтБрак * COALESCE(ri.avgmass, nom.СредняяМасса)",
            "CAST(netto.pole1 * netto.srm AS numeric(38,3)) AS qty_mass",
            "CAST(ob.kol * nom.СредняяМасса AS numeric(38,3)) AS qty_mass",
            "CAST((plc.kol - COALESCE(sob.sob, 0)) * nom.СредняяМасса AS numeric(38,3)) AS qty_mass",
            "CAST(op.КоличествоШтКПоступлению * nom.СредняяМасса AS numeric(38,3)) AS qty_mass",
        ),
        (
            "THEN pt.КоличествоШт * COALESCE(ri.avgmass, nom.СредняяМасса) * 2",
            "THEN pt.КоличествоШтБрак * COALESCE(ri.avgmass, nom.СредняяМасса) * 2",
            "CAST(netto.pole1 * netto.srm * 2 AS numeric(38,3)) AS qty_mass",
            "CAST(ob.kol * nom.СредняяМасса * 2 AS numeric(38,3)) AS qty_mass",
            "CAST((plc.kol - COALESCE(sob.sob, 0)) * nom.СредняяМасса * 2 AS numeric(38,3)) AS qty_mass",
            "CAST(op.КоличествоШтКПоступлению * nom.СредняяМасса * 2 AS numeric(38,3)) AS qty_mass",
        ),
    )


def test_symmetric_mass_doubling_reddens_the_oracle(  # type: ignore[no-untyped-def]
    conn, as_of, monkeypatch
) -> None:
    """`REQ-1`: удвоение массы во ВСЕХ шести копиях сразу обязано ронять прогон.

    До этого окна такая мутация была зелёной: структурный гейт сумм не считает, инварианты баланса
    считают штуки, а `INV-5` сверяет объявленную массу с фактической по тем же строкам, то есть
    удвоение проходит его насквозь.
    """
    _double_mass(monkeypatch)
    rows = fetch_fact_plan(conn, PERIOD, as_of)
    with pytest.raises(InvariantError, match=_MASS):
        assert_mass(conn, rows, PERIOD, as_of)


def test_the_mutation_actually_lands_in_every_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Зонд оснастки: после подстановки `* 2` присутствует в каждой из шести копий.

    Проверяется отдельно от «краснеет», потому что ложно-зелёный гейт выглядит точно так же, как
    настоящий: если подстановка не применилась, `MutationNotApplied` поднимет сама оснастка, но
    убедиться в этом лучше явно — текст запросов меняется чаще, чем тесты.
    """
    _double_mass(monkeypatch)
    for module, attr in (
        (fact_plan, "_B1_SELECT"), (fact_plan, "_B2_SELECT"),
        (balances_src, "_SQL_TEMPLATE"),
        (plan_balances_src, "_B9A_REG"), (plan_balances_src, "_B9A_DOCS"),
        (plan_balances_src, "_B9B"),
    ):
        text = getattr(module, attr)
        assert "* 2" in text, f"{module.__name__}.{attr}: мутация не видна в тексте копии"


# --- REQ-2: оракул не тавтологичен -----------------------------------------------------------------

def test_doubling_the_oracle_side_alone_also_reddens(  # type: ignore[no-untyped-def]
    conn, as_of, b1_rows, monkeypatch
) -> None:
    """`REQ-2`: мутация НЕЗАВИСИМОЙ стороны тоже краснеет — значит сторон действительно две.

    Это и есть опровержение тавтологии **мутацией, а не рассуждением**: если бы величина и её оракул
    выводились из одного промежуточного результата одним путём, отдельной подстановки для стороны
    оракула не существовало бы вовсе — мутировать было бы нечего.
    """
    apply_symmetric(
        monkeypatch,
        "qty-mass-oracle-stored",
        "CAST(SUM(pt.Количество) AS numeric(38,3)) AS stored_mass",
        "CAST(SUM(pt.Количество) * 2 AS numeric(38,3)) AS stored_mass",
    )
    with pytest.raises(InvariantError, match=_MASS):
        assert_mass(conn, b1_rows, PERIOD, as_of)


def test_what_a_tautology_would_look_like(conn, as_of, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Findings-тест: если продуктивный путь начнёт читать колонку оракула, оракул ослепнет.

    Мутация здесь **асимметричная сознательно** и гейтом не является: её предмет — не «поймай
    ошибку», а «покажи границу». Она заменяет вычисление массы на чтение той самой колонки, с которой
    оракул сверяется, — и оракул становится зелёным при полностью выброшенной формуле.

    Тест закрепляет ПРИЧИНУ, по которой сторона оракула обязана оставаться другой колонкой; без него
    кто-нибудь «упростит» продуктивный путь до `pt.Количество`, и проверка массы умрёт молча, не
    покраснев ни разу (тот же приём, что у `test_symmetric_bridge_is_invisible_to_the_sum_identity`).
    """
    tautological = fact_plan._B1_SELECT.replace(
        "THEN pt.КоличествоШт * COALESCE(ri.avgmass, nom.СредняяМасса)",
        "THEN pt.Количество",
    )
    assert tautological != fact_plan._B1_SELECT, "мутация не применилась — тест ничего не проверяет"
    monkeypatch.setattr(fact_plan, "_B1_SELECT", tautological)

    rows = fetch_fact_plan(conn, PERIOD, as_of)
    result = check_mass(conn, rows, PERIOD, as_of)
    assert result.checked and not result.is_violation, (
        "оракул покраснел на тавтологической подмене — если это стало возможно, значит независимость "
        "сторон изменилась; разберите ПОЧЕМУ, прежде чем править тест"
    )
    assert result.computed_mass == result.stored_mass, (
        f"обе стороны обязаны совпасть ТОЧНО ({result.computed_mass} против {result.stored_mass}): "
        "именно точное совпадение и выдаёт тавтологию"
    )


def test_oracle_tolerance_lives_in_one_copy() -> None:
    """Допуск существует в ОДНОЙ копии (принцип X) и его значение объявлено числом."""
    assert MASS_TOLERANCE == Decimal("0.05")
    assert mass_oracle.MASS_TOLERANCE is MASS_TOLERANCE
