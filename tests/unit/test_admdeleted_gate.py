"""Гейт `AdmDeleted` — логика проверки и прогон по продуктивным запросам (FR-018).

Здесь схема задана снимком замера, поэтому тест работает без БД. Живая сверка снимка со схемой —
`tests/integration/test_admdeleted_gate.py`: если BI добавит колонку новой таблице, расхождение
обнаружится там, а не «когда-нибудь».
"""

from __future__ import annotations

from datetime import datetime

import pytest

from src.reconcile.admdeleted_gate import check_queries, check_query, referenced_tables

AS_OF = datetime(2026, 8, 14, 9, 0, 0)

# Снимок схемы BI 2026-08-14 (INFORMATION_SCHEMA): у КАКИХ таблиц есть колонка `AdmDeleted`.
# Шапок документов и справочников здесь нет — и это факт схемы, а не упущение.
TABLES_WITH_ADMDELETED: frozenset[str] = frozenset(
    {
        "Документы.Заявка.Товары",
        "Документы.План.Товары",
        "Документы.КорректировкаЗаявки.Товары",
        "Документы.РезервированиеТоваровСоСклада.Товары",
        # --- Фича 007 (grain balances): таблицы товарного домена (замер схемы 2026-11-09) ---
        "РегистрыНакопления.ТоварыНаСкладах2.Итоги",
        "РегистрыНакопления.ТоварыВПути.Итоги",
        "РегистрыНакопления.Продажи",
        "Документы.РеализацияТоваровУслуг.Товары",
        "Документы.УстановкаМестаХраненияСерийНоменклатуры.Товары",
        "Документы.УстановкаМестаХраненияСерийНоменклатуры.Товары",
        "РегистрыНакопления.ОстаткиЗаявок",
        "РегистрыНакопления.ОстаткиЗаявок.Итоги",
        "РегистрыНакопления.ОстаткиПланов.Итоги",
        "РегистрыНакопления.РазмещениеВПланы.Обороты",
        "РегистрыНакопления.РезервированиеТоваровСоСклада",
    # Окно 145: движения Т2/ТПИ — новые источники фазы 1 (колонка AdmDeleted есть, замер cols145)
    "РегистрыНакопления.ТоварыНаСкладах2",
    "РегистрыНакопления.ТоварыВПути",
        "Справочники.Номенклатура_РазмерыИзделия",
        "Справочники.ДополнительныеРеквизитыДокументов_ДополнительныеРеквизиты",
        # --- Фича 008 (grain sales): ДР реализаций — переопределитель Подразделения ветки 1
        # (замер схемы 27.11; фильтр `dr.AdmDeleted IS NULL` — в ON-джойне sales_src) ---
        "Документы.РеализацияТоваровУслуг.ДополнительныеРеквизиты",
    }
)


def production_queries() -> dict[str, str]:
    """Тексты продуктивных запросов — то, что реально уходит в БД.

    Список не ограничен блоками `#таб` (окно 102). `RESERVATIONS_QUERY` блоком не является — он
    ставит булев `has_reservation` в конвейере US2, — но читает `.Товары`, то есть таблицу с
    колонкой `AdmDeleted`, и ровно поэтому пропуск фильтра в нём жил незамеченным: гейт был написан,
    работал и молчал, потому что этого запроса ему не давали.
    """
    from src.extract.corrections import CORRECTIONS_QUERY
    from src.extract.plans import PLANS_QUERY
    from src.extract.requests import REQUESTS_QUERY
    from src.extract.turnovers import PLAN_TURNOVERS_QUERY
    from src.extract.reservations import build_reservations_sql
    from src.extract.sources.balances_src import build_balances_sql
    from src.extract.sources.plan_balances_src import build_b9a_sql, build_b9b_sql
    from src.extract.sources.sales_src import build_sales_sql

    return {
        "B6/itogi": build_balances_sql(AS_OF, placement_from_docs=False, request_source="itogi"),
        "B6/moves": build_balances_sql(AS_OF, placement_from_docs=False, request_source="moves"),
        "B6/docs": build_balances_sql(AS_OF, placement_from_docs=True, request_source="itogi"),
        "B9a/reg": build_b9a_sql(AS_OF, from_docs=False),
        "B9a/docs": build_b9a_sql(AS_OF, from_docs=True),
        # Через сборщик, а не `.format()` по месту: текст B9b собирается из константы плюс
        # литерал границы «нулевой даты» (задача П1), и вторая редакция сборки разошлась бы с
        # продуктивной молча — этот тест перестал бы проверять то, что уходит в БД.
        "B9b": build_b9b_sql(AS_OF),
        "резерв/has_reservation": build_reservations_sql(AS_OF),
        # Окно 133, №4/Г1: US-выгрузки этапа 1 и выгрузка корректировок читают те же `.Товары`
        # и регистр оборотов, но в списке гейта не стояли — мягко удалённые строки попадали в
        # выгрузку (находка №4 реестра). Формат без отсечки: гейт адресует текст запроса,
        # отсечка меняет только хвост WHERE.
        "US1/plans": PLANS_QUERY.format(cut=""),
        "US2/requests": REQUESTS_QUERY.format(cut=""),
        "US3/turnovers": PLAN_TURNOVERS_QUERY.format(cut=""),
        "US2/corrections": CORRECTIONS_QUERY.format(cut_qual="", cut_main=""),
        # Фича 008 (grain sales): батч 4 веток — читает Продажи и ДР (обе с AdmDeleted,
        # фильтры в WHERE/ON); гейту запрос обязан быть дан явно, иначе фильтр жил бы
        # незамеченным (тот же урок, что резерв/US-выгрузки, окна 102/133).
        "sales": build_sales_sql(),
    }


# --- Логика проверки -------------------------------------------------------------------------------

def test_alias_is_not_taken_from_a_keyword() -> None:
    """`[T] JOIN ...` не должен дать алиас «JOIN» — иначе гейт искал бы `JOIN.AdmDeleted`."""
    sql = "FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] JOIN x ON 1=1"
    assert ("Документы.План.Товары", "") in referenced_tables(sql)


def test_missing_filter_is_reported() -> None:
    sql = "SELECT * FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt WHERE pt.Номер > 1"
    violations = check_query("q", sql, TABLES_WITH_ADMDELETED)
    assert [v.table for v in violations] == ["Документы.План.Товары"]
    assert "pt.AdmDeleted IS NULL" in str(violations[0])


def test_present_filter_passes() -> None:
    sql = (
        "SELECT * FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt "
        "WHERE pt.AdmDeleted IS NULL"
    )
    assert check_query("q", sql, TABLES_WITH_ADMDELETED) == []


def test_table_without_the_column_is_not_required_to_filter() -> None:
    """У `Справочники.АналитическиеГруппы` колонки нет — требовать фильтр значило бы ронять прогон."""
    sql = "SELECT Код FROM bigsoft5_bi_storage.dbo.[Справочники.АналитическиеГруппы]"
    assert check_query("q", sql, TABLES_WITH_ADMDELETED) == []


def test_unaliased_table_is_not_covered_by_a_neighbours_filter() -> None:
    """Фильтр соседней таблицы не защищает обращение без алиаса.

    **Найдено на code-review:** `"AdmDeleted IS NULL"` входит подстрокой в `зт.AdmDeleted IS NULL`,
    поэтому прежняя проверка засчитывала чужой фильтр и молчала.
    """
    sql = (
        "FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок.Итоги] "
        "JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] зт ON 1=1 "
        "WHERE зт.AdmDeleted IS NULL"
    )
    violations = check_query("q", sql, TABLES_WITH_ADMDELETED)
    assert [v.table for v in violations] == ["РегистрыНакопления.ОстаткиЗаявок.Итоги"]


def test_unaliased_filter_is_accepted_when_present() -> None:
    sql = (
        "FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок.Итоги] "
        "WHERE AdmDeleted IS NULL"
    )
    assert check_query("q", sql, TABLES_WITH_ADMDELETED) == []


def test_similar_alias_does_not_count_as_filter() -> None:
    """`zt.AdmDeleted IS NULL` не должен засчитываться за `t.AdmDeleted IS NULL`."""
    sql = (
        "FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] t "
        "JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] zt ON 1=1 "
        "WHERE zt.AdmDeleted IS NULL"
    )
    assert [v.alias for v in check_query("q", sql, TABLES_WITH_ADMDELETED)] == ["t"]


def test_filter_of_another_alias_does_not_count() -> None:
    """Фильтр по соседнему алиасу не защищает эту таблицу — именно так дефект и прячется."""
    sql = (
        "FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt "
        "JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] zt ON zt.Ссылка = pt.Заявка "
        "WHERE pt.AdmDeleted IS NULL"
    )
    assert [v.alias for v in check_query("q", sql, TABLES_WITH_ADMDELETED)] == ["zt"]


# --- Резервирование: фильтр доказан красным (окно 102) ---------------------------------------------

def test_the_reservations_filter_is_proven_red() -> None:
    """Снятие `rt.AdmDeleted IS NULL` из текста запроса обязано дать нарушение ИМЕННО на `.Товары`.

    Проверка «в тексте есть подстрока» доказывала бы только саму себя. Здесь мутация вносится в
    продуктивную константу, а утверждается точный адрес нарушения — таблица И алиас: фильтр соседа
    (`AdmDeleted IS NULL` без префикса) под этот адрес не подойдёт, и красный не может прийти от
    соседнего правила.

    Шапка `Документы.РезервированиеТоваровСоСклада` в ожидаемом списке отсутствует намеренно:
    колонки `AdmDeleted` у неё нет (снимок схемы выше), и требование «добавь фильтр на шапку»
    невыполнимо — на Ш10 оно выдавалось дважды.
    """
    from src.extract.reservations import RESERVATIONS_QUERY

    mutated = RESERVATIONS_QUERY.replace(" AND rt.AdmDeleted IS NULL", "", 1)
    assert mutated != RESERVATIONS_QUERY, (
        "мутация не применилась — тест был бы зелёным по построению, а не по существу"
    )
    violations = check_query("резерв/has_reservation", mutated, TABLES_WITH_ADMDELETED)
    assert [(v.table, v.alias) for v in violations] == [
        ("Документы.РезервированиеТоваровСоСклада.Товары", "rt")
    ]


def test_the_reservations_query_passes_the_gate_as_written() -> None:
    """Обратная сторона той же проверки: без мутации нарушений нет."""
    from src.extract.reservations import build_reservations_sql

    assert check_query(
        "резерв/has_reservation", build_reservations_sql(AS_OF), TABLES_WITH_ADMDELETED
    ) == []


# --- US-выгрузки этапа 1: фильтр доказан красным (окно 133, №4/Г1) ---------------------------------

def test_the_plans_filter_is_proven_red() -> None:
    """US1: снятие `pt.AdmDeleted IS NULL` из выгрузки планов обязано дать нарушение точно на
    `Документы.План.Товары` (та же форма доказательства, что у резерва)."""
    from src.extract.plans import PLANS_QUERY

    mutated = PLANS_QUERY.replace(" AND pt.AdmDeleted IS NULL", "", 1)
    assert mutated != PLANS_QUERY, "мутация не применилась — тест был бы зелёным по построению"
    violations = check_query("US1/plans", mutated.format(cut=""), TABLES_WITH_ADMDELETED)
    assert [(v.table, v.alias) for v in violations] == [("Документы.План.Товары", "pt")]


def test_the_requests_filter_is_proven_red() -> None:
    """US2: снятие `rt.AdmDeleted IS NULL` — нарушение точно на `Документы.Заявка.Товары`."""
    from src.extract.requests import REQUESTS_QUERY

    mutated = REQUESTS_QUERY.replace(" AND rt.AdmDeleted IS NULL", "", 1)
    assert mutated != REQUESTS_QUERY, "мутация не применилась — тест был бы зелёным по построению"
    violations = check_query("US2/requests", mutated.format(cut=""), TABLES_WITH_ADMDELETED)
    assert [(v.table, v.alias) for v in violations] == [("Документы.Заявка.Товары", "rt")]


def test_the_turnovers_filter_is_proven_red() -> None:
    """US3: снятие `AdmDeleted IS NULL` (обращение к регистру без алиаса) — нарушение точно на
    `РегистрыНакопления.РазмещениеВПланы.Обороты`; фильтры соседей не засчитываются."""
    from src.extract.turnovers import PLAN_TURNOVERS_QUERY

    mutated = PLAN_TURNOVERS_QUERY.replace(" AND AdmDeleted IS NULL", "", 1)
    assert mutated != PLAN_TURNOVERS_QUERY, "мутация не применилась — тест был бы зелёным по построению"
    violations = check_query("US3/turnovers", mutated.format(cut=""), TABLES_WITH_ADMDELETED)
    assert [(v.table, v.alias) for v in violations] == [
        ("РегистрыНакопления.РазмещениеВПланы.Обороты", "")
    ]


def test_the_corrections_filters_are_proven_red() -> None:
    """US2/корректировки (Г1): у запроса ДВА чтения с колонкой `AdmDeleted` — qual (`зт`) и main
    (`кт`); каждое снимается отдельной мутацией и даёт нарушение точным адресом."""
    from src.extract.corrections import CORRECTIONS_QUERY

    sql = CORRECTIONS_QUERY.format(cut_qual="", cut_main="")
    m_qual = sql.replace(" AND зт.AdmDeleted IS NULL", "", 1)
    assert m_qual != sql, "мутация qual не применилась"
    assert [(v.table, v.alias) for v in check_query("US2/corrections", m_qual, TABLES_WITH_ADMDELETED)] == [
        ("Документы.Заявка.Товары", "зт")
    ]
    m_main = sql.replace(" AND кт.AdmDeleted IS NULL", "", 1)
    assert m_main != sql, "мутация main не применилась"
    assert [(v.table, v.alias) for v in check_query("US2/corrections", m_main, TABLES_WITH_ADMDELETED)] == [
        ("Документы.КорректировкаЗаявки.Товары", "кт")
    ]


# --- Прогон по продуктивным запросам ---------------------------------------------------------------

def test_production_queries_filter_soft_deleted_rows() -> None:
    violations = check_queries(production_queries(), TABLES_WITH_ADMDELETED)
    assert not violations, "\n".join(str(v) for v in violations)


@pytest.mark.parametrize("name", sorted(production_queries()))
def test_every_production_query_touches_a_guarded_table(name: str) -> None:
    """Страховка от «зелёного гейта на пустом месте»: запрос обязан читать хотя бы одну такую таблицу."""
    sql = production_queries()[name]
    guarded = {t for t, _ in referenced_tables(sql) if t in TABLES_WITH_ADMDELETED}
    assert guarded, f"{name} не читает ни одной таблицы с AdmDeleted — проверка была бы пустой"


def test_the_ab_probe_removes_the_productive_filter() -> None:
    """Константа `FILTER` живого A/B дословно входит в продуктивный текст запроса.

    Проверка ЧИСТО ТЕКСТОВАЯ, поэтому живёт здесь, в наборе кода, гейтящем MR (окно 103, группа D).
    Раньше она стояла в `tests/integration/test_reservations_soft_delete.py` под маркером
    `data_dependent` — то есть вне набора, который гейтит MR, и вне прогона, которым сдают правку:
    расхождение константы с продуктивным текстом дошло бы до владельца набора данных, а не до
    автора правки. Ирония в том, что предмет проверки — именно защита от расхождения.

    Разойдись `FILTER` с текстом — A/B «до» перестал бы отличаться от «после», и все три
    утверждения того модуля стали бы тождествами: сравнение текста самого с собой.
    """
    from src.extract.reservations import RESERVATIONS_QUERY
    from tests.integration.test_reservations_soft_delete import FILTER

    assert FILTER in RESERVATIONS_QUERY, (
        f"константа FILTER={FILTER!r} не входит в RESERVATIONS_QUERY — A/B живого прогона снимал бы "
        "фильтр со своей копии текста, а не с продуктивной, и сравнивал бы текст сам с собой"
    )
