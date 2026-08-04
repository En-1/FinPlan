"""Отсечка `AdmInserted <= as_of` в SQL всех блоков — FR-002, FR-003, FR-006, FR-013, FR-027.

Проверяется текст запроса, а не результат: цель — гарантировать, что отсечка физически присутствует у
каждой инкрементальной фактовой таблицы и физически ОТСУТСТВУЕТ у снимков (иначе снимок обнулился бы) и
у справочников. Такую ошибку нельзя увидеть по числам — она проявляется тихо.
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest

from src.db.cutoff import as_of_clause, as_of_literal
from src.extract.sources.balances_src import build_balances_sql
from src.extract.sources.plan_balances_src import build_b9a_sql

AS_OF = datetime(2026, 8, 4, 8, 9, 43)
# Граница — `< as_of + 1 мкс`, а не `<= as_of`: `AdmInserted` имеет точность datetime2(7), а Python
# datetime — только микросекунды (см. обоснование в src/db/cutoff.py).
_CUT_RE = re.compile(
    r"(?:(\w+)\.)?AdmInserted < DATEADD\(microsecond, 1, CONVERT\(datetime2, '[0-9T:.\-]+', 126\)\)"
)


def _cuts(sql: str) -> int:
    return len(_CUT_RE.findall(sql))


def _cut_aliases(sql: str) -> set[str]:
    """Алиасы (или '' для запроса без алиаса), у которых есть отсечка."""
    return {m or "" for m in _CUT_RE.findall(sql)}


# --- as_of_clause / as_of_literal ------------------------------------------------------------------

def test_clause_is_empty_without_as_of() -> None:
    """Политика latest: выравнивание не применяется (FR-003)."""
    assert as_of_clause(None, "z", "zt") == ""


def test_clause_covers_every_alias() -> None:
    clause = as_of_clause(AS_OF, "z", "zt")
    assert clause.count("z.AdmInserted") == 1
    assert clause.count("zt.AdmInserted") == 1


def test_clause_without_alias_has_no_prefix() -> None:
    assert as_of_clause(AS_OF, "").strip().startswith("AND AdmInserted <")


def test_clause_widens_bound_by_one_microsecond() -> None:
    """`<= as_of` отбросило бы лимитирующий батч из-за datetime2(7) → микросекунды Python."""
    clause = as_of_clause(AS_OF, "z")
    assert "DATEADD(microsecond, 1," in clause
    assert "<=" not in clause


def test_literal_rejects_non_datetime() -> None:
    """Литерал формируется только из datetime — строка из внешнего ввода в SQL попасть не может."""
    with pytest.raises(TypeError):
        as_of_literal("2026-08-04'; DROP TABLE x --")  # type: ignore[arg-type]


def test_literal_contains_only_safe_characters() -> None:
    literal = as_of_literal(AS_OF)
    inner = literal.split("'")[1]
    assert re.fullmatch(r"[0-9T:.\-]+", inner), inner


# --- B6 -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("request_source", ["itogi", "moves", "itogi_plus_delta"])
def test_b6_has_cutoff_for_every_variant(request_source: str) -> None:
    sql = build_balances_sql(AS_OF, placement_from_docs=False, request_source=request_source)
    assert _cuts(sql) > 0
    assert "{" not in sql, "остались незаполненные плейсхолдеры"


def test_b6_cutoff_covers_every_fact_alias() -> None:
    """Проверяем отсечку ПО КАЖДОМУ алиасу, а не «хотя бы одну».

    `_cuts(sql) > 0` пропустил бы забытую отсечку на attribute-join `Документы.Заявка z`, атрибуты
    которой (вид договора, КонтрагентСклад) входят в ключ агрегации — именно эта дырка была найдена
    на code-review.
    """
    sql = build_balances_sql(AS_OF, placement_from_docs=True, request_source="itogi")
    aliases = _cut_aliases(sql)
    for alias in ("z", "z0", "pt", "pl", ""):
        assert alias in aliases, f"нет отсечки у алиаса {alias!r}"


@pytest.mark.parametrize("request_source", ["itogi", "moves", "itogi_plus_delta"])
def test_b6_has_no_cutoff_in_latest(request_source: str) -> None:
    sql = build_balances_sql(None, placement_from_docs=False, request_source=request_source)
    assert _cuts(sql) == 0


def test_b6_snapshot_table_is_not_cut() -> None:
    """Снимок `ОстаткиЗаявок.Итоги` не отсекается: `<= as_of` обнулил бы его целиком (research §1)."""
    sql = build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi")
    snapshot_cte = sql.split("ost AS (")[1].split("),\nzt AS (")[0]
    assert "ОстаткиЗаявок.Итоги" in snapshot_cte
    assert "AdmInserted <=" not in snapshot_cte


def test_b6_keeps_soft_delete_filter_everywhere() -> None:
    """AdmDeleted IS NULL обязателен на всех запросах, включая новые (FR-027, finplan-bi-admdeleted)."""
    sql = build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi")
    assert sql.count("AdmDeleted IS NULL") >= 5


def test_b6_reserve_comes_from_movements_not_dead_itogi() -> None:
    """FR-006/FR-007: мёртвая `Резервирование.Итоги` не используется; знак — по ВидДвижения."""
    sql = build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi")
    assert "РезервированиеТоваровСоСклада.Итоги" not in sql
    assert "[РегистрыНакопления.РезервированиеТоваровСоСклада]" in sql
    assert "CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END" in sql
    assert "Активность = 0x01" in sql
    assert "HAVING SUM" in sql


def test_b6_placement_source_follows_flag() -> None:
    """В strict размещение — из эталонного регистра; вариант «из документов» только для latest."""
    from_reg = build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi")
    from_docs = build_balances_sql(AS_OF, placement_from_docs=True, request_source="itogi")
    assert "[Документы.План.Товары]" not in from_reg
    assert "[Документы.План.Товары]" in from_docs


def test_b6_rejects_unknown_request_source() -> None:
    with pytest.raises(ValueError):
        build_balances_sql(AS_OF, placement_from_docs=False, request_source="whatever")


# --- B9a ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("from_docs", [False, True])
def test_b9a_has_cutoff_and_no_placeholders(from_docs: bool) -> None:
    sql = build_b9a_sql(AS_OF, from_docs=from_docs)
    assert _cuts(sql) > 0
    assert "{" not in sql


def test_b9a_gate_opn_is_removed() -> None:
    """FR-013: gate по `ОстаткиПланов.Итоги` отсутствует в обоих вариантах — его нет в эталоне."""
    for from_docs in (False, True):
        sql = build_b9a_sql(AS_OF, from_docs=from_docs)
        assert "ОстаткиПланов" not in sql, "неэталонный gate opn вернулся в B9a"


def test_b9a_reference_variant_reads_the_register() -> None:
    sql = build_b9a_sql(AS_OF, from_docs=False)
    assert "[РегистрыНакопления.РазмещениеВПланы.Обороты]" in sql
    assert "[Документы.План.Товары]" not in sql
