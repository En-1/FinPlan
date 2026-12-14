"""Фикстуры товарного домена grain `balances` на SQL-текстах и синтетике (окно 139).

Образец — «предикаты в SQL» окна 137 (`test_admdeleted_gate.py`): проверяется не «в тексте есть
подстрока» (это доказывало бы само себя), а адресные предикаты продуктивного текста, и каждая
мутация обязана краснить конкретную проверку — мутация вносится в реальную константу модуля,
проверка применяется к ней же. Расчётные фикстуры (свёртка, контрольные суммы Ост/Резерв) гоняют
синтетику через продакшн-функции модуля и `fold_balances`/`checksums` — без БД.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from src.extract.sources import goods_balances_src as gbs


# --- REQ-1: актуальное состояние «ТоварыВПути» — по букве виртуальной таблицы .Остатки ---------

def _require_residual_from_movements(into_marker: str, phase1_sql: str) -> None:
    """Окно 145: остаток = пересчёт ИЗ ДВИЖЕНИЙ (аналог виртуальной .Остатки 1С) — «вечный»
    итог .Итоги@сентинел терял ~88 % резервных серий (сверка 135, drafts/sverka-135)."""
    block = phase1_sql.split(into_marker, 1)[1].split(";", 1)[0]
    assert "Активность = 0x01" in block, "остаток обязан читать только активные движения"
    assert "d.AdmDeleted IS NULL" in block, "AdmDeleted-гигиена движений"
    assert "CASE WHEN d.ВидДвижения = 0 THEN d.КоличествоШт ELSE -d.КоличествоШт END" in block, (
        "знак движения: приход − расход (как у #rez)"
    )
    assert "HAVING SUM(CASE WHEN d.ВидДвижения = 0" in block, (
        "остаток обязан отбрасывать нулевые — семантика виртуальной .Остатки 1С"
    )
    assert ".Итоги" not in block and "@sentinel" not in block, (
        "источник — движения, не «вечный» итог (окно 145)"
    )


def _t2i_into() -> str:
    return gbs._PHASE1.split("INTO #t2i", 1)[1].split(";", 1)[0]


def _tpi_into() -> str:
    return gbs._PHASE1.split("INTO #tpi", 1)[1].split(";", 1)[0]


def test_residuals_read_movements_tpi() -> None:
    """TPI: движения + ненулевой остаток (аномалия 11.11 — 9,47 млн строк без HAVING)."""
    _require_residual_from_movements("INTO #tpi", gbs._PHASE1)


def test_residuals_read_movements_t2i() -> None:
    """T2I: движения + ненулевой остаток — до окна 145 сентинел-итог терял серии и БЕЗ HAVING
    нёс обнулившиеся строки (сверка 135)."""
    _require_residual_from_movements("INTO #t2i", gbs._PHASE1)


def test_having_mutation_is_red() -> None:
    """Мутация «снятие HAVING нулей» (M2) — возврат к миллионам нулевых комбинаций."""
    having_clause = "HAVING SUM(CASE WHEN d.ВидДвижения = 0 THEN d.КоличествоШт ELSE -d.КоличествоШт END) <> 0"
    mutated = gbs._PHASE1.replace(having_clause, "1 = 1", 1)
    assert mutated != gbs._PHASE1, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_residual_from_movements("INTO #t2i", mutated)


def test_movements_source_mutation_is_red() -> None:
    """Мутация M1 «вернули .Итоги@сентинел» — источник-регресс ловится пином окна 145."""
    t2i = _t2i_into()
    mutated_t2i = t2i.replace(f"FROM {gbs._T2M} d", "FROM " + gbs._T2M + ".Итоги d").replace(
        "WHERE d.Активность = 0x01 AND d.AdmDeleted IS NULL AND n.ТипНоменклатуры = @tnom",
        "WHERE d.Период = @sentinel AND d.AdmDeleted IS NULL AND n.ТипНоменклатуры = @tnom", 1)
    assert mutated_t2i != t2i, "мутация не применилась"
    mutated = gbs._PHASE1.replace(t2i, mutated_t2i, 1)
    with pytest.raises(AssertionError):
        _require_residual_from_movements("INTO #t2i", mutated)


# --- REQ-2: фильтры веток «Пути» — построчно против ЕДИНОГО (ЗапросОстатки_ЕДИНЫЙ.txt) ----------

def _require_puti_opt(body: str) -> None:
    """«Пути» ОПТ (~394–423 ЕДИНОГО): область Опт + НЕ %Возвр% + НЕ %ГП% + НЕ %транз% + НЕ %пробир%."""
    assert "WHERE nb = @nb_opt" in body
    for f in ("%Возвр%", "%ГП%", "%транз%", "%пробир%"):
        assert f"s.Наименование NOT LIKE N'{f}'" in body, f"у «Пути» ОПТ пропал фильтр {f}"


def _require_puti_rozn(body: str) -> None:
    """«Пути» РОЗН (~429–453): область Розница/Еком, фильтров наименований НЕТ (дословно).
    Окно 160: РОЗН — дизъюнкт слитой ветки «Пути» (_B45): фильтры наименований (дизъюнкт ОПТ)
    в РОЗН-дизъюнкт не заходят — операнд OR стоит отдельно от скобки ОПТ."""
    assert "i.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret" in body, "у РОЗН-дизъюнкта пропала его область"
    ret = body.split("i.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret", 1)[1].split("GROUP BY", 1)[0]
    assert "Наименование" not in ret, "у «Пути» РОЗН не должно быть фильтров наименований"


def _require_puti_transit(body: str) -> None:
    """ПутиТранз (~130–163): %транз% + НЕ пустая серия (0x0…0 — ЗНАЧЕНИЕ(ПустаяСсылка))."""
    assert "s.Наименование LIKE N'%транз%'" in body
    assert "i2.СерияНоменклатуры <> 0x00000000000000000000000000000000" in body


def test_puti_branch_filters_match_1c_letter() -> None:
    _require_puti_opt(gbs._B45)  # окно 160: ОПТ — дизъюнкт слитой ветки «Пути»
    _require_puti_rozn(gbs._B45)
    _require_puti_transit(gbs._B9)


def test_transit_filter_mutation_is_red() -> None:
    """Мутация «снят фильтр транз» — красит проверку буквы ПутиТранз."""
    original = gbs._B9
    mutated = original.replace("AND s.Наименование LIKE N'%транз%'", "", 1)
    assert mutated != original, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_puti_transit(mutated)


def test_puti_opt_filter_mutation_is_red() -> None:
    """Мутация «снят фильтр пробир» — красит проверку буквы «Пути» ОПТ."""
    original = gbs._B45
    mutated = original.replace("AND s.Наименование NOT LIKE N'%пробир%'", "", 1)
    assert mutated != original, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_puti_opt(mutated)


# --- REQ-5: анти-соединения — hash-join по дедуплицированным ключам, семантика NOT EXISTS ------

def _require_ost_antijoin(body: str) -> None:
    """«Ост» ОПТ: анти-соединение резерва обязано остаться (LEFT JOIN rezpd … IS NULL) — выкидывание
    анти-соединения отдало бы зарезервированные серии в свободный остаток."""
    assert "LEFT JOIN #rezpd z ON z.pod = s.Подразделение AND z.ser = o.СерияНоменклатуры" in body
    assert "z.ser IS NULL" in body  # окно 160: предикат общий (WHERE) — семантика та же


def test_ost_branch_antijoin_present() -> None:
    _require_ost_antijoin(gbs._B123)  # окно 160: три ветки «Ост» слиты, анти-соединение общее


def test_antijoin_mutation_is_red() -> None:
    """Мутация «анти-соединение выкинуто» (снято z.ser IS NULL вместе с соединением)."""
    original = gbs._B123
    mutated = original.replace(
        "LEFT JOIN #rezpd z ON z.pod = s.Подразделение AND z.ser = o.СерияНоменклатуры\n", ""
    ).replace("WHERE z.ser IS NULL\n", "WHERE 1 = 1\n")
    assert "rezpd" not in mutated, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_ost_antijoin(mutated)


def test_rezpd_is_deduplicated() -> None:
    """Правая сторона hash-анти-соединения дедуплицирована — иначе LEFT JOIN … IS NULL раздувал
    бы строку на каждый дубль ключа резерва (семантика NOT EXISTS это запрещает). Окно 143:
    ключи материализуются фазой 1 (#rezpd/#rozzd), не инлайн-CTE."""
    assert "SELECT DISTINCT rs.Подразделение AS pod, rr.СерияНоменклатуры AS ser" in gbs._PHASE1
    assert "SELECT DISTINCT o2.СерияНоменклатуры AS ser" in gbs._PHASE1  # ОстДляПроверки — тоже


# --- REQ-4: ветки вычитаются по одной, каждая — законченный запрос с общим хвостом таб2 ---------

def test_groups_are_separate_queries_with_common_tail() -> None:
    """У2/окно 160 (круг 2: 5 групп): каждая — DECLARE → каталоги → tab → проекция таб2;
    группа = ОДИН fetch; транзит «Пути» — отдельная группа (типы UNION, круг 2)."""
    assert len(gbs._GROUPS) == 5
    for gname, arms, label in gbs._GROUPS:
        sql = gbs._group_sql(arms)
        assert sql.count("DECLARE @nb_opt") == 1, gname
        assert "WITH tek AS" in sql, gname
        assert "FROM tab t" in sql, gname
        assert "OPTION (MAXRECURSION 0)" in sql, gname
        assert label, gname
        assert sql.count("\n    UNION ALL\n") == len(arms) - 1, gname
    kzh_arms = dict((g[0], g[1]) for g in gbs._GROUPS)["ПутиКЗХ"]
    assert gbs._group_sql(kzh_arms).count("#tabser") == 1


def test_phase1_materializes_each_source_once() -> None:
    """У4: каждая большая таблица читается ОДНОЙ проходкой в фазе 1 — счётчики на выходе батча."""
    assert gbs._PHASE1.count(f"FROM {gbs._T2M} d") == 1  # окно 145: движения, не итоги
    assert gbs._PHASE1.count(f"FROM {gbs._TPM} d") == 1
    assert gbs._PHASE1.count(f"FROM {gbs._REZ} r") == 1
    assert gbs._PHASE1.startswith("SET NOCOUNT ON;")
    assert "INTO #t2i" in gbs._PHASE1 and "INTO #tpi" in gbs._PHASE1
    assert "INTO #rez" in gbs._PHASE1 and "INTO #ust" in gbs._PHASE1
    assert "INTO #kzh_real" in gbs._PHASE1 and "INTO #kzh_sales" in gbs._PHASE1
    assert gbs._PHASE1.count(f"FROM {gbs._REALT} rt") == 1  # КЗХ-источники — тоже одной проходкой
    assert gbs._PHASE1.count(f"FROM {gbs._PRODAZH} pr") == 1


def test_phase1_literal_batch_has_no_markers_and_single_source_of_values() -> None:
    """Фаза 1 уходит батчем БЕЗ параметров (ODBC-подготовленный батч теряет созданные им #tmp
    при освобождении хэндла — замер окна 139), а литералы подставляются из того же кортежа
    `goods_balances_params()`: смена значения меняет фазу 1 и ветки одним источником."""
    sql = gbs._phase1_sql_literal()
    assert "?" not in sql, "фаза 1 обязана исполняться напрямую, без подготовленного хэндла"
    for value in gbs.goods_balances_params():
        assert gbs._sql_literal(value) in sql, f"литерал {value!r} не подставлен"


class _FakeCursor:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn
        self.fast_executemany = False

    def execute(self, sql: str, *args: object) -> None:
        self._conn.executed.append(sql)

    def close(self) -> None:
        pass


class _Row:
    def __init__(self, **kw: object) -> None:
        for k, v in kw.items():
            setattr(self, k, v)


def _fake_group_rows() -> dict[str, list[_Row]]:
    """Синтетика групп (окно 160): по строке на ИСХОДНУЮ ветку с различимыми сериями (номер
    ветки в байте) и блоком группы — серии веток 1–9 попадают в #tabser, 10-я нет."""
    def row(source: str, ser: bytes, qty: str) -> _Row:
        return _Row(
            source_code=source, qty=Decimal(qty), mass=Decimal(qty),
            series_ref=ser, nomenclature_ref=b"\x01" * 16, warehouse_ref=b"\x02" * 16,
            warehouse_rest_ref=b"\x02" * 16 if source == "Ост" else None,
            wh_type="Опт", wh_type_rest=None, contract_type_d=0, measure_kind="pcs",
        )

    return {
        "«Ост» + транзит «Ост»": [row("Ост", bytes([i]) * 16, "2") for i in (1, 2, 3, 8)],
        "«Пути»": [row("Пути", bytes([i]) * 16, "2") for i in (4, 5)],
        "«Пути» транзит (ПутиТранз)": [row("Пути", bytes([9]) * 16, "2")],
        "«Резерв»": [row("Резерв", bytes([i]) * 16, "2") for i in (6, 7)],
        "ПутиКЗХ": [row("Пути", bytes([10]) * 16, "2")],
    }


class _FakeConn:
    """Соединение-шпион: возвращает по группе её синтетику, помнит SQL-вызовы и INSERT-ы #tabser."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.executed: list[str] = []
        self.inserted: list[bytes] = []
        self.by_sql_text = _fake_group_rows()
        self.cursors = 0

    def cursor(self) -> _FakeCursor:
        self.cursors += 1
        return _FakeCursor(self)

    def fetch_all(self, query: str, params: tuple[object, ...]) -> list[_Row]:
        self.calls.append((query, params))
        for gname, arms, _ in gbs._GROUPS:
            if gbs._group_sql(arms) == query:
                return self.by_sql_text[gname]
        return [_Row(tbl="#t2i", cnt=1), _Row(tbl="#tpi", cnt=1),
                _Row(tbl="#rez", cnt=1), _Row(tbl="#ust", cnt=1)]


def test_fetch_goods_balances_reads_groups_separately(monkeypatch) -> None:
    """У2/окно 160 (расчётная, синтетика; круг 2: 5 групп): fetch-ей ровно фаза 1 + 5 групп
    веток; #tabser собран из СЫРЫХ серий веток 1–9 (группы 1–4, включая отдельный транзит
    «Пути»; ПутиКЗХ в множество НЕ входит — его анти-соединение смотрит на ветки, не на
    себя); каждая строка замаплена в GoodsBalanceRow с исходным блоком."""
    conn = _FakeConn()
    def _spy(conn_arg: object, query: str, params: tuple[object, ...] = ()) -> list[_Row]:
        return conn.fetch_all(query, params)
    monkeypatch.setattr(gbs, "fetch_all", _spy)
    result = gbs.fetch_goods_balances(conn)

    assert len(conn.calls) == 1 + len(gbs._GROUPS) + 1, (
        "фаза 1 + по одному fetch на группу + счётчик NULL-ks после группы КЗХ (окно 149)"
    )
    # Порядок: первый вызов — фаза 1 (батч без параметров, литералы подставлены), далее группы
    assert conn.calls[0][0] == gbs._phase1_sql_literal()
    assert conn.calls[0][1] == ()
    assert len(gbs.goods_balances_params()) == 9
    for i, (gname, arms, _) in enumerate(gbs._GROUPS, start=1):
        assert conn.calls[i][0] == gbs._group_sql(arms), f"группа {i} {gname}"

    # #tabser: сырые серии веток 1–9 (группы «Ост»/«Пути»/транзит «Пути»/«Резерв»), КЗХ
    # не участвует; чанковые
    # INSERT-литералы разбираются из зафиксированных батчей
    inserted = [bytes.fromhex(h) for h in re.findall(r"\(0x([0-9A-F]{32})\)", "".join(conn.executed))]
    expected = {bytes([i]) * 16 for i in range(1, 10)}
    assert set(inserted) == expected
    assert inserted == sorted(expected), "вставка отсортирована (стабильный батч)"
    assert conn.cursors == 1, "#tabser собран одним курсором"

    assert len(result) == 10  # по строке на исходную ветку (1–10)
    assert all(isinstance(r, gbs.GoodsBalanceRow) for r in result)
    sources = {r.source for r in result}
    assert sources == {"Ост", "Пути", "Резерв"}


def test_tabser_join_replaces_not_exists_over_union() -> None:
    """У3: анти-соединение КЗХ переписано в LEFT JOIN #tabser … IS NULL (бывший NOT EXISTS по
    объединению Таб, которого после разбивки на ветки не существует); предикаты кандидатов
    (ДжеРум/проведённость/месяц/AdmDeleted ТЧ) теперь живут в #kzh_real фазы 1 — дословно."""
    kzh = gbs._B10
    assert "NOT EXISTS" not in kzh
    assert "LEFT JOIN #tabser ts ON ts.ser = kr.ser" in kzh
    assert "WHERE ts.ser IS NULL" in kzh
    kzh_real = gbs._PHASE1.split("INTO #kzh_real", 1)[1].split(";", 1)[0]
    assert "rl.Контрагент = @jerum" in kzh_real
    assert "rl.Проведен = 0x01" in kzh_real
    assert "rt.AdmDeleted IS NULL" in kzh_real
    assert "rl.Дата > @kzh_from" in kzh_real
    assert "GROUP BY rt.СерияНоменклатуры, zv.КонтрагентСклад" in kzh_real
    assert "DECLARE @kzh_from datetime2 = DATEADD(month, -1, (SELECT MAX(Период) FROM" in gbs._PHASE1


# --- У4 (окно 139, хвост): ветка 10 читает фазовые #kzh_*, а не живые источники -------------------

def _require_b10_from_kzh_tmp(body: str) -> None:
    """Ветка 10 («ПутиКЗХ») соединяет только материализованные фазой 1 агрегаты: прямые JOIN живых
    Реализаций/Продаж стоили 3939,6 с на 4833 строки (run3) и обязаны исчезнуть из текста ветки."""
    assert "FROM #kzh_real kr" in body
    assert "LEFT JOIN #kzh_sales pq ON pq.ser = kr.ser" in body
    for live in (gbs._REALT, gbs._REAL, gbs._PRODAZH, gbs._ZAV):
        assert live not in body, f"ветка 10 читает живой источник {live}"
    assert "HAVING SUM(pq.q) IS NULL" in body  # «без продаж» ≡ SUM(КоличествоШт) IS NULL исходника


def test_b10_reads_phase1_kzh_aggregates() -> None:
    _require_b10_from_kzh_tmp(gbs._B10)


def test_b10_kzh_mutation_is_red() -> None:
    """Мутация «возвращён прямой JOIN живых Продаж» обязана краснить проверку У4."""
    kzh = gbs._B10
    mutated = kzh.replace("LEFT JOIN #kzh_sales pq ON pq.ser = kr.ser",
                          f"LEFT JOIN {gbs._PRODAZH} pq ON pq.СерияНоменклатуры = kr.ser")
    assert mutated != kzh, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_b10_from_kzh_tmp(mutated)


# --- Окно 149: NULL-ks строки ПутиКЗХ не выпускаются (фильтр + счётчик) -------------------------

def _require_b10_nullks_filter(body: str) -> None:
    """REQ-1: NULL-ks кандидаты отсечены в том же WHERE, что и анти-соединение #tabser, —
    основания реализаций Джерум (вид 0x2F36) не джойнятся к «Документы.Заявка» → ks NULL →
    сентинел «GUID:0000» в проводе (+9 670,68 г только-наш класс сверки, замер 18.11)."""
    where = body.split("WHERE ts.ser IS NULL", 1)[1].split("GROUP BY", 1)[0]
    assert "kr.ks IS NOT NULL" in where, "ветка 10 обязана не выпускать NULL-ks кандидатов"


def test_b10_nullks_filter_present() -> None:
    _require_b10_nullks_filter(gbs._B10)


def test_b10_nullks_filter_mutation_is_red() -> None:
    """REQ-1: мутация «удалить kr.ks IS NOT NULL» обязана краснить пин фильтра."""
    kzh = gbs._B10
    mutated = kzh.replace("AND kr.ks IS NOT NULL", "")
    assert mutated != kzh, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_b10_nullks_filter(mutated)


def _b10_kzh_candidate_rows() -> list[_Row]:
    """Синтетика выхода kzh-подзапроса ветки 10 ДО фильтра окна 149: кандидат с адресатом
    (ks → warehouse_ref) и NULL-ks кандидат (warehouse_ref=None — в `_to_rows` стал бы
    сентинелом 0^16, класс «GUID:0000» замера 18.11: 4031 строка / 100 %)."""
    def row(warehouse_ref: bytes | None) -> _Row:
        return _Row(
            source_code="Пути", qty=Decimal("5"), mass=Decimal("5"),
            series_ref=b"\x0a" * 16, nomenclature_ref=b"\x01" * 16,
            warehouse_ref=warehouse_ref, warehouse_rest_ref=None,
            wh_type="КЗХ", wh_type_rest=None, contract_type_d=0, measure_kind="mass",
        )

    return [row(b"\x02" * 16), row(None)]


class _NullKsSpyConn(_FakeConn):
    """Шпион окна 149 (REQ-2): ветке 10 отдаёт обоих кандидатов, если предиката в тексте
    ветки нет (до окна/мутация), иначе — только с адресатом (сервер отсёк NULL-ks); запрос
    счётчика `_KZH_NULLKS_COUNT` отвечает числом отсечённых (=1 в синтетике)."""

    def __init__(self) -> None:
        super().__init__()
        self.by_sql_text["ПутиКЗХ"] = _b10_kzh_candidate_rows()
        self.counter_queries = 0

    def fetch_all(self, query: str, params: tuple[object, ...] = ()) -> list[_Row]:
        self.calls.append((query, params))
        if query == gbs._KZH_NULLKS_COUNT:
            self.counter_queries += 1
            return [_Row(cnt=1)]
        for gname, arms, _ in gbs._GROUPS:
            if gbs._group_sql(arms) == query:
                if gname == "ПутиКЗХ" and "kr.ks IS NOT NULL" in query:
                    return [r for r in self.by_sql_text["ПутиКЗХ"] if r.warehouse_ref is not None]
                return self.by_sql_text[gname]
        return [_Row(tbl="#t2i", cnt=1), _Row(tbl="#tpi", cnt=1),
                _Row(tbl="#rez", cnt=1), _Row(tbl="#ust", cnt=1)]


def _run_nullks_scenario(monkeypatch, conn: _NullKsSpyConn) -> list[gbs.GoodsBalanceRow]:
    def _spy(conn_arg: object, query: str, params: tuple[object, ...] = ()) -> list[_Row]:
        return conn.fetch_all(query, params)

    monkeypatch.setattr(gbs, "fetch_all", _spy)
    return gbs.fetch_goods_balances(conn)


def _require_b10_no_nullks_rows(result: list[gbs.GoodsBalanceRow]) -> None:
    """Отсечённые строки не входят в результат: у ветки 10 (серия b'0a'×16 — индекс ветки
    в нумерации окна 160) один кандидат — с адресатом, сентинел-строк 0^16 нет."""
    b10 = [r for r in result if r.series_ref == b"\x0a" * 16]
    assert len(b10) == 1, "NULL-ks кандидат обязан не входить в результат ветки 10"
    assert b10[0].warehouse_ref == b"\x02" * 16
    assert all(r.warehouse_ref != b"\x00" * 16 for r in b10)


def test_b10_nullks_cut_and_counter_on_spy(monkeypatch, caplog) -> None:
    """REQ-2 (синтетика шпиона): отсечённые строки не входят в результат; счётчик — один
    запрос `_KZH_NULLKS_COUNT` ПОСЛЕ fetch группы КЗХ и одна строка лога с числом отсечённых."""
    conn = _NullKsSpyConn()
    with caplog.at_level("INFO"):
        result = _run_nullks_scenario(monkeypatch, conn)

    _require_b10_no_nullks_rows(result)
    assert conn.counter_queries == 1, "счётчик NULL-ks — ровно один запрос"
    assert conn.calls[-1][0] == gbs._KZH_NULLKS_COUNT, "счётчик после группы КЗХ"
    assert conn.calls[-2][0] == gbs._group_sql(dict((g[0], g[1]) for g in gbs._GROUPS)["ПутиКЗХ"])
    nullks_logs = [r.getMessage() for r in caplog.records if "NULL-ks" in r.getMessage()]
    assert len(nullks_logs) == 1, "счётчик — ОДНОЙ строкой logger.info"
    assert "отсечено=1" in nullks_logs[0]
    names = [g[0] for g in gbs._GROUPS]
    assert f"группа {names.index('ПутиКЗХ') + 1}/{len(names)} ПутиКЗХ" in nullks_logs[0], (
        "лог счётчика несёт фактический индекс/имя группы (окно 150, nit review 149), "
        "не хардкод"
    )


def test_b10_nullks_cut_mutation_is_red(monkeypatch) -> None:
    """REQ-1 (поведенческая мутация): без предиката NULL-ks кандидат возвращается веткой 10 —
    та же проверка «отсечённые не входят в результат» обязана краснеть."""
    mutated = tuple(
        (gname, tuple(a.replace("AND kr.ks IS NOT NULL", "") for a in arms), label)
        if gname == "ПутиКЗХ" else (gname, arms, label)
        for gname, arms, label in gbs._GROUPS
    )
    assert mutated != gbs._GROUPS, "мутация не применилась"
    monkeypatch.setattr(gbs, "_GROUPS", mutated)
    conn = _NullKsSpyConn()
    with pytest.raises(AssertionError):
        _require_b10_no_nullks_rows(_run_nullks_scenario(monkeypatch, conn))


# --- Окно 150: зеркало счётчика NULL-ks дословно повторяет kzh-подзапрос ветки 10 ---------------


def _kzh_subquery(sql: str) -> str:
    """Текст kzh-подзапроса — сегмент между `FROM (` и `) kzh`, без строк комментариев
    (в ветке 10 внутри подзапроса поясняющие комментарии, в зеркале их нет)."""
    body = sql.split("FROM (", 1)[1].split(") kzh", 1)[0]
    return "\n".join(ln for ln in body.splitlines() if not ln.lstrip().startswith("--"))


def _require_nullks_counter_mirrors_b10(counter_sql: str) -> None:
    """Окно 150 / nit review 149: `_KZH_NULLKS_COUNT` — ручное зеркало kzh-подзапроса `_B10`
    с ОБРАЩЁННЫМ предикатом (`kr.ks IS NULL` вместо `IS NOT NULL`); все остальные узлы —
    джойны, WHERE, GROUP BY, HAVING — обязаны совпадать дословно: иначе счётчик посчитает не
    ту популяцию, что отсекается фильтром ветки 10."""
    b10 = _kzh_subquery(gbs._B10).replace(
        "AND kr.ks IS NOT NULL", "AND kr.ks IS NULL", 1)
    assert b10 == _kzh_subquery(counter_sql), (
        "_KZH_NULLKS_COUNT разошлось с kzh-подзапросом _B10 (зеркало обязано быть дословным)"
    )


def test_kzh_nullks_counter_mirrors_b10_exactly() -> None:
    _require_nullks_counter_mirrors_b10(gbs._KZH_NULLKS_COUNT)


def test_kzh_nullks_mirror_mutation_is_red() -> None:
    """Мутация «зеркало правили в одиночку» (в счётчике снят HAVING «без продаж») — без пина
    симметрии расхождение зеркала ловилось только ревью, не тестами."""
    mutated = gbs._KZH_NULLKS_COUNT.replace("HAVING SUM(pq.q) IS NULL", "", 1)
    assert mutated != gbs._KZH_NULLKS_COUNT, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_nullks_counter_mirrors_b10(mutated)


# --- Окно 154, предмет 1: NULL-политика НБ-условий #dop (пустая ссылка 1С) ----------------------


def _dop_first_union_arm(phase1_sql: str) -> str:
    """Первая часть UNION #dop — сегмент до UNION ALL (условия НБ есть только там, окно 153)."""
    return phase1_sql.split("INTO #dop", 1)[1].split("UNION ALL", 1)[0]


def _require_dop_nb_null_policy(phase1_sql: str) -> None:
    """Окно 154: пустая ссылка НБ выгружена нулевым GUID — строки в справочнике нет → имя
    NULL → «<> &Розница» = UNKNOWN ронял НБ-сироты (острова) из #dop; 1С для пустой ссылки
    считает НЕ-Розница = ИСТИНА. NULL-политика: имя NULL ⇒ НЕ-Розница/НЕ-Еком."""
    first_arm = _dop_first_union_arm(phase1_sql)
    assert "(nbb.Наименование IS NULL" in first_arm, (
        "НБ-сирота (пустая ссылка 1С, имя NULL) обязан входить в #dop"
    )


def test_dop_nb_orphan_enters_ret_area() -> None:
    """Кейс 1: склад с НБ-сиротой (GUID-ноль, родитель « ТТ…») входит в #dop — NULL-имя
    трактуется как НЕ-Розница/НЕ-Еком (сверка 135, корень 1: −10 542,45 г «Ост»)."""
    _require_dop_nb_null_policy(gbs._PHASE1)


def test_dop_nb_opt_stays_out_of_ret_branch() -> None:
    """Кейс 2: склад с НБ = Оптовое проходит НБ-условия #dop, но НЕ входит в ret-ветку —
    инвариант дедупа 147: #skl-строка (nb=opt) приоритетна, анти-соединение #obl отбрасывает
    #dop-дубликат (иначе «Ост» РОЗН брал оптовую секцию дважды, сверка 135 класс А)."""
    obl = gbs._PHASE1.split("INTO #obl", 1)[1].split(";", 1)[0]
    assert "SELECT Ссылка, nb FROM #skl WHERE nb IN (@nb_opt, @nb_ret, @nb_ecom)" in obl
    assert "NOT EXISTS (SELECT 1 FROM #skl k" in obl, (
        "анти-соединение дедупа 147 обязано остаться — оптовая НБ не проходит в ret-ветку"
    )


def test_dop_nb_retail_excluded() -> None:
    """Кейс 3: склад с НБ = Розничное не входит в #dop — исключение живо внутри NULL-политики
    (`OR (<> @nb_ret AND <> @nb_ecom)`), не вынесено наружу и не снято."""
    first_arm = _dop_first_union_arm(gbs._PHASE1)
    assert (
        "OR (nbb.Наименование <> @nb_ret AND nbb.Наименование <> @nb_ecom))" in first_arm
    )


def test_dop_nb_null_policy_mutation_is_red() -> None:
    """Мутация «убрать IS NULL-ветку» (откат к жёстким <>): сироты снова выпадают из #dop —
    пин NULL-политики обязан краснеть."""
    mutated = gbs._PHASE1.replace(
        "(nbb.Наименование IS NULL\n"
        "           OR (nbb.Наименование <> @nb_ret AND nbb.Наименование <> @nb_ecom))",
        "nbb.Наименование <> @nb_ret AND nbb.Наименование <> @nb_ecom",
        1,
    )
    assert mutated != gbs._PHASE1, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_dop_nb_null_policy(mutated)


# --- Окно 154, предмет 2: #kzh_real — полиморфный джойн основания (вид 0x2F36) ------------------


def _kzh_real_block(phase1_sql: str) -> str:
    """Блок #kzh_real фазы 1 целиком: от его SELECT до «;» — проекция (COALESCE/ks_ust) стоит
    ДО INTO, условия и GROUP BY — после; маркер SELECT уникален в фазе 1."""
    return phase1_sql.split("SELECT rt.СерияНоменклатуры AS ser,", 1)[1].split(";", 1)[0]


def _require_kzh_real_polymorphic_base(phase1_sql: str) -> None:
    """Окно 154: основания реализаций Джерум — вид 0x2F36 «УстановкаМестаХранения
    СерийНоменклатуры» (замер 24.11: 89/89 документов, матча заявок нет) — адресат ks
    читается полиморфно из обоих видов, как в 1С («Ссылка.ДокументОснование.
    КонтрагентСклад»); джойн _ZAV промахивался у 100 % строк → ks NULL → класс −7 615,88 г."""
    kzh_real = _kzh_real_block(phase1_sql)
    assert (
        f"LEFT JOIN {gbs._UST} ust2 ON ust2.Ссылка = rl.ДокументОснование" in kzh_real
    )
    assert "COALESCE(zv.КонтрагентСклад, ust2.КонтрагентСклад) AS ks" in kzh_real


def test_kzh_real_installation_base_resolves_ks() -> None:
    """Кейс 1: основание-установка резолвит ks из ust2 — джойн по ДокументОснование и
    COALESCE подхватывает КонтрагентСклад установки, когда заявки нет (100 % строк 24.11)."""
    _require_kzh_real_polymorphic_base(gbs._PHASE1)


def test_kzh_real_zav_base_keeps_priority() -> None:
    """Кейс 2: основание-заявка резолвит ks из zv — COALESCE ставит zv первым: приоритет
    заявки сохранён, установка не перекрывает заявочный адресат (GUID уникален)."""
    kzh_real = _kzh_real_block(gbs._PHASE1)
    assert kzh_real.index("COALESCE(zv.КонтрагентСклад") < kzh_real.index(
        "ust2.КонтрагентСклад)"
    )


def test_kzh_real_empty_ks_still_cut_by_branch_filter() -> None:
    """Кейс 3: пустой КонтрагентСклад у обоих видов основания → ks IS NULL — фильтр 149
    ветки 10 продолжает ловить (замер 24.11: 8 документов из 89, сырых 1 958,63 г — их
    судьбу решит REQ-сверка, окно их не выпускает)."""
    _require_b10_nullks_filter(gbs._B10)


def test_kzh_real_ust_join_mutation_is_red() -> None:
    """Мутация «убрать джойн ust2» (откат к жёсткой заявке): адресация установок теряется —
    пин полиморфного основания обязан краснеть."""
    mutated = gbs._PHASE1.replace(
        f"LEFT JOIN {gbs._UST} ust2 ON ust2.Ссылка = rl.ДокументОснование\n", ""
    ).replace(
        "COALESCE(zv.КонтрагентСклад, ust2.КонтрагентСклад) AS ks",
        "zv.КонтрагентСклад AS ks",
    )
    assert mutated != gbs._PHASE1, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_kzh_real_polymorphic_base(mutated)


# --- REQ-6: регресс контрольных сумм «Ост»/«Резерв» (синтетика, байт-в-байт) -------------------

def _fixture_rows() -> list[gbs.GoodsBalanceRow]:
    """Синтетика блоков «Ост»/«Резерв»: две сворачиваемые строки Ост (один ключ) + одна Резерв."""
    ost_a = gbs.GoodsBalanceRow(
        source="Ост", qty=Decimal("3"), mass=Decimal("300.5"), series_ref=b"\x0a" * 16,
        nomenclature_ref=b"\x0b" * 16, warehouse_ref=b"\x0c" * 16,
        warehouse_rest_ref=b"\x0c" * 16, wh_type="Опт", wh_type_rest=None,
        contract_type_d=False, measure_kind="pcs",
    )
    ost_b = gbs.GoodsBalanceRow(
        source="Ост", qty=Decimal("3"), mass=Decimal("100.25"), series_ref=b"\x0a" * 16,
        nomenclature_ref=b"\x0b" * 16, warehouse_ref=b"\x0c" * 16,
        warehouse_rest_ref=b"\x0c" * 16, wh_type="Опт", wh_type_rest=None,
        contract_type_d=False, measure_kind="pcs",
    )
    rez = gbs.GoodsBalanceRow(
        source="Резерв", qty=Decimal("2"), mass=Decimal("45.5"),
        series_ref=b"\x0d" * 16, nomenclature_ref=b"\x0e" * 16,
        warehouse_ref=b"\x0f" * 16, warehouse_rest_ref=b"\x0c" * 16,
        wh_type="Опт", wh_type_rest=None, contract_type_d=True, measure_kind="mass",
    )
    return [ost_a, ost_b, rez]


def test_ost_rezerv_checksums_regression() -> None:
    """Контрольные суммы блоков Ост/Резерв на фикс-синтетике: свёртка и суммы мер не меняются от
    правок вычитки (фактический след «Ост»/«Резерв» живого прогона 11.11: 337 165/724,9 кг и
    773/1,8 кг — числа здесь синтетические, буквенные — ниже в docstring)."""
    from src.capture.balances_grain import fold_balances
    from src.capture.fingerprint import checksums

    rows = fold_balances(_fixture_rows(), date(2026, 11, 12)).rows
    sums = checksums(rows)
    assert sums["Ост"].row_count == 1  # ost_a и ost_b свернулись в один ключ
    assert sums["Ост"].sum_qty_pcs == Decimal("6")
    assert sums["Ост"].sum_mass_g == Decimal("400.75")
    assert sums["Резерв"].row_count == 1
    assert sums["Резерв"].sum_qty_pcs == Decimal("2")
    assert sums["Резерв"].sum_mass_g == Decimal("45.5")


def test_ost_rezerv_rows_survive_fetch_restructure_byte_exact() -> None:
    """Отображение ветки в GoodsBalanceRow не изменилось от разбивки UNION: NULL-масса → 0,
    NULL-ссылки → 0^16 — ВСЕ четыре, включая СкладОст (окно 142: правило приёмника §13.3,
    пустая ячейка ссылки = 422 row_invalid)."""
    raw = _Row(
        source_code="Ост", qty=None, mass=None, series_ref=None, nomenclature_ref=None,
        warehouse_ref=None, warehouse_rest_ref=None, wh_type=None, wh_type_rest=None,
        contract_type_d=None, measure_kind="pcs",
    )
    by_source: dict[str, int] = {}
    rows = gbs._to_rows([raw], by_source)
    assert rows[0].qty == Decimal(0) and rows[0].mass == Decimal(0)
    assert rows[0].series_ref == b"\x00" * 16
    assert rows[0].nomenclature_ref == b"\x00" * 16
    assert rows[0].warehouse_ref == b"\x00" * 16
    assert rows[0].warehouse_rest_ref == b"\x00" * 16
    assert rows[0].wh_type is None and rows[0].wh_type_rest is None
    assert by_source == {"Ост": 1}
