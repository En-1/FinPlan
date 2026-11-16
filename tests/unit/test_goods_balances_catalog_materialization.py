"""Окно 143: материализация каталогов/анти-ключей домена фазой 1 (механика 139/КЗХ).

До окна `skl`/`dop`/`obl`/`rezpd`/`rozzd`/`zvd` были инлайн-CTE и пересобирались КАЖДЫМ fetch
веток — ветка 2 «Ост» РОЗН тратила 559,5–995,8 с на 247 501 строку (nested loops по CTE).
Теперь: один расчёт на домен в фазе 1 (`#tmp` + кластерные индексы), ветки читают `#tmp`.
Семантика дословна (контроль —REQ-3: живая сверка сумм старого/нового SQL в заморозке).
"""

from __future__ import annotations

import re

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
    """M2: ни одна ветка не ссылается на CTE-каталоги — только на #tmp фазы 1."""
    for name, body in gbs._BRANCHES:
        full = gbs._branch_sql(body)
        bad = _CTE_REF.findall(full)
        assert not bad, f"{name}: остались CTE-ссылки {bad}"
        assert full.count("DECLARE @nb_opt") == 1, name
    b2 = dict(gbs._BRANCHES)["«Ост» РОЗН"]
    assert "FROM #obl WHERE nb IN (@nb_ret, @nb_ecom)" in b2
    assert "JOIN #skl s ON s.Ссылка = o.Склад" in b2
    assert "LEFT JOIN #rezpd z ON z.pod = s.Подразделение AND z.ser = o.СерияНоменклатуры" in b2
    assert "AND z.ser IS NULL" in b2  # семантика анти-соединения дословна (REQ-2)
    assert "s.Наименование NOT LIKE N'%ответ%'" in b2  # предикат ветки не изменился


def test_tail_and_special_branches_use_materializations() -> None:
    """Хвост таб2 и спец-ветки: #skl/#dop/#rozzd/#zvd, CTE-остались только tek/shish/opt_h."""
    assert "LEFT JOIN #skl s1 ON s1.Ссылка = t.sklad" in gbs._TAIL
    assert "LEFT JOIN #skl s2 ON s2.Ссылка = t.skladost" in gbs._TAIL
    assert "LEFT JOIN #dop d  ON d.Ссылка = t.sklad" in gbs._TAIL
    assert "LEFT JOIN #rozzd w ON w.ser = o.СерияНоменклатуры" in dict(gbs._BRANCHES)["«Ост» РОЗН «%ответ%»"]
    # Окно 144: алиас обязателен — без него колонки zvd.* не биндятся (vivo 16.11, 42000)
    assert "LEFT JOIN #zvd zvd ON zvd.req = rr.Заявка" in dict(gbs._BRANCHES)["«Резерв» главная"]
    assert "LEFT JOIN #zvd zvd ON zvd.req = rr.Заявка" in dict(gbs._BRANCHES)["«Резерв» доп ОПТ"]
    # shish/opt_h/tek — малы, остаются CTE (читают #skl, не живой справочник)
    assert "SELECT Ссылка FROM #skl WHERE Ссылка = @shish OR Родитель = @shish" in gbs._CATALOG
    assert not hasattr(gbs, "_AUX")  # _AUX удалён (окно 143): ключи — фаза 1


def test_obl_is_union_of_three_nb_and_dop() -> None:
    """Область веток дословна: склады трёх НБ UNION ДопРозн (nb розницы), дедуп UNION'ом."""
    assert "SELECT Ссылка, nb FROM #skl WHERE nb IN (@nb_opt, @nb_ret, @nb_ecom)" in gbs._PHASE1
    assert "SELECT Ссылка, @nb_ret AS nb FROM #dop" in gbs._PHASE1
    # ДопРозн-подзапрос дословно перенесён (LIKE '%розн%'/' ТТ%'/секции, решение владельца №1)
    assert "s.Наименование LIKE N'%розн%'" in gbs._PHASE1
    assert "pp.Наименование LIKE N' ТТ%'" in gbs._PHASE1
    assert "s.Наименование LIKE N'%секц%'" in gbs._PHASE1
