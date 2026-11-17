"""Пин окна 146: алиасы колонок `_ADM_COUNTS_SQL`.

Регресс 145: первая ветка UNION потеряла `AS tbl, AS cnt` — имена результирующего набора
берутся из первой ветки, `pyodbc.Row` без имён ронял `adm_deleted_counts` (первый CI-прогон
шага balances 17.11, пайплайн 16217; ручной захват со станции — там же). Пин — статический:
сегмент до первого `UNION ALL` обязан нести оба алиаса. Мутация M1 (снять алиас) — красный.
"""

from src.extract.sources.goods_balances_src import _ADM_COUNTS_SQL


def _first_branch(sql: str) -> str:
    return sql.split("UNION ALL", 1)[0]


def test_first_union_branch_aliases_tbl_and_cnt() -> None:
    """Первая ветка UNION определяет имена колонок набора — обязана нести алиасы (M1)."""
    first = _first_branch(_ADM_COUNTS_SQL)
    assert " AS tbl" in first, (
        "первая ветка _ADM_COUNTS_SQL без « AS tbl»: pyodbc.Row лишится атрибута tbl "
        "(регресс 145, падение пайплайна 16217)"
    )
    assert " AS cnt" in first, (
        "первая ветка _ADM_COUNTS_SQL без « AS cnt»: pyodbc.Row лишится атрибута cnt "
        "(регресс 145, падение пайплайна 16217)"
    )


def test_adm_counts_sql_is_union_query() -> None:
    """Санити: запрос остаётся UNION-набором из нескольких источников (не свернулся в один)."""
    assert _ADM_COUNTS_SQL.count("UNION ALL") >= 4
