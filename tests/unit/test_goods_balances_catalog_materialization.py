"""Окно 143: материализация каталогов/анти-ключей домена фазой 1 (механика 139/КЗХ).

До окна `skl`/`dop`/`obl`/`rezpd`/`rozzd`/`zvd` были инлайн-CTE и пересобирались КАЖДЫМ fetch
веток — ветка 2 «Ост» РОЗН тратила 559,5–995,8 с на 247 501 строку (nested loops по CTE).
Теперь: один расчёт на домен в фазе 1 (`#tmp` + кластерные индексы), ветки читают `#tmp`.
Семантика дословна (контроль —REQ-3: живая сверка сумм старого/нового SQL в заморозке).
"""

from __future__ import annotations

import re

import pytest

from src.extract.sources import goods_balances_src as gbs

_CTE_REF = re.compile(r"(?:JOIN|FROM|CROSS JOIN) (?:skl|obl|rezpd|rozzd|zvd|dop)\b")
_MATERIAL = ("#skl", "#dop", "#obl", "#rezpd", "#rozzd", "#zvd")


def test_phase1_materializes_domain_catalog_once() -> None:
    """M1: каталоги домена — INTO #tmp фазы 1, с DROP-прологом и кластерными индексами."""
    for t in _MATERIAL:
        assert f"INTO {t}" in gbs._PHASE1, t
        assert f"IF OBJECT_ID('tempdb..{t}') IS NOT NULL DROP TABLE {t};" in gbs._PHASE1, t
    for ix, tbl in (
        ("IX_skl", "#skl"), ("IX_dop", "#dop"), ("IX_obl", "#obl"), ("IX_rezpd", "#rezpd"),
        ("IX_rozzd", "#rozzd"), ("IX_zvd", "#zvd"),
    ):
        assert f"CREATE CLUSTERED INDEX {ix} ON {tbl}" in gbs._PHASE1, ix
    # соединения #t2i×#skl по складу — индекс (образец IX_kzh_*, окно 139)
    assert "CREATE CLUSTERED INDEX IX_t2i ON #t2i (Склад, СерияНоменклатуры)" in gbs._PHASE1
    # счётчики фазы 1 несут новые таблицы (хронометраж/замер в логе прогона)
    for t in _MATERIAL:
        assert f"COUNT(*) FROM {t}" in gbs._PHASE1, t


def test_branches_read_materialized_catalog_not_inline_cte() -> None:
    """M2: ни одна группа веток не ссылается на CTE-каталоги — только на #tmp фазы 1."""
    for gname, arms, _ in gbs._GROUPS:
        full = gbs._group_sql(arms)
        bad = _CTE_REF.findall(full)
        assert not bad, f"{gname}: остались CTE-ссылки {bad}"
        assert full.count("DECLARE @nb_opt") == 1, gname
    b123 = gbs._B123  # окно 160: ветки «Ост» слиты, предикаты трёх веток дословны
    assert "FROM #obl WHERE nb IN (@nb_ret, @nb_ecom)" in b123
    assert "JOIN #skl s ON s.Ссылка = o.Склад" in b123
    assert "LEFT JOIN #rezpd z ON z.pod = s.Подразделение AND z.ser = o.СерияНоменклатуры" in b123
    assert "z.ser IS NULL" in b123  # окно 160: предикат общий (WHERE); семантика дословна
    assert "s.Наименование NOT LIKE N'%ответ%'" in b123  # предикат ветки не изменился


def test_tail_and_special_branches_use_materializations() -> None:
    """Хвост таб2 и спец-ветки: #skl/#dop/#rozzd/#zvd/#ser; живые CTE — только tek/shish
    (opt_h — проходной по #opt_h фазы 1, окно 160)."""
    assert "LEFT JOIN #skl s1 ON s1.Ссылка = t.sklad" in gbs._TAIL
    assert "LEFT JOIN #skl s2 ON s2.Ссылка = t.skladost" in gbs._TAIL
    assert "LEFT JOIN #dop d  ON d.Ссылка = t.sklad" in gbs._TAIL
    assert "LEFT JOIN #ser ser ON ser.Ссылка = t.ser" in gbs._TAIL  # окно 160: серии — #tmp
    assert "LEFT JOIN #rozzd w ON w.ser = o.СерияНоменклатуры" in gbs._B123
    # Окно 144: алиас обязателен — без него колонки zvd.* не биндятся (vivo 16.11, 42000);
    # окно 160: обе ветки «Резерв» слиты — алиас живёт в слитой ветке один раз
    assert "LEFT JOIN #zvd zvd ON zvd.req = rr.Заявка" in gbs._B67
    # shish/tek — малы, остаются живыми CTE (читают #skl, не живой справочник); opt_h —
    # проходной по #opt_h (окно 160: рекурсия материализована фазой 1)
    assert "SELECT Ссылка FROM #skl WHERE Ссылка = @shish OR Родитель = @shish" in gbs._CATALOG
    assert "SELECT Ссылка FROM #opt_h" in gbs._CATALOG
    assert not hasattr(gbs, "_AUX")  # _AUX удалён (окно 143): ключи — фаза 1


def _obl_into(phase1_sql: str) -> str:
    """Блок #obl фазы 1: сегмент от `INTO #obl` до точки с запятой (окно 150, nit review 147:
    три вызова одним методом вместо тройного split-литерала)."""
    return phase1_sql.split("INTO #obl", 1)[1].split(";", 1)[0]


def test_obl_is_union_of_three_nb_and_dop() -> None:
    """Область веток: склады трёх НБ ∪ ДопРозн (nb розницы); окно 147 — по одному складу
    на ключ (анти-соединение #dop со #skl-областью, сверка 135 класс А)."""
    obl = _obl_into(gbs._PHASE1)
    assert "SELECT Ссылка, nb FROM #skl WHERE nb IN (@nb_opt, @nb_ret, @nb_ecom)" in obl
    assert "SELECT d.Ссылка, @nb_ret AS nb" in obl
    # ДопРозн-подзапрос дословно перенесён (LIKE '%розн%'/' ТТ%'/секции, решение владельца №1)
    assert "s.Наименование LIKE N'%розн%'" in gbs._PHASE1
    assert "pp.Наименование LIKE N' ТТ%'" in gbs._PHASE1
    assert "s.Наименование LIKE N'%секц%'" in gbs._PHASE1


# --- Окно 147 (сверка 135, класс А): дедуп #obl — « ТТ»-секция ровно одной строкой -------------

def _require_obl_dedup(phase1_sql: str) -> None:
    """#obl: строки #skl (nb IN opt/ret/ecom) приоритетны; #dop добавляет только склады вне
    #skl-области — анти-соединение по Ссылка. Иначе оптовая « ТТ»-секция входит двумя строками
    (opt из #skl + ret из #dop) и ветки «Ост» ОПТ/РОЗН удваивают её массу."""
    obl = _obl_into(phase1_sql)
    assert "SELECT Ссылка, nb FROM #skl WHERE nb IN (@nb_opt, @nb_ret, @nb_ecom)" in obl
    assert "FROM #dop d" in obl, "#dop-ветка обязана остаться (ДопРозн, решение владельца №1)"
    assert "WHERE NOT EXISTS" in obl, "#dop обязан анти-соединяться со #skl-областью"
    assert "k.Ссылка = d.Ссылка" in obl, "анти-соединение именно по Ссылка"
    assert "k.nb IN (@nb_opt, @nb_ret, @nb_ecom)" in obl, "анти-ключ — вся #skl-область трёх НБ"


def test_obl_tt_section_enters_once_with_nb_opt() -> None:
    """Окно 147 / REQ-2: оптовая « ТТ»-секция (НБ=Опт, родитель « ТТ%», имя «%секц%») входит
    в #obl ровно одной строкой с nb=Опт — приоритет строки #skl (nb берётся из справочника =
    Опт), вторая строка от #dop исключена анти-соединением. Корень ×2 сверки 135: Ростов
    «Золотой Вавилон» — эталон движений 2 780,92 г, захват был 5 561,84 = ровно ×2."""
    _require_obl_dedup(gbs._PHASE1)


def test_obl_union_without_dedup_mutation_is_red() -> None:
    """Мутация M1 «вернули UNION без дедупа» — возврат ×2-класса, проверка обязана краснеть."""
    obl = _obl_into(gbs._PHASE1)
    dedup = (
        "    SELECT d.Ссылка, @nb_ret AS nb\n"
        "    FROM #dop d\n"
        "    WHERE NOT EXISTS (SELECT 1 FROM #skl k\n"
        "                      WHERE k.Ссылка = d.Ссылка\n"
        "                        AND k.nb IN (@nb_opt, @nb_ret, @nb_ecom))"
    )
    mutated_obl = obl.replace(dedup, "    SELECT Ссылка, @nb_ret AS nb FROM #dop", 1)
    assert mutated_obl != obl, "мутация не применилась"
    mutated = gbs._PHASE1.replace(obl, mutated_obl, 1)
    with pytest.raises(AssertionError):
        _require_obl_dedup(mutated)


# --- Окно 148 (сверка 135, контроль 18.11): дедуп #ust — одна строка установок на серию ------------


def _require_ust_dedup(phase1_sql: str) -> None:
    """#ust: одна строка на серию — максимальная дата, тай-брейк по ссылке документа.
    ТЧ УстановкаМестаХранения содержит многократные (серия, дата) (повторные строки,
    ссылки-дубли); _B8/_B9 джойнят #ust по ser внутри подзапроса и по (ser, d=MAX) снаружи —
    каждая лишняя строка #ust размножала строку транзитного остатка."""
    assert "WITH ust AS (" in phase1_sql, "#ust обязан строиться через CTE с ROW_NUMBER-дедупом (окно 148)"
    block = phase1_sql.partition("WITH ust AS (")[2].partition("WHERE rn = 1;")[0]
    assert "ROW_NUMBER() OVER (PARTITION BY t.СерияНоменклатуры" in block, "нумерация именно по серии"
    assert "ORDER BY u.Дата DESC, u.Ссылка DESC) AS rn" in block, (
        "первая строка — максимальная дата, тай-брейк — стойкий ключ (ссылка документа)")
    # Окно 150 (should-fix review 148): перенесённые предикаты пинятся тоже — рефакторинг
    # CTE с потерей фильтра не должен оставлять пин зелёным.
    assert "u.Проведен = 0x01" in block, "только проведённые установки (перенесённый предикат)"
    assert "t.AdmDeleted IS NULL" in block, "AdmDeleted-гигиена ТЧ установок (перенесённый предикат)"
    assert "FROM ust\nWHERE rn = 1;" in phase1_sql, "в #ust уходит ровно одна строка на серию (rn = 1)"


def test_ust_series_with_duplicate_install_rows_enters_transit_once() -> None:
    """Окно 148 / REQ-2: серия с несколькими строками установок (в т. ч. одной максимальной
    даты) входит в ветки транзита _B8 «Ост»/_B9 «Пути» ровно один раз — ROW_NUMBER по
    (d DESC, Ссылка DESC), фильтр rn = 1. Корень ×2-класса сверки 135 от 18.11: казанский
    транзит — 578 строк «Ост» на 27 серий (повторы до 338), Σ 5 629,58 г против эталона
    2 810,16 г. У 1С внешний уровень ОстТранз/ПутиТранз свёрнут СГРУППИРОВАТЬ ПО без
    агрегатов (неявный DISTINCT) — семантика «одна установка на серию» (docs/drafts/
    sverka-135-2026-11-18.md)."""
    _require_ust_dedup(gbs._PHASE1)


def test_ust_without_dedup_mutation_is_red() -> None:
    """Мутация M1 «вернули #ust без дедупа» (все строки ТЧ установок, как до окна 148) —
    возврат фан-аута транзита, проверка обязана краснеть."""
    start = gbs._PHASE1.index("WITH ust AS (")
    end = gbs._PHASE1.index("WHERE rn = 1;", start) + len("WHERE rn = 1;")
    block = gbs._PHASE1[start:end]
    plain = (
        f"SELECT t.СерияНоменклатуры AS ser, u.Дата AS d, u.КонтрагентСклад AS ks, dv.ВидДоговора AS vid\n"
        f"INTO #ust\n"
        f"FROM {gbs._USTT} t\n"
        f"JOIN {gbs._UST} u ON u.Ссылка = t.Ссылка AND u.Проведен = 0x01\n"
        f"LEFT JOIN {gbs._ZAV} zv ON zv.Ссылка = u.ДокументОснование\n"
        f"LEFT JOIN {gbs._DOG} dv ON dv.Ссылка = zv.ДоговорКонтрагента\n"
        f"WHERE t.AdmDeleted IS NULL;"
    )
    mutated = gbs._PHASE1.replace(block, plain, 1)
    assert mutated != gbs._PHASE1, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_ust_dedup(mutated)


def test_ust_dedup_proveden_predicate_mutation_is_red() -> None:
    """Окно 150 (should-fix review 148): мутация «снят перенесённый предикат Проведен» —
    в #ust ушли бы непроведённые установки, пин дедупа обязан краснеть."""
    mutated = gbs._PHASE1.replace("AND u.Проведен = 0x01", "AND 1 = 1", 1)
    assert mutated != gbs._PHASE1, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_ust_dedup(mutated)


def test_ust_dedup_admdeleted_predicate_mutation_is_red() -> None:
    """Окно 150 (should-fix review 148): мутация «снят перенесённый предикат AdmDeleted ТЧ» —
    в #ust ушли бы удалённые строки ТЧ, пин дедупа обязан краснеть."""
    mutated = gbs._PHASE1.replace("WHERE t.AdmDeleted IS NULL", "WHERE 1 = 1", 1)
    assert mutated != gbs._PHASE1, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_ust_dedup(mutated)
