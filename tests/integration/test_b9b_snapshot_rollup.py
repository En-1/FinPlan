"""A/B на живом BI: свёртка снимка B9b — окно 102, REQ-3 и REQ-4.

## Что здесь измеряется

Две величины, и их нельзя путать:

1. **Эффект свёртки на СНИМКЕ** — не нулевой и измерим: у ключа `(План, Номенклатура)` в
   `ОстаткиПланов.Итоги@ЕДата` лежит до 105 строк, свёртка складывает их в одну.
2. **Эффект на ПУБЛИКУЕМЫХ числах** — ровно ноль, и это не предположение: население блока пусто,
   потому что в регистре нет ни одной строки по планам вида «на склад 14» (диагноз Phase 0, гипотеза
   «б» — мёртвая ветка эталона; замеры в шапке `tests/unit/test_b9b_granularity.py`).

Ноль во второй величине — причина, по которой мина не стреляет, а не причина её не снимать: любое
появление населения делает первую величину публикуемой немедленно.

## Почему это отдельный прогон, а не мутация

Мутации в наборе кода доказывают, что гейт краснеет на неверном ключе свёртки. Они ничего не говорят
о том, ЕСТЬ ли на живых данных ключи с несколькими строками, — а без этого «свёртка нужна» осталось
бы утверждением о тексте, а не о данных.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.db.freshness import decide_as_of, snapshot
from src.config import onec_conventions
from src.extract.sources.plan_balances_src import (
    _B9B_SNAPSHOT,
    b9b_params,
    build_b9b_sql,
    fetch_plan_balances,
)
from src.models.run_metadata import PeriodParams

pytestmark = pytest.mark.data_dependent

#: Приёмочный ключ: максимум строк на один `(План, Номенклатура)` в снимке (замер 2026-09-05 — 105
#: строк, сумма ресурса 0). Живой случай смертен — при вырождении тест даёт громкий `SKIP` с
#: запросом-заменителем, а не тихо зеленеет.
CASE_PLAN = "0x83EE00155D04191011EC6259C8F9B81B"
CASE_NOM = "0x83EE00155D04191011EC62586552F032"

REPLACEMENT_QUERY = """
SELECT TOP 3 План, Номенклатура, COUNT(*) rows_cnt, SUM(КоличествоШтКПоступлению) qty
FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиПланов.Итоги]
WHERE Период = '3999-11-01' AND AdmDeleted IS NULL
GROUP BY План, Номенклатура ORDER BY COUNT(*) DESC
"""

PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 6, 1), date2=date(2026, 7, 1),
    date3=date(2026, 8, 1), today=date(2026, 9, 5),
    shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
)


@pytest.fixture(scope="module")
def conn():  # type: ignore[no-untyped-def]
    with get_connection(load_mssql_settings(), load_retry_settings()) as c:
        yield c


@pytest.fixture(scope="module")
def as_of(conn) -> datetime:  # type: ignore[no-untyped-def]
    from src.config.settings import load_as_of_thresholds

    decision = decide_as_of(snapshot(conn), "strict", load_as_of_thresholds())
    assert decision.as_of is not None
    return decision.as_of


def test_the_rollup_collapses_the_reference_key(conn) -> None:  # type: ignore[no-untyped-def]
    """A/B на снимке в одном прогоне: до свёртки — много строк, после — одна с суммой."""
    key = f"План = {CASE_PLAN} AND Номенклатура = {CASE_NOM}"
    before = fetch_all(
        conn,
        "SELECT COUNT(*) AS n, SUM(КоличествоШтКПоступлению) AS qty "
        "FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиПланов.Итоги] "
        f"WHERE Период = ? AND AdmDeleted IS NULL AND {key}",
        (onec_conventions.SENTINEL_PERIOD_SQL,),
    )[0]
    after = fetch_all(
        conn,
        "WITH " + _B9B_SNAPSHOT + f"\nSELECT COUNT(*) AS n, SUM(КоличествоШтКПоступлению) AS qty "
        f"FROM opn WHERE {key}",
        (onec_conventions.SENTINEL_PERIOD_SQL,),
    )[0]

    if before.n == 0:
        pytest.skip(
            "ВЫРОЖДЕНИЕ ЖИВОГО СЛУЧАЯ: приёмочный ключ исчез из снимка. Найти замену — выполнить "
            f"запрос:{REPLACEMENT_QUERY}и подставить верхнюю строку в CASE_PLAN / CASE_NOM."
        )
    if before.n == 1:
        pytest.skip(
            "ВЫРОЖДЕНИЕ ЖИВОГО СЛУЧАЯ: у приёмочного ключа осталась ОДНА строка, свёртке нечего "
            "складывать, и A/B не показал бы разницы. Механизм при этом доказан мутациями "
            "(tests/unit/test_b9b_granularity.py). Найти замену — выполнить запрос:"
            f"{REPLACEMENT_QUERY}и подставить верхнюю строку в CASE_PLAN / CASE_NOM."
        )

    assert after.n == 1, f"после свёртки ключ обязан быть одной строкой, а их {after.n}"
    assert after.qty == before.qty, "свёртка обязана сохранять сумму ресурса, а не менять её"
    print(
        f"A/B свёртки B9b на ключе {CASE_PLAN}/{CASE_NOM}: строк до {before.n}, после {after.n}, "
        f"сумма было {before.qty}, стало {after.qty}"
    )


def test_the_block_population_is_empty_and_that_is_measured(conn, as_of) -> None:  # type: ignore[no-untyped-def]
    """Публикуемый эффект свёртки сегодня нулевой, потому что блок не даёт строк вовсе.

    Утверждается не «ноль строк» сам по себе, а ПРИЧИНА: строк нет и в самом регистре по планам
    этого вида — без единого фильтра по дате, организации и `AdmDeleted`, по всем периодам. Если
    когда-нибудь регистр начнёт писаться, тест покраснеет, и это правильный сигнал: с этого момента
    свёртка двигает публикуемые числа, и блок нужно измерять заново.
    """
    published = fetch_all(conn, build_b9b_sql(as_of), b9b_params(PERIOD))
    in_register = fetch_all(
        conn,
        "SELECT COUNT(*) AS n FROM "
        "bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиПланов.Итоги] op "
        "JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = op.План "
        "WHERE pl.ВидПлана = ?",
        (b9b_params(PERIOD)[2],),
    )[0].n

    assert in_register == 0, (
        f"в регистре появились {in_register} строк по планам вида «на склад 14» — диагноз окна 102 "
        "(мёртвая ветка эталона) больше не верен, эффект свёртки на публикуемые числа надо мерить "
        "заново"
    )
    assert len(published) == 0
    print(f"B9b на as_of={as_of.isoformat()}: строк регистра по виду плана {in_register}, "
          f"публикуемых строк {len(published)}")


def test_the_census_names_the_empty_block(conn, as_of) -> None:  # type: ignore[no-untyped-def]
    """Наблюдаемость на ЖИВОМ прогоне: пустой B9b назван в переписи, а не отсутствует."""
    result = fetch_plan_balances(conn, PERIOD, as_of, placement_from_docs=False)
    by_block = {c.block: c for c in result.census}
    assert set(by_block) == {"B9a", "B9b"}
    assert by_block["B9b"].rows == 0 and by_block["B9b"].empty is True
    print("перепись живого прогона: " + ", ".join(
        f"{c.block}={c.rows}" + (" (пусто)" if c.empty else "") for c in result.census
    ))
