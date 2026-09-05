"""Отсечка по времени загрузки/изменения в SQL всех блоков — FR-002, FR-003, FR-006, FR-013, FR-027,
FR-034.

Проверяется текст запроса, а не результат: цель — гарантировать, что отсечка физически присутствует у
каждой инкрементальной фактовой таблицы и физически ОТСУТСТВУЕТ у снимков (иначе снимок обнулился бы),
у upsert-агрегатов (иначе теряются бакеты текущего батча) и у справочников. Такую ошибку нельзя увидеть
по числам — она проявляется тихо.

Поправка 2026-08-14 (конституция 1.4.0): ось отсечки — **создание строки** (`AdmInserted`). Прежняя
ось `COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted)` отменена: она резала по факту касания строки и на
приёмке 2026-08-10 выбросила заявку целиком из-за правки нерасчётного реквизита (21/21 → 0/0, под тем
же сценарием 95 заявок). Тесты ниже фиксируют новую ось и **запрещают возврат старой**.
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest

from src.db.cutoff import CUT_COLUMNS, as_of_clause, as_of_literal, cut_expression
from src.extract.sources.balances_src import (
    _PUBLICATION_FILTER,
    build_balances_netto_sql,
    build_balances_sql,
)
from src.extract.sources.plan_balances_src import build_b9a_sql

# Разбор CTE берётся у структурного гейта, а не пишется здесь третьим самодельным `split`:
# самодельный срез уже дал зелёный-по-построению тест (см. `test_b6_reserve_movements_are_cut`).
from src.reconcile.granularity_gate import _extract_cte

AS_OF = datetime(2026, 8, 4, 8, 9, 43)
# Граница — `< as_of + 1 мкс`, а не `<= as_of`: колонки имеют точность datetime2(7), а Python
# datetime — только микросекунды (см. обоснование в src/db/cutoff.py).
_CUT_RE = re.compile(
    r"(?:(\w+)\.)?AdmInserted"
    r" < DATEADD\(microsecond, 1, CONVERT\(datetime2, '[0-9T:.\-]+', 126\)\)"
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
    assert _CUT_RE.findall(clause) == ["z", "zt"]


def test_clause_without_alias_has_no_prefix() -> None:
    assert as_of_clause(AS_OF, "").strip().startswith("AND AdmInserted <")


def test_cutoff_axis_is_creation_only() -> None:
    """Конституция 1.4.0: ось отсечки — создание строки, и ничего кроме.

    Возврат `AdmUpdated`/`AdmUpdatedEx` в ось означал бы возврат отменённого правила, поэтому он
    запрещён здесь, а не только в докстроке.
    """
    assert CUT_COLUMNS == ("AdmInserted",)
    clause = as_of_clause(AS_OF, "z")
    assert "z.AdmInserted <" in clause
    assert "AdmUpdated" not in clause
    assert "COALESCE" not in clause


def test_row_created_before_as_of_but_changed_after_survives_the_cutoff() -> None:
    """РЕГРЕСС находки приёмки 2026-08-10 (SC-004).

    Строка создана ДО `as_of` и изменена ПОСЛЕ. По прежней оси `COALESCE(AdmUpdated, …)` предикат для
    неё был бы ложным, и заявка выпадала из выборки целиком (21/21 → 0/0; под сценарий подпадало
    95 заявок). По оси создания она остаётся — с текущими значениями, а разница уходит в измеренную
    полосу неопределённости.

    Проверяется предикатом на реальных значениях меток, а не текстом запроса: текст можно сохранить,
    поменяв смысл (например, взяв другую колонку в `cut_expression`).
    """
    created = datetime(2026, 8, 4, 7, 50, 0)      # до as_of
    updated = datetime(2026, 8, 4, 8, 30, 0)      # после as_of — косметическая правка
    assert created < AS_OF < updated, "предпосылка сценария приёмки"

    axis_value = _evaluate_axis(cut_expression(""), adm_inserted=created, adm_updated=updated)
    assert axis_value == created, "ось отсечки обязана смотреть на СОЗДАНИЕ строки"
    assert axis_value < AS_OF, "строка должна пройти отсечку и остаться в выборке"


def test_row_created_after_as_of_is_excluded() -> None:
    """Обратная сторона той же оси: чего не существовало на `as_of`, в захват не попадает."""
    created = datetime(2026, 8, 4, 8, 30, 0)
    axis_value = _evaluate_axis(cut_expression(""), adm_inserted=created, adm_updated=None)
    assert axis_value == created and axis_value > AS_OF


def _evaluate_axis(
    expression: str, *, adm_inserted: datetime, adm_updated: datetime | None
) -> datetime:
    """Вычислить выражение оси на заданных метках — модель предиката SQL без обращения к БД.

    Поддерживает обе формы (`AdmInserted` и `COALESCE(...)`), чтобы тест был честной проверкой
    смысла: на прежней оси он падает, а не «не компилируется».
    """
    columns: dict[str, datetime | None] = {
        "AdmInserted": adm_inserted,
        "AdmUpdated": adm_updated,
        "AdmUpdatedEx": None,
    }
    names = re.findall(r"Adm\w+", expression)
    for name in names:
        value = columns[name]
        if value is not None:
            return value
    raise AssertionError(f"ось {expression!r} не дала значения")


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
    """Снимок `ОстаткиЗаявок.Итоги` не отсекается: отсечка обнулила бы его целиком (research §1).

    Срез берётся по БАЛАНСУ СКОБОК CTE (`_extract_cte`), а не по имени соседнего CTE — тот же класс
    дефекта, что был найден и исправлен в `test_b6_reserve_movements_are_cut`.
    """
    sql = build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi")
    snapshot_cte = _extract_cte(sql, "ost", "test_b6_snapshot_table_is_not_cut")
    assert "ОстаткиЗаявок.Итоги" in snapshot_cte
    assert not _CUT_RE.search(snapshot_cte)


def test_b6_upsert_aggregate_is_not_cut() -> None:
    """`РазмещениеВПланы.Обороты` — upsert-агрегат: отсечка режет бакеты текущего батча (FR-033).

    Именно так возникал рост B6 на +1 371 шт при `as_of = MIN`: вычитаемое оказывалось урезано строже
    уменьшаемого-снимка. Правило 12–13: не-откатываемые источники читаются целиком и задают `as_of`.

    Срез берётся по БАЛАНСУ СКОБОК CTE (`_extract_cte`), а не по имени соседнего CTE — тот же класс
    дефекта, что был найден и исправлен в `test_b6_reserve_movements_are_cut`.
    """
    sql = build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi")
    rzm_cte = _extract_cte(sql, "rzm", "test_b6_upsert_aggregate_is_not_cut")
    assert "РазмещениеВПланы.Обороты" in rzm_cte
    assert not _CUT_RE.search(rzm_cte)


def test_b6_reserve_movements_are_cut() -> None:
    """Движения резерва — инкрементальный источник: их отсечка обязательна (FR-034).

    Срез берётся по БАЛАНСУ СКОБОК CTE, а не по имени соседнего CTE. Прежняя редакция резала
    `…split("kamap AS (")[0]`, а фича 005 удалила `kamap` из пути по умолчанию — второй `split`
    перестал что-либо отрезать, и в «CTE резерва» попадал 4 171 символ из 4 185 всего запроса.
    Обе проверки проходили за счёт ОСТАЛЬНЫХ CTE: тест стал зелёным по построению и не краснел
    даже при снятой отсечке — то есть перестал стеречь ровно то, что называет (найдено
    `/speckit-review`). Способность падать проверяется ниже, а не предполагается.
    """
    sql = build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi")
    rez_cte = _extract_cte(sql, "rez", "test_b6_reserve_movements_are_cut")
    assert "[РегистрыНакопления.РезервированиеТоваровСоСклада]" in rez_cte
    assert _CUT_RE.search(rez_cte)


def test_b6_reserve_cut_check_can_fail() -> None:
    """Контроль: проверка выше обязана КРАСНЕТЬ при снятой отсечке.

    Принцип X, применённый к самой проверке: «зелёный» без доказанной способности падать
    неотличим от отсутствующей проверки — ровно этим и был дефект прежнего среза. Отсечка
    снимается из текста CTE, то есть так же, как её сняла бы неосторожная правка.
    """
    sql = build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi")
    rez_cte = _extract_cte(sql, "rez", "control")
    mutated = sql.replace(rez_cte, _CUT_RE.sub("", rez_cte), 1)
    assert mutated != sql, "мутация не применилась — контроль ничего не проверяет"

    cut_rez_cte = _extract_cte(mutated, "rez", "control")
    assert "[РегистрыНакопления.РезервированиеТоваровСоСклада]" in cut_rez_cte
    assert not _CUT_RE.search(cut_rez_cte), (
        "срез CTE резерва захватывает чужой текст: отсечка снята, а проверка её всё ещё находит — "
        "ровно тот дефект, из-за которого тест был зелёным по построению"
    )


def test_b6_base_population_variant_drops_publication_filter_only() -> None:
    """FR-037.1: инвариант считает ТОТ ЖЕ запрос, отличие — только фильтр публикации."""
    published = build_balances_sql(
        AS_OF, placement_from_docs=False, request_source="itogi", published=True
    )
    base = build_balances_sql(
        AS_OF, placement_from_docs=False, request_source="itogi", published=False
    )
    assert "netto.pole1 > 0" in published and "netto.pole1 > 0" not in base
    # `ДатаАктуальности` есть и в SELECT (атрибут строки) — признак фильтра именно `DATEADD(day, 7`.
    assert "DATEADD(day, 7," in published and "DATEADD(day, 7," not in base
    # Всё остальное совпадает дословно: иначе инвариант проверял бы не то, что публикуется.
    assert base.replace("\n\n", "\n") == published.replace(_PUBLICATION_FILTER, "").replace(
        "\n\n", "\n"
    )


def test_netto_sql_reuses_the_production_query_text() -> None:
    """FR-037.1: член `netto` инварианта — это тот же запрос, только с агрегатом вместо строк."""
    rows_sql = build_balances_sql(
        AS_OF, placement_from_docs=False, request_source="itogi", published=False
    )
    totals_sql = build_balances_netto_sql(
        AS_OF, placement_from_docs=False, request_source="itogi", published=False
    )
    common = rows_sql.split("pub AS (")[0]
    assert totals_sql.startswith(common), "CTE продуктивного пути должны совпадать дословно"
    assert "GROUP BY source" in totals_sql and "SELECT * FROM pub" not in totals_sql


def test_b6_keeps_soft_delete_filter_everywhere() -> None:
    """AdmDeleted IS NULL обязателен на КАЖДОЙ читаемой таблице (FR-027, finplan-bi-admdeleted).

    Счёт был `>= 5` до фичи 005. Стал `>= 4`, потому что удалён CTE `kamap` — то есть исчезло одно
    **чтение таблицы**, а не фильтр: `Документы.Заявка.Товары` по-прежнему читается (CTE `zt`) и
    по-прежнему отфильтрована. Диагностический режим `bridge` возвращает мост и вместе с ним пятое
    чтение — проверяется ниже, чтобы «стало меньше» не превратилось в способ ослабить правило.
    """
    sql = build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi")
    assert sql.count("AdmDeleted IS NULL") >= 4

    bridge = build_balances_sql(
        AS_OF, placement_from_docs=False, request_source="itogi", reserve_match="bridge"
    )
    assert bridge.count("AdmDeleted IS NULL") == sql.count("AdmDeleted IS NULL") + 1, (
        "вернувшийся мост читает Заявка.Товары ещё раз — и это чтение обязано быть отфильтровано"
    )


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


# --- Ни один SQL-строитель не отсекает НЕ-откатываемую таблицу (FR-033) ---------------------------

def test_no_sql_builder_cuts_a_non_rollbackable_table() -> None:
    """Общая страховка вместо точечных проверок по блокам (пробел найден на гейте verifier).

    Раньше «тихая отсечка снимка/агрегата» была закрыта тестами только для CTE `ost`/`rzm` блока B6, а
    в `_B9B`, `turnovers.py` и `extract/balances.py` — нет. Дефект этого класса по числам не виден:
    снимок обнуляется, агрегат теряет бакеты текущего батча. Поэтому проверяем ВСЕ строители сразу.
    """
    from src.config.source_registry import BY_NAME
    from src.extract.balances import PLAN_BALANCES_QUERY, REQUEST_BALANCES_QUERY
    from src.extract.sources.plan_balances_src import build_b9b_sql
    from src.extract.turnovers import PLAN_TURNOVERS_QUERY

    non_rollbackable = [t.name for t in BY_NAME.values() if not t.rollbackable]
    assert non_rollbackable, "в реестре обязаны быть не-откатываемые таблицы — иначе тест бессмыслен"

    builders: dict[str, str] = {
        "B6/itogi": build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi"),
        "B6/moves": build_balances_sql(AS_OF, placement_from_docs=False, request_source="moves"),
        "B6/itogi_plus_delta": build_balances_sql(
            AS_OF, placement_from_docs=False, request_source="itogi_plus_delta"
        ),
        "B6/docs": build_balances_sql(AS_OF, placement_from_docs=True, request_source="itogi"),
        "B9a/reg": build_b9a_sql(AS_OF, from_docs=False),
        "B9a/docs": build_b9a_sql(AS_OF, from_docs=True),
        # Через сборщик (задача П1): текст B9b собирается из константы плюс литерал
        # границы «нулевой даты», и вторая редакция сборки разошлась бы с продуктивной.
        "B9b": build_b9b_sql(AS_OF),
        "turnovers": PLAN_TURNOVERS_QUERY.format(cut=""),
        "extract/balances plan": PLAN_BALANCES_QUERY,
        "extract/balances request": REQUEST_BALANCES_QUERY.format(cut=as_of_clause(AS_OF, "з")),
    }
    _KEYWORDS = {"JOIN", "LEFT", "WHERE", "ON", "GROUP", "AND", "UNION", "ORDER", "SELECT"}
    for name, sql in builders.items():
        for table in non_rollbackable:
            if f"[{table}]" not in sql:
                continue
            idx = sql.index(f"[{table}]") + len(f"[{table}]")
            after = sql[idx:].lstrip()
            word = re.match(r"(\w+)", after)
            alias = word.group(1) if word and word.group(1).upper() not in _KEYWORDS else ""
            if alias:
                assert alias not in _cut_aliases(sql), (
                    f"{name}: отсечка навешена на не-откатываемую таблицу {table} (алиас {alias}) — "
                    "снимок обнулится, агрегат потеряет бакеты текущего батча"
                )
            elif not any(f"[{t.name}]" in sql for t in BY_NAME.values() if t.rollbackable):
                # Таблица без алиаса; если в запросе НЕТ ни одной откатываемой таблицы, любая отсечка
                # относится к ней — значит её быть не должно вовсе (случай turnovers.py и
                # PLAN_BALANCES_QUERY).
                assert not _CUT_RE.search(sql), (
                    f"{name}: отсечка в запросе, читающем только не-откатываемую таблицу {table}"
                )
            # Оставшийся случай — не-откатываемая таблица без алиаса рядом с откатываемой в одном CTE
            # (`itogi_plus_delta`: снимок UNION ALL движения). Текстом их отсечки не различить, поэтому
            # он закрыт отдельными тестами `test_b6_snapshot_table_is_not_cut` и
            # `test_b6_upsert_aggregate_is_not_cut`, которые режут ровно нужный CTE.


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
