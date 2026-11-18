"""Пин окна 146: алиасы колонок `_ADM_COUNTS_SQL`.

Регресс 145: первая ветка UNION потеряла `AS tbl, AS cnt` — имена результирующего набора
берутся из первой ветки, `pyodbc.Row` без имён ронял `adm_deleted_counts` (первый CI-прогон
шага balances 17.11, пайплайн 16217; ручной захват со станции — там же). Пин — статический,
сегмент до первого `UNION ALL` обязан нести оба алиаса. Мутация M1 (снять алиас) — красный.

Окно 150 (nit review 146): пин подстрок `" AS tbl"`/`" AS cnt"` не привязан к SELECT-списку —
упоминание алиаса в комментарии ложно гасило бы мутацию. Пин переписан regex'ом
`SELECT … AS tbl, COUNT(*) AS cnt FROM`: алиас обязан стоять в самом списке выборки.
"""

import re

import pytest

from src.extract.sources.goods_balances_src import _ADM_COUNTS_SQL

#: Структура SELECT-списка первой ветки: имя-литерал `AS tbl`, `COUNT(*) AS cnt` и `FROM`
#: за ним — совпадение возможно только в списке выборки, не в комментарии/WHERE.
_FIRST_BRANCH_SELECT_LIST = re.compile(r"SELECT\s+N'[^']*'\s+AS\s+tbl,\s*COUNT\(\*\)\s+AS\s+cnt\s+FROM")


def _first_branch(sql: str) -> str:
    return sql.split("UNION ALL", 1)[0]


def _require_first_branch_aliases(sql: str) -> None:
    assert _FIRST_BRANCH_SELECT_LIST.search(sql), (
        "первая ветка _ADM_COUNTS_SQL без «AS tbl, COUNT(*) AS cnt» в SELECT-списке: "
        "pyodbc.Row лишится атрибутов tbl/cnt (регресс 145, падение пайплайна 16217)"
    )


def test_first_union_branch_aliases_tbl_and_cnt() -> None:
    """Первая ветка UNION определяет имена колонок набора — обязана нести алиасы (M1)."""
    _require_first_branch_aliases(_first_branch(_ADM_COUNTS_SQL))


def test_alias_pin_not_quenched_by_comment_mention() -> None:
    """Мутация M2 (окно 150): алиасы сняты из SELECT-списка, но упомянуты в комментарии —
    подстрочный пин гасился (в тексте «AS tbl» есть), regex-пин обязан краснеть."""
    first = _first_branch(_ADM_COUNTS_SQL)
    mutated = first.replace(
        " AS tbl, COUNT(*) AS cnt FROM",
        ", COUNT(*) FROM -- упоминание в комментарии: AS tbl, COUNT(*) AS cnt",
        1,
    )
    assert mutated != first, "мутация не применилась"
    assert " AS tbl" in mutated and " AS cnt" in mutated, (
        "санити: подстрочный пин M2 гасил бы (алиасы упомянуты в комментарии)"
    )
    with pytest.raises(AssertionError):
        _require_first_branch_aliases(mutated)


def test_adm_counts_sql_is_union_query() -> None:
    """Санити: запрос остаётся UNION-набором из нескольких источников (не свернулся в один)."""
    assert _ADM_COUNTS_SQL.count("UNION ALL") >= 4
