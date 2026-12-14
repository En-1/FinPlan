"""Окно 160 (М4-пачка, кандидаты (1)+(3) §12): материализация #ser/#opt_h, индексы, группы веток.

До окна: живой `_SER` (СерииНоменклатуры, 34,4 млн строк) джойнился каждым fetch веток и хвостом
таб2; рекурсивный CTE `opt_h` пересобирался каждым fetch (10×) и фазой 1; у `#tpi`/`#rez` не было
кластерных индексов (гипотеза деградации ветки 6 поезда 3.12: 553,6 с из 895,8 — нестабильный
план `#t2i`×`#rez`); ветки читали общие входы по отдельности; время фазы 1 не логировалось.
Семантика слитых веток: дизъюнкции непересекающихся, инвариантных ключам GROUP BY предикатов
(живой контроль байт-в-байт — заморозка 160). Механика пинов/мутаций — окна 143–145.

КРУГ 2 (волна правки, дефект слияния scale — OPEN-пункт круга 1): транзит «Пути» (ветка 9)
вернулся ОТДЕЛЬНОЙ группой: UNION ALL numeric(38,0) (SUM(#tpi.qty) веток 4–5) ∪
numeric(8,3) (ISNULL(#ser.Вес,0)) даёт precision 41 > 38 → SQL Server срезает scale до 0,
веса серии округляются до целых (+7,00 г на 561 строку ПутиТранз); CAST-выравнивание в
numeric(38,3) меняло бы байты/значения 10 484 pcs-строк — единственный вариант с
критерием 1 (байт-в-байт) — дословный тип отдельного fetch (tmp/probe_types.py).
"""

from __future__ import annotations

import re

import pytest

from src.extract.sources import goods_balances_src as gbs

_MERGE_MATERIAL = ("#ser", "#opt_h")


def _ser_keys_require(phase1_sql: str) -> None:
    """Ключи #ser — объединение серий агрегатов фазы 1: #t2i/#tpi/#rez/#kzh_real."""
    ser = phase1_sql.split("INTO #ser", 1)[1].split(";", 1)[0]
    for piece in (
        "SELECT СерияНоменклатуры AS ser FROM #t2i",
        "SELECT СерияНоменклатуры FROM #tpi",
        "SELECT СерияНоменклатуры FROM #rez",
        "SELECT ser FROM #kzh_real",
    ):
        assert piece in ser, piece
    assert ser.count("UNION") == 3, "дедуп ключей — UNION, не UNION ALL"
    assert f"JOIN {gbs._SER} s ON s.Ссылка = k.ser" in ser, "одна проходка живого _SER"


def _require_indexes(phase1_sql: str) -> None:
    """REQ-3: кластерные индексы #tpi/#rez (образец IX_t2i — единственный до окна)."""
    assert "CREATE CLUSTERED INDEX IX_tpi ON #tpi (СкладПолучатель, СерияНоменклатуры)" in phase1_sql
    assert "CREATE CLUSTERED INDEX IX_rez ON #rez (СерияНоменклатуры, Склад)" in phase1_sql


# --- REQ-1: материализация #ser/#opt_h фазой 1 ------------------------------------------------------


def test_phase1_materializes_ser_and_opt_h_once() -> None:
    """M1 (механика 143): #ser/#opt_h — INTO #tmp фазы 1, DROP-пролог, индексы, счётчики."""
    for t in _MERGE_MATERIAL:
        assert f"INTO {t}" in gbs._PHASE1, t
        assert f"IF OBJECT_ID('tempdb..{t}') IS NOT NULL DROP TABLE {t};" in gbs._PHASE1, t
        assert f"COUNT(*) FROM {t}" in gbs._PHASE1, t
    assert "CREATE CLUSTERED INDEX IX_ser ON #ser (Ссылка)" in gbs._PHASE1
    assert "CREATE CLUSTERED INDEX IX_opt_h ON #opt_h (Ссылка)" in gbs._PHASE1
    # рекурсия исполняется ровно один раз — фазой 1; каталог веток — проходной CTE по #tmp
    assert gbs._PHASE1.count("JOIN opt_h h ON k.Родитель = h.Ссылка") == 1
    assert "JOIN opt_h h ON k.Родитель = h.Ссылка" not in gbs._CATALOG
    assert "SELECT Ссылка FROM #opt_h" in gbs._CATALOG
    # оба потребителя иерархии читают один #opt_h (гейт таб2 + #kzh_sales)
    assert "AND pr.Контрагент IN (SELECT Ссылка FROM #opt_h)" in gbs._PHASE1


def test_ser_keys_are_exactly_branch_join_keys() -> None:
    """Ключи #ser — серии агрегатов #t2i/#tpi/#rez/#kzh_real: ровно те, к которым джойнятся
    ветки «Резерв»/транзиты/КЗХ и хвост таб2; NULL-серий в источниках нет (замер 12.11)."""
    _ser_keys_require(gbs._PHASE1)


def test_ser_union_keys_mutation_is_red() -> None:
    """Мутация «из ключей #ser выпал #kzh_real» — серии ветки 10 теряют Вес/Владелец; пин
    покрытия ключей обязан краснеть."""
    mutated = gbs._PHASE1.replace("    UNION\n    SELECT ser FROM #kzh_real\n", "", 1)
    assert mutated != gbs._PHASE1, "мутация не применилась"
    with pytest.raises(AssertionError):
        _ser_keys_require(mutated)


def _require_no_live_ser(body: str) -> None:
    assert gbs._SER not in body, "живой _SER в теле ветки (окно 160 убрало 10× джойны)"
    assert "LEFT JOIN #ser ser" in body


def test_live_series_joins_replaced_by_tmp_ser() -> None:
    """Ветки, хвост и зеркало КЗХ джойнят #ser, не живой _SER (34,4 млн строк × 10 fetch)."""
    for gname, arms, _ in gbs._GROUPS:
        full = gbs._group_sql(arms)
        assert gbs._SER not in full, f"{gname}: живой _SER в группе веток"
    _require_no_live_ser(gbs._B9)
    assert "LEFT JOIN #ser ser2" in gbs._B8
    _require_no_live_ser(gbs._B10)
    _require_no_live_ser(gbs._KZH_NULLKS_COUNT)
    assert "LEFT JOIN #ser ser ON ser.Ссылка = t.ser" in gbs._TAIL
    # сама _SER читается фазой 1 один раз — материализация ключей серий
    assert gbs._PHASE1.count(f"JOIN {gbs._SER} s") == 1


def test_ser_live_join_mutation_is_red() -> None:
    """Мутация «в транзите «Пути» вернули живой _SER» — возврат 10× джойнов 34-млн таблицы."""
    mutated = gbs._B9.replace("LEFT JOIN #ser ser", f"LEFT JOIN {gbs._SER} ser", 1)
    assert mutated != gbs._B9, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_no_live_ser(mutated)


# --- REQ-3: кластерные индексы #tpi/#rez -------------------------------------------------------------


def test_clustered_indexes_on_tpi_and_rez() -> None:
    _require_indexes(gbs._PHASE1)


def test_rez_index_mutation_is_red() -> None:
    """Мутация «индекс #rez снят» — возврат нестабильного плана ветки 6; пин обязан краснеть."""
    mutated = gbs._PHASE1.replace(
        "CREATE CLUSTERED INDEX IX_rez ON #rez (СерияНоменклатуры, Склад);\n", "", 1)
    assert mutated != gbs._PHASE1, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_indexes(mutated)


# --- REQ-2: слияние веток в группы с общим входом ----------------------------------------------------


def test_groups_merge_branches_by_common_input() -> None:
    """5 групп по общему входу (#t2i / #tpi / #tpi / #t2i×#rez / КЗХ); одноформенные ветки
    слиты одним запросом; транзит «Ост» — член UNION группы «Ост», транзит «Пути» —
    ОТДЕЛЬНАЯ группа (круг 2: типы UNION режут scale — см. ниже)."""
    assert [g[0] for g in gbs._GROUPS] == [
        "«Ост» + транзит «Ост»", "«Пути»", "«Пути» транзит (ПутиТранз)", "«Резерв»", "ПутиКЗХ",
    ]
    arms = {g[0]: g[1] for g in gbs._GROUPS}
    assert arms["«Ост» + транзит «Ост»"] == (gbs._B123, gbs._B8)
    assert arms["«Пути»"] == (gbs._B45,)
    assert arms["«Пути» транзит (ПутиТранз)"] == (gbs._B9,)
    assert arms["«Резерв»"] == (gbs._B67,)
    assert arms["ПутиКЗХ"] == (gbs._B10,)
    for gname, group_arms, _ in gbs._GROUPS:
        sql = gbs._group_sql(group_arms)
        assert sql.count("\n    UNION ALL\n") == len(group_arms) - 1, gname
    # тела неслиженных веток не изменились (транзиты и КЗХ — дословно)
    assert "CROSS JOIN tek" in gbs._B8
    assert "MAX(u.d) AS d" in gbs._B8 and "MAX(u.d) AS d" in gbs._B9


def _require_ost_merge_disjuncts(body: str) -> None:
    """Слитая ветка «Ост»: анти-соединение резерва ОБЩЕЕ (до дизъюнкции); три дизъюнкта —
    дословные предикаты веток; дедуп ОстДляПроверки (w.ser IS NULL) — только в «%ответ%»."""
    assert "WHERE z.ser IS NULL\n      AND (" in body, "анти-соединение резерва обязано быть общим"
    assert body.count("o.Склад IN (SELECT Ссылка FROM #obl") == 3, "три дизъюнкта трёх веток"
    assert "s.Наименование NOT LIKE N'%транз%'" in body
    assert "s.Наименование NOT LIKE N'%клейм%'" in body
    assert "s.Наименование NOT LIKE N'%ответ%'" in body
    otvet = body.split("s.Наименование LIKE N'%ответ%'", 1)[1].split(")", 1)[0]
    assert "w.ser IS NULL" in otvet, "дедуп ОстДляПроверки — только в дизъюнкте «%ответ%»"
    assert "GROUP BY o.Склад, o.СерияНоменклатуры, o.Номенклатура" in body


def test_ost_merge_disjuncts_pinned() -> None:
    _require_ost_merge_disjuncts(gbs._B123)


def test_ost_merge_dedup_mutation_is_red() -> None:
    """Мутация «снят w.ser IS NULL» — ветка «%ответ%» выпускает проверенные серии (сверка 135);
    пин дизъюнктов обязан краснеть."""
    mutated = gbs._B123.replace("            AND w.ser IS NULL)\n", ")\n", 1)
    assert mutated != gbs._B123, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_ost_merge_disjuncts(mutated)


def _require_rezerv_merge_disjuncts(body: str) -> None:
    """Слитые ветки «Резерв»: общий вход (JOIN-набор обеих веток дословен), rr.ost > 0 — общий
    фильтр, два непересекающихся дизъюнкта (главная / доп ОПТ), GROUP BY исходный."""
    assert "WHERE rr.ost > 0\n      AND (" in body, "фильтр живых остатков обязан быть общим"
    assert "JOIN #rez rr ON rr.СерияНоменклатуры = o.СерияНоменклатуры" in body
    assert "JOIN #skl rs ON rs.Ссылка = rr.Склад AND rs.Подразделение = s.Подразделение" in body
    assert "LEFT JOIN #ser ser ON ser.Ссылка = rr.СерияНоменклатуры" in body
    assert "LEFT JOIN #zvd zvd ON zvd.req = rr.Заявка" in body
    assert (
        "(o.Склад IN (SELECT Ссылка FROM #obl WHERE nb = @nb_opt)\n"
        "            OR rr.КонтрагентСклад IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret, @nb_ecom)))"
        in body
    ), "дизъюнкт главной ветки дословен"
    assert "s.nb <> @nb_opt" in body, "дизъюнкт доп ОПТ: НБ склада <> Опт"
    assert "rr.КонтрагентСклад IN (SELECT Ссылка FROM #skl WHERE nb = @nb_opt)" in body
    assert "SUM(ISNULL(ser.Вес, 0)) AS qty" in body
    assert (
        "GROUP BY rr.КонтрагентСклад, o.Склад, rr.СерияНоменклатуры, rr.Номенклатура, zvd.vid,\n"
        "             rr.ДокументРезервирования" in body
    )


def test_rezerv_merge_disjuncts_pinned() -> None:
    _require_rezerv_merge_disjuncts(gbs._B67)


def test_rezerv_merge_overlap_mutation_is_red() -> None:
    """Мутация «s.nb <> @nb_opt ослаблен до 1 = 1» — дизъюнкты пересекаются: строки, где склад
    НЕ-Опт и контрагент-склад Опт, посчитались бы дважды (UNION ALL исходника не дублировал —
    ветки были непересекающиеся); пин обязан краснеть."""
    mutated = gbs._B67.replace("s.nb <> @nb_opt", "1 = 1", 1)
    assert mutated != gbs._B67, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_rezerv_merge_disjuncts(mutated)


def _require_puti_ret_disjunct_clean(body: str) -> None:
    """РОЗН-дизъюнкт слитой ветки «Пути» — без фильтров наименований (дословно, ~429–453
    ЕДИНОГО; первичный пин — test_goods_balances_src._require_puti_rozn)."""
    assert "i.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret" in body, "у РОЗН-дизъюнкта пропала его область"
    ret = body.split("i.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret", 1)[1].split("GROUP BY", 1)[0]
    assert "Наименование" not in ret, "у «Пути» РОЗН не должно быть фильтров наименований"


def test_puti_merge_disjuncts_pinned() -> None:
    """Слитая ветка «Пути»: РОЗН-дизъюнкт — отдельный операнд OR без фильтров наименований
    (дословно); ОПТ-дизъюнкт — в скобке с четырьмя NOT LIKE; JOIN #skl общий (тотален)."""
    assert (
        "OR i.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret, @nb_ecom))\n"
        "    GROUP BY" in gbs._B45
    ), "РОЗН-дизъюнкт — голая область без фильтров, сразу перед GROUP BY"
    _require_puti_ret_disjunct_clean(gbs._B45)
    opt = gbs._B45.split("WHERE (", 1)[1].split("OR i.СкладПолучатель", 1)[0]
    assert opt.count("NOT LIKE") == 4, "четыре фильтра ОПТ-дизъюнкта дословны"


def test_puti_merge_ret_filters_mutation_is_red() -> None:
    """Мутация «в РОЗН-дизъюнкт занесён фильтр транз» — у РОЗН фильтров нет дословно; пин
    чистоты РОЗН-дизъюнкта обязан краснеть."""
    mutated = gbs._B45.replace(
        "OR i.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret, @nb_ecom))\n    GROUP BY",
        "OR (i.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret, @nb_ecom))\n"
        "        AND s.Наименование NOT LIKE N'%транз%')\n    GROUP BY",
        1,
    )
    assert mutated != gbs._B45, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_puti_ret_disjunct_clean(mutated)


# --- КРУГ 2 (волна правки): дефект слияния scale — транзит «Пути» отдельной группой -----------------


def _require_transit_single_arm(groups) -> None:
    """Транзит «Пути» (мера = Вес серии, numeric(8,3)) — одноформенная группа БЕЗ UNION:
    любой второй член с numeric(38,0) (SUM(#tpi.qty)) режет scale колонки до 0 — веса
    округляются до целых (561 строка, +7,00 г — круг 1 заморозки 160)."""
    by_name = {g[0]: g[1] for g in groups}
    transit = by_name.get("«Пути» транзит (ПутиТранз)")
    assert transit == (gbs._B9,), "транзит «Пути» — ровно ветка 9, без соседей по UNION"
    sql = gbs._group_sql(transit)
    assert "\n    UNION ALL\n" not in sql, "UNION в группе транзита срезает scale (круг 2)"
    assert gbs._SER not in sql


def test_puti_transit_is_single_arm_group() -> None:
    """Пин правки: группа ПутиТранз одноформенная — дословный тип numeric(8,3) ветки 9
    (байт-в-байт с базой 40736b4, где ветка шла отдельным fetch)."""
    _require_transit_single_arm(gbs._GROUPS)


def test_puti_transit_merge_back_mutation_is_red() -> None:
    """Мутация «транзит слит обратно в группу „Пути“» (состояние 72786fc, дефект круга 1) —
    пин одноформенности обязан краснеть: numeric(38,0) ∪ numeric(8,3) → precision 41 →
    scale 0, веса округлены."""
    mutated = tuple(
        ("«Пути»", (gbs._B45, gbs._B9), "ветки 4–5 + 9")
        if g[0] == "«Пути»"
        else g
        for g in gbs._GROUPS
        if g[0] != "«Пути» транзит (ПутиТранз)"
    )
    assert len(mutated) == 4, "мутация: 5 групп → 4 (транзит влит в «Пути»)"
    with pytest.raises(AssertionError):
        _require_transit_single_arm(mutated)


def _require_group_kind_uniformity(groups) -> None:
    """Члены UNION одной группы несут ОДНУ метку меры (pcs/mass): метка — статический
    маркер масштаба qty ('mass' = Вес numeric(8,3); 'pcs' = SUM(КоличествоШт)); смешение
    меток в одной группе — класс дефекта среза scale (круг 2)."""
    for gname, group_arms, _ in groups:
        kinds: set[str] = set()
        for arm in group_arms:
            arm_kinds = set(re.findall(r"'(pcs|mass)' AS kind", arm))
            assert arm_kinds, f"{gname}: у члена группы нет метки меры"
            kinds |= arm_kinds
        assert len(kinds) == 1, (
            f"{gname}: смешение масштабов {sorted(kinds)} в UNION — SQL Server срежет scale"
        )


def test_no_group_mixes_measure_kinds() -> None:
    """Пин класса дефекта: ни одна группа не смешивает pcs- и mass-меры в одном UNION
    (группа «Ост»+транзит — обе pcs с общим numeric(38,3); Резерв/КЗХ — mass)."""
    _require_group_kind_uniformity(gbs._GROUPS)


def test_group_kind_mix_mutation_is_red() -> None:
    """Мутация «в группу „Ост“ влит транзит „Пути“» (pcs numeric(38,3) ∪ mass
    numeric(8,3)) — пин единообразия меток обязан краснеть (срез scale — тот же класс)."""
    mutated = tuple(
        ("«Ост» + транзит «Ост»", g[1] + (gbs._B9,), "ветки 1–3 + 8 + 9")
        if g[0] == "«Ост» + транзит «Ост»"
        else g
        for g in gbs._GROUPS
        if g[0] != "«Пути» транзит (ПутиТранз)"
    )
    assert len(mutated) == 4, "мутация применилась"
    with pytest.raises(AssertionError):
        _require_group_kind_uniformity(mutated)


def _require_b9_qty_verbatim_weight(body: str) -> None:
    """Мера ветки 9 — дословно ISNULL(#ser.Вес, 0) (numeric(8,3)): любой CAST вниз
    (numeric(38,0)) округляет веса, вверх (numeric(38,3)) меняет байты соседних строк."""
    assert "ISNULL(ser.Вес, 0) AS qty" in body, "мера ПутиТранз — Вес серии без CAST"


def test_b9_qty_is_verbatim_series_weight() -> None:
    """Пин: qty ветки 9 — Вес серии numeric(8,3) без приведения (дословный тип OLD)."""
    _require_b9_qty_verbatim_weight(gbs._B9)


def test_b9_qty_cast_mutation_is_red() -> None:
    """Мутация «CAST(ISNULL(ser.Вес,0) AS numeric(38,0))» (выравнивание вниз) — округление
    весов, тот же дефект; пин дословности меры обязан краснеть (CAST вверх ловится тем же
    пином: точная строка меры исчезает)."""
    mutated = gbs._B9.replace(
        "ISNULL(ser.Вес, 0) AS qty", "CAST(ISNULL(ser.Вес, 0) AS numeric(38,0)) AS qty", 1)
    assert mutated != gbs._B9, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_b9_qty_verbatim_weight(mutated)


# --- REQ-4: лог времени фазы 1 — одна строка --------------------------------------------------------


class _Row:
    def __init__(self, **kw: object) -> None:
        for k, v in kw.items():
            setattr(self, k, v)


class _Cursor:
    def __init__(self, executed: list[str]) -> None:
        self._executed = executed

    def execute(self, sql: str, *args: object) -> None:
        self._executed.append(sql)

    def close(self) -> None:
        pass


class _Conn:
    """Минимальный шпион: фаза 1 — счётчики, группы — пустые выборки; курсор — для #tabser."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.executed: list[str] = []

    def cursor(self) -> _Cursor:
        return _Cursor(self.executed)

    def fetch_all(self, query: str, params: tuple[object, ...] = ()) -> list[_Row]:
        self.calls.append(query)
        if query == gbs._phase1_sql_literal():
            return [_Row(tbl="#t2i", cnt=1), _Row(tbl="#ser", cnt=1)]
        if query == gbs._KZH_NULLKS_COUNT:
            return [_Row(cnt=0)]
        return []


def test_phase1_time_logged_one_line(monkeypatch, caplog) -> None:
    """REQ-4 (§12/В): время фазы 1 — ОДНОЙ строкой лога, симметрия по-групповых логов
    «строк, время»; по одной строке на каждую группу."""
    conn = _Conn()
    monkeypatch.setattr(gbs, "fetch_all", lambda c, q, p=(): c.fetch_all(q, p))
    with caplog.at_level("INFO"):
        gbs.fetch_goods_balances(conn)

    time_logs = [m.getMessage() for m in caplog.records if "время=" in m.getMessage()]
    phase1_logs = [m for m in time_logs if "фаза 1" in m]
    assert len(phase1_logs) == 1, "время фазы 1 — ровно одной строкой (окно 160)"
    assert "агрегаты" in phase1_logs[0]
    group_logs = [m.getMessage() for m in caplog.records if "группа " in m.getMessage()]
    assert len(group_logs) == len(gbs._GROUPS) + 1, (
        "по одной строке на группу + счётчик NULL-ks (окно 149)"
    )
    # группы идут после фазы 1; #tabser заполняется перед группой КЗХ (курсор один)
    assert conn.calls[0] == gbs._phase1_sql_literal()
    assert re.findall(r"CREATE TABLE #tabser", " ".join(conn.executed)) == ["CREATE TABLE #tabser"]
