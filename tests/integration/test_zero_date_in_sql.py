"""Семантика фильтра нулевой даты 1С в SQL равна Python-правилу — задача П1, REQ-2.

## Зачем живой прогон, если есть текстовые проверки

`tests/unit/test_zero_date_symmetry.py` доказывает, что граница «нулевой даты» объявлена ОДНОЙ
копией и что она стоит в каждом месте, где SQL выводит период. Чего текст доказать не может — это
что T-SQL понимает выражение так же, как Python: `CASE WHEN <дата> >= '1900-01-01' THEN … END`
обязан дать `NULL` на заглушке, а не `1753-01-01` и не ошибку сравнения типов.

Третья запись правила `period` — Python-код (`grains.resolve_period`), и подстановкой текста она
недостижима: единица `period-third-level-sql` объявляет это своим пределом. Равенство записей
держится здесь — исполнением ПРОДУКТИВНОГО выражения на известных строках-заглушках.

## Выражение берётся из продуктивного текста, а не переписывается

Оба выражения вырезаются регулярным выражением из СОБРАННЫХ запросов (`build_b9a_sql`,
`build_b9b_sql`) — то есть из текста, который уходит в БД, уже с подставленной границей. Копия
выражения в тесте была бы второй записью того же правила — ровно тем, против чего написан принцип X:
она разошлась бы с продуктивной, и «зелёный» доказывал бы её собственную корректность.

## Случай живой, а значит смертный

Замер 2026-09-05 **с условиями**: заглушек `ЗначениеОснования_T < '1900-01-01'` по свойству
«дата плана» при `AdmDeleted IS NULL` — **54**, из них **46** у проведённых планов (условие
продуктивного CTE `fdp`); заглушек `План.ДатаОкончанияОтгрузки < '1900-01-01'` при `Проведен = 0x01`
и `Номер > 10000` — **34**. Все `1753-01-01`. Их могут вычистить в 1С. Вырождение обязано
давать **громкий `SKIP` с инструкцией**, а не тихий зелёный: тест, который при отсутствии данных
проходит, ничего не утверждая, — не тест.

Постоянную защиту несут текстовые мутации в наборе кода; здесь проверяется, что T-SQL согласен с
Python на реальных строках.

## Модуль помечен `data_dependent`

Исход зависит от КАЧЕСТВА живых данных (живы ли заглушки), а не от кода. Набор кода, гейтящий MR,
от этого модуля не зависит.
"""

from __future__ import annotations

import re
from datetime import date

import pytest

from src.capture.grains import real_month_start
from src.config.resolved_params import PROP_PLAN_DATE_MARK
from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.extract.sources import plan_balances_src

pytestmark = pytest.mark.data_dependent

#: Выражение периода: `CASE WHEN <дата> >= <граница> THEN CAST(DATEADD(...)) END`.
_PERIOD_EXPR = re.compile(
    r"CASE WHEN\s+(?P<date>[\w.]+)\s*>=\s*'[\d-]+'\s*"
    r"THEN CAST\(DATEADD\(month,\s*DATEDIFF\(month,\s*0,\s*[\w.]+\),\s*0\)\s*AS date\)\s*END",
    re.DOTALL,
)

_FIND_STUBS_HINT = """
-- Заглушки доп.реквизита «дата плана» (источник fdp.period_field):
SELECT COUNT(*) FROM bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов_ДополнительныеРеквизиты] tp
WHERE tp.СвойствоОснования = 0xa2d70cc47a4d832911ea0089fa36e184 AND tp.AdmDeleted IS NULL
  AND tp.ЗначениеОснования_T < '1900-01-01';
-- Заглушки ДатаОкончанияОтгрузки плана:
SELECT COUNT(*) FROM bigsoft5_bi_storage.dbo.[Документы.План]
WHERE Проведен = 0x01 AND Номер > 10000 AND ДатаОкончанияОтгрузки < '1900-01-01';
"""


def _expression(sql: str, column: str) -> str:
    """Вырезать продуктивное выражение периода, считающее период из `column`."""
    for match in _PERIOD_EXPR.finditer(sql):
        if match.group("date").endswith(column):
            return match.group(0)
    raise AssertionError(
        f"в продуктивном тексте не найдено выражение периода по {column!r} в объявленной форме "
        f"`CASE WHEN … >= <граница> THEN CAST(DATEADD(…)) END`. Форма изменилась — обновите тест "
        "ВМЕСТЕ с ней: иначе он исполнял бы выражение, которого в прогоне нет.\n"
        + _FIND_STUBS_HINT
    )


@pytest.fixture(scope="module")
def conn():  # type: ignore[no-untyped-def]
    with get_connection(load_mssql_settings(), load_retry_settings()) as c:
        yield c


def test_the_plan_date_attribute_expression_nulls_the_stub(conn) -> None:  # type: ignore[no-untyped-def]
    """Продуктивное выражение `fdp.period_field` даёт `NULL` на заглушке 1С, а не фантомный месяц.

    Если бы оно давало `1753-01-01`, `COALESCE` блока B1 взял бы ЕГО, и третий уровень правила
    `period` (период из плана) не срабатывал бы никогда — не потому что не нужен, а потому что
    мусор занял его место.
    """
    expr = _expression(
        plan_balances_src.build_b9a_sql(None, from_docs=False), "ЗначениеОснования_T"
    )
    rows = fetch_all(
        conn,
        f"""
        SELECT TOP 5 tp.ЗначениеОснования_T AS raw, {expr} AS period
        FROM bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов_ДополнительныеРеквизиты] tp
        WHERE tp.СвойствоОснования = ? AND tp.AdmDeleted IS NULL
          AND tp.ЗначениеОснования_T < '1900-01-01'
        """,
        (PROP_PLAN_DATE_MARK,),
    )
    if not rows:
        pytest.skip(
            "заглушек `ЗначениеОснования_T` по свойству «дата плана» в BI больше нет — случай "
            "выродился (замер 2026-09-05: 54 всего, 46 у проведённых планов). Проверить и, "
            "если заглушки исчезли совсем, "
            "перенести утверждение на другой реквизит-дату 1С либо признать случай мёртвым "
            "записью в `docs/backlog.md`. Запросы поиска:\n" + _FIND_STUBS_HINT
        )
    for row in rows:
        assert row.period is None, (
            f"заглушка {row.raw!r} прошла фильтр и дала период {row.period!r} — T-SQL понимает "
            "границу иначе, чем Python"
        )
        # И то же значение тем же правилом в Python: две записи правила обязаны совпасть.
        assert real_month_start(row.raw) is None


def test_the_plan_shipping_end_expression_nulls_the_stub(conn) -> None:  # type: ignore[no-untyped-def]
    """Продуктивное выражение третьего уровня даёт `NULL` на заглушке `ДатаОкончанияОтгрузки`."""
    expr = _expression(plan_balances_src.build_b9b_sql(None), "ДатаОкончанияОтгрузки")
    rows = fetch_all(
        conn,
        f"""
        SELECT TOP 5 pl.ДатаОкончанияОтгрузки AS raw, {expr} AS period
        FROM bigsoft5_bi_storage.dbo.[Документы.План] pl
        WHERE pl.Проведен = 0x01 AND pl.Номер > 10000
          AND pl.ДатаОкончанияОтгрузки < '1900-01-01'
        """,
        (),
    )
    if not rows:
        pytest.skip(
            "заглушек `План.ДатаОкончанияОтгрузки` в BI больше нет — случай выродился "
            "(замер 2026-09-05: было 34, все `1753-01-01`). Запросы поиска:\n" + _FIND_STUBS_HINT
        )
    for row in rows:
        assert row.period is None, (
            f"заглушка {row.raw!r} прошла фильтр и дала период {row.period!r}"
        )
        assert real_month_start(row.raw) is None


def test_a_real_date_still_gets_its_month(conn) -> None:  # type: ignore[no-untyped-def]
    """Обратная сторона: настоящая дата по-прежнему сворачивается к началу месяца.

    Без этого утверждения «всегда `NULL`» выглядело бы успехом — а это была бы потеря периода у
    всего блока, то есть дефект громче исходного.
    """
    expr = _expression(plan_balances_src.build_b9b_sql(None), "ДатаОкончанияОтгрузки")
    rows = fetch_all(
        conn,
        f"""
        SELECT TOP 5 pl.ДатаОкончанияОтгрузки AS raw, {expr} AS period
        FROM bigsoft5_bi_storage.dbo.[Документы.План] pl
        WHERE pl.Проведен = 0x01 AND pl.Номер > 10000
          AND pl.ДатаОкончанияОтгрузки >= '2020-01-01'
        """,
        (),
    )
    assert rows, (
        "в BI нет ни одного проведённого плана с датой отгрузки после 2020 года — это не "
        "вырождение случая, а отказ источника: население блоков пусто. Проверить доступ к BI и "
        "свежесть реплики (`docs/data-freshness.md`)"
    )
    for row in rows:
        expected = real_month_start(row.raw)
        assert expected is not None
        assert row.period == expected, (
            f"T-SQL свернул {row.raw!r} к {row.period!r}, а Python-правило — к {expected!r}: "
            "две записи одного правила разошлись"
        )
        assert isinstance(row.period, date)
