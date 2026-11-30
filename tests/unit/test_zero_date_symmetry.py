"""Граница «нулевой даты» 1С: одна копия на два языка — задача П1, предмет 1 (T095 #1).

## Что здесь доказывается

Правило `period` (контракт §4.1) записано ДВАЖДЫ: по-питоновски в `src/capture/grains.py` и
по-тишиэсэлевски в `src/extract/sources/`. Третий уровень правила — «период из
`План.ДатаОкончанияОтгрузки`» — существует в обеих записях, а мутационное покрытие закрывало ОДНУ:
единственный тест строил `TabRow` руками и проверял только Python-путь, который для
`ФактПлан` / `ОстатокПланов` в проде почти не исполняется. То есть защищён был не тот путь, который
работает.

Хуже того, у SQL-записи одного элемента правила не было вовсе: **фильтр нулевой даты 1С**
(`is_real_date` / `real_month_start`) жил только в Python. 1С пишет в незаполненный реквизит
«нулевую» дату, а не `NULL`, поэтому `НачалоМесяца(1753-01-01)` даёт формально валидный `date`,
который проходит и `NOT NULL` регистра, и INV-9, и оседает фантомным периодом; в `COALESCE` он ещё и
ПЕРЕКРЫВАЕТ переход к следующему уровню правила.

## Числа сегодня верны, но защита была случайной (замеры 2026-09-05, живой BI)

Числа даны **с условиями** — без них они ничего не значат (`ai/anti-patterns.md`, «число без
условий»):

* `Документы.План.ДатаОкончанияОтгрузки < '1900-01-01'` **при `Проведен = 0x01` и `Номер > 10000`** —
  **34** строки, все `1753-01-01`. До правила они не доходят: их отсекает бизнес-окно (`BETWEEN` у
  B1, `>= ТД−1` у B9a, `>= ТД` у B9b).
* `ЗначениеОснования_T < '1900-01-01'` по свойству «дата плана» при `tp.AdmDeleted IS NULL`:
  **54** строки всего и **46** из них — у ПРОВЕДЁННЫХ планов (`pl0.Проведен = 0x01`, условие
  продуктивного CTE `fdp`). Все `1753-01-01`. До правила не доходят: отсекает окно
  `pl0.Дата > @Дата1 − 2 мес` — все такие планы старше 2023-08-01.
  Разные условия дают разные числа, и оба верны; неназванное условие — это и есть способ получить
  «расхождение замеров» на пустом месте (найдено гейтами `verify` и `review` окна 101).

Отсекало ОКНО, а не проверка реальности даты. Сдвиг окна вернул бы дефект молча — и вернул бы его в
отчёт, а не только в захват: `transform/aggregate.py` кладёт `period` в ключ агрегации, и своей
проверки `is_real_date` у него нет.

## Симметрия (конституция 1.6.0, принцип X)

Граница объявлена ОДНОЙ копией — `src/config/onec_conventions.MIN_REAL_YEAR`. Python читает её по
имени модуля, SQL получает литерал из `min_real_date_sql()` в момент сборки запроса. Поэтому одна
подмена обязана краснить обе записи правила: это и проверяет
`test_one_mutation_reddens_both_records_of_the_rule`. Две константы (год для Python и литерал для
SQL) дали бы «симметричную» мутацию, которая на самом деле асимметрична, — то есть краснела бы по
построению и гейтом не была.
"""

from __future__ import annotations

import pathlib
import re
from datetime import date, datetime

import pytest

from src.capture.grains import is_real_date, real_month_start
from src.config import onec_conventions
from src.config.onec_conventions import min_real_date_sql
from src.extract.sources import fact_plan, plan_balances_src, sales_src
from tests.support.mutations import LOGIC_COPIES, apply_symmetric

#: Корень репозитория — пути от `cwd` делали бы скан полноты зелёным только при запуске из корня.
_REPO = pathlib.Path(__file__).resolve().parents[2]

#: Свёртка даты к началу месяца в T-SQL — форма, которой записан период во всех блоках.
_MONTH_START = re.compile(
    r"CAST\(DATEADD\(month,\s*DATEDIFF\(month,\s*0,\s*(?P<expr>[^)]+)\),\s*0\)\s*AS date\)"
)


#: Перечень текстов, объявленный ЛИТЕРАЛОМ: имя записи → модуль-источник `src/extract/sources`.
#:
#: **Зачем литерал, если тот же состав виден в `productive_period_sql()`.** Полнота перечня раньше
#: сверялась множеством ИМПОРТИРОВАННЫХ модулей, а оно к составу перечня нечувствительно: удаление
#: записи оставляло прогон зелёным, потому что модуль оставался импортированным ради соседней
#: записи. Зонды 05.09: `−"B9b"` → 13 passed, `−"B1"`,`−"B2"` → 13 passed. То есть тест, объявленный
#: сторожем полноты, не краснел на снятии того, что сторожит (принцип V; окно 103, REQ-1).
#:
#: Литерал лежит РЯДОМ с перечнем сознательно: он не защищает от того, кто правит обе записи разом,
#: — он делает удаление записи ВИДИМЫМ в дифе и красным в прогоне. Второй слой — сверка `covered`
#: с файловым сканом ниже: она краснеет, когда из перечня исчезает последняя запись модуля.
_DECLARED_PRODUCTIVE_TEXTS: dict[str, str] = {
    "B1 ФактПлан": "fact_plan",
    "B2 ФактБрак": "fact_plan",
    "B9a/register": "plan_balances_src",
    "B9a/docs": "plan_balances_src",
    "B9b": "plan_balances_src",
    "sales": "sales_src",
}


def productive_period_sql() -> dict[str, str]:
    """Тексты, в которых SQL выводит `period`, — ровно те, что уходят в БД.

    Собираются СБОРЩИКАМИ, а не `.format()` по месту: вторая редакция сборки разошлась бы с
    продуктивной молча, и тест проверял бы текст, которого в прогоне не бывает.

    Состав перечня продублирован литералом `_DECLARED_PRODUCTIVE_TEXTS` — см. его комментарий.
    """
    return {
        "B1 ФактПлан": fact_plan._sql(fact_plan._B1_SELECT, None),
        "B2 ФактБрак": fact_plan._sql(fact_plan._B2_SELECT, None, " AND pt.КоличествоШт > 0"),
        "B9a/register": plan_balances_src.build_b9a_sql(None, from_docs=False),
        "B9a/docs": plan_balances_src.build_b9a_sql(None, from_docs=True),
        "B9b": plan_balances_src.build_b9b_sql(None),
        "sales": sales_src.build_sales_sql(),
    }


def assert_every_month_start_is_guarded() -> None:
    """В каждом ПЕРЕЧИСЛЕННОМ тексте каждая свёртка даты 1С прикрыта границей «нулевой даты».

    **Что здесь структурно, а что перечислено — граница честная.** Структурен поиск ВНУТРИ текста:
    функция не знает заранее, сколько в запросе мест, где период выводится из даты, и находит их
    регулярным выражением — новый уровень правила внутри уже перечисленного блока попадёт под
    проверку сам. А вот сам ПЕРЕЧЕНЬ текстов (`productive_period_sql`) — ручной, и новый блок в него
    нужно дописать. Чтобы это не было обещанием, которого код не держит (принцип V), полноту
    перечня держит отдельный тест `test_the_list_of_productive_texts_is_complete` ниже.

    Нормализация пробелов обязательна: перенос `CASE WHEN` на другую строку не меняет SQL, но при
    сравнении по сырому тексту дал бы красный «проверки нет» — ложный диагноз, ведущий к починке
    несуществующего дефекта (найдено гейтом `review` окна 101).

    Функция вынесена отдельно, чтобы у мутации был предмет: положительный случай и мутационный
    вызывают ОДНУ проверку, а не две её редакции.
    """
    boundary = min_real_date_sql()
    for name, raw in productive_period_sql().items():
        sql = " ".join(raw.split())
        found = _MONTH_START.finditer(sql)
        starts = [m.group("expr").strip() for m in found]
        assert starts, f"{name}: свёртки даты к началу месяца не найдено — форма периода изменилась"
        for expr in starts:
            guard = f"CASE WHEN {expr} >= {boundary}"
            assert guard in sql, (
                f"{name}: период выводится из {expr}, но проверки реальности даты нет. "
                f"Ожидалась граница {guard!r}. 1С пишет в незаполненный реквизит «нулевую» дату, а "
                "не NULL: без проверки заглушка даёт формально валидный период и перекрывает "
                "переход к следующему уровню правила."
            )


# --- Одна копия на два языка ------------------------------------------------------------------------

def test_the_boundary_is_declared_once() -> None:
    """Граница — ОДНА копия, и реестр это фиксирует данными, а не комментарием."""
    assert LOGIC_COPIES["zero-date-boundary"] == ((onec_conventions, "MIN_REAL_YEAR"),)
    assert min_real_date_sql() == f"'{onec_conventions.MIN_REAL_YEAR:04d}-01-01'"


def test_the_sql_literal_is_computed_at_assembly_not_at_import() -> None:
    """Литерал считается при сборке запроса.

    Посчитанный один раз на импорте, он стал бы ВТОРОЙ копией значения: подмена `MIN_REAL_YEAR` его
    не затронула бы, «симметричная» мутация оказалась бы асимметричной и краснела бы по построению.
    """
    assert min_real_date_sql() == "'1900-01-01'"
    original = onec_conventions.MIN_REAL_YEAR
    try:
        onec_conventions.MIN_REAL_YEAR = 1850
        assert min_real_date_sql() == "'1850-01-01'"
    finally:
        onec_conventions.MIN_REAL_YEAR = original


def test_one_mutation_reddens_both_records_of_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-П1-7: одна подмена границы меняет И Python-правило, И текст SQL.

    Это и есть доказательство, что записей правила две, а копия значения одна. До задачи П1 такой
    мутации не существовало: в SQL границы не было вовсе, а в Python она была константой модуля
    захвата, недоступной сборке запроса.
    """
    stub = date(1850, 6, 15)
    assert not is_real_date(stub), "1850 год — вне разумного диапазона, это заглушка"
    assert real_month_start(stub) is None

    apply_symmetric(monkeypatch, "zero-date-boundary", 1900, 1800)

    # Запись правила номер один — Python.
    assert is_real_date(stub), "подмена границы не затронула Python-правило `period`"
    assert real_month_start(stub) == date(1850, 6, 1)

    # Запись правила номер два — SQL. Та же подмена, тот же вызов.
    for name, sql in productive_period_sql().items():
        assert "'1800-01-01'" in sql, f"{name}: подмена границы не затронула текст SQL"
        assert "'1900-01-01'" not in sql, f"{name}: в тексте осталась прежняя граница"


def test_a_value_copy_cannot_be_mutated_by_a_text_substitution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Подстановка неверного типа — дефект объявления мутации, а не «не подошло».

    Молчаливый `TypeError` из середины оснастки читался бы как поломка теста, а частичное
    применение — как успех. Оба исхода дают ложно-зелёный гейт.
    """
    from tests.support.mutations import MutationNotApplied

    with pytest.raises(MutationNotApplied, match="копия-значение имеет тип int"):
        apply_symmetric(monkeypatch, "zero-date-boundary", "1900", "1800")


def test_a_value_copy_that_does_not_match_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    """Копия-значение, не равная `old`, объявляется НЕ применившейся, а не молча пропускается."""
    from tests.support.mutations import MutationNotApplied

    with pytest.raises(MutationNotApplied, match="мутация НЕ применилась"):
        apply_symmetric(monkeypatch, "zero-date-boundary", 1234, 1800)


# --- Фильтр нулевой даты в SQL ----------------------------------------------------------------------

def test_sql_guards_every_place_where_it_derives_a_period() -> None:
    """Положительный случай: во всех продуктивных текстах граница на месте."""
    assert_every_month_start_is_guarded()


def test_the_third_level_of_the_rule_is_guarded_in_both_sql_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-П1-8: фильтр снят из ОБЕИХ SQL-копий третьего уровня — проверка краснеет.

    Копии третьего уровня две: `fact_plan._B1_SELECT` (уровень 3 блока B1 внутри `COALESCE`) и
    `plan_balances_src._B9B` (период B9b целиком). Мутация симметрична — значит красный доказывает
    работу проверки, а не расхождение копий.
    """
    apply_symmetric(
        monkeypatch,
        "period-third-level-sql",
        "CASE WHEN pl.ДатаОкончанияОтгрузки >= {min_real_date}",
        "CASE WHEN 1 = 1",
    )
    with pytest.raises(AssertionError, match="но проверки реальности даты нет"):
        assert_every_month_start_is_guarded()


def test_the_plan_date_attribute_is_guarded_in_all_four_copies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-П1-9: фильтр снят из ВСЕХ копий CTE `fdp` — проверка краснеет.

    Копий четыре: `fact_plan._CTE`, `plan_balances_src._FDP` и — из-за конкатенации на импорте —
    внутри собранных `_B9A_REG` / `_B9A_DOCS`. Подстановка только в `_FDP` оставила бы исполняемые
    запросы B9a чистыми, то есть мутация вышла бы асимметричной.
    """
    apply_symmetric(
        monkeypatch,
        "period-plan-date-attribute",
        "CASE WHEN tp.ЗначениеОснования_T >= {min_real_date}",
        "CASE WHEN 1 = 1",
    )
    with pytest.raises(AssertionError, match="но проверки реальности даты нет"):
        assert_every_month_start_is_guarded()


def test_the_registry_names_all_four_copies_of_the_plan_date_attribute() -> None:
    """Полнота объявления — данными. Забытая копия оставила бы слепое пятно на новом месте."""
    copies = LOGIC_COPIES["period-plan-date-attribute"]
    assert set(copies) == {
        (fact_plan, "_CTE"),
        (plan_balances_src, "_FDP"),
        (plan_balances_src, "_B9A_REG"),
        (plan_balances_src, "_B9A_DOCS"),
    }
    guard = "CASE WHEN tp.ЗначениеОснования_T >= {min_real_date}"
    for module, attr in copies:
        assert guard in getattr(module, attr), f"{module.__name__}.{attr}: границы нет в копии"


def test_the_two_sql_records_of_the_third_level_are_declared() -> None:
    """Обе SQL-копии третьего уровня объявлены; Python-запись — ОБЪЯВЛЕННЫЙ предел единицы.

    Третья запись правила — код (`grains.resolve_period`), и подстановкой текста она недостижима.
    Это записано в реестре как предел, а не умолчание: равенство трёх записей держат единица
    `zero-date-boundary` (одна копия значения на оба языка) и живой прогон
    `tests/integration/test_zero_date_in_sql.py`.
    """
    assert set(LOGIC_COPIES["period-third-level-sql"]) == {
        (fact_plan, "_B1_SELECT"),
        (plan_balances_src, "_B9B"),
    }


def test_the_list_of_productive_texts_is_complete() -> None:
    """Перечень `productive_period_sql()` объявлен литералом и покрывает все модули `sources`.

    Без этого теста докстринг выше обещал бы полноту, которой код не держит: новый блок, считающий
    период из даты 1С, молча не попал бы под проверку, и «зелёный» означал бы «мы туда не смотрели»
    (принцип V — неполноту не скрывать; найдено гейтом `review` окна 101).

    **Два слоя, и оба обязаны уметь краснеть** (окно 103, REQ-1):

    1. состав перечня совпадает с литералом `_DECLARED_PRODUCTIVE_TEXTS` — удаление ЗАПИСИ краснеет
       здесь. Раньше не краснело нигде: `covered` строился из имён импортированных модулей;
    2. каждый модуль `src/extract/sources`, выводящий период к началу месяца, назван в литерале —
       НОВЫЙ модуль краснеет здесь.

    **Область объявлена ровно та, что сканируется** — каталог `src/extract/sources`, без вложенных
    каталогов. Шире объявлять нельзя: та же форма `DATEADD(month, DATEDIFF(month, 0, …))` есть в
    `src/reconcile/granularity_gate.py` (объявленные формы allow-list), и «все модули `src/**`» дало
    бы ложный красный на тексте, который в БД не уходит вовсе.

    Путь берётся от корня репозитория, а не от `cwd`: иначе тест зелёный только при запуске
    `pytest` из корня (тот же класс, что закрыт в `test_capture_read_path.py`).
    """
    assert set(productive_period_sql()) == set(_DECLARED_PRODUCTIVE_TEXTS), (
        "состав перечня `productive_period_sql()` разошёлся с объявленным "
        f"`_DECLARED_PRODUCTIVE_TEXTS`: лишние {sorted(set(productive_period_sql()) - set(_DECLARED_PRODUCTIVE_TEXTS))}, "
        f"пропавшие {sorted(set(_DECLARED_PRODUCTIVE_TEXTS) - set(productive_period_sql()))}. "
        "Запись, исчезнувшая из перечня, перестаёт проверяться границей «нулевой даты», и это "
        "обязано быть видно красным, а не только в дифе"
    )

    sources = _REPO / "src" / "extract" / "sources"
    pattern = re.compile(r"DATEADD\(month,\s*DATEDIFF\(month,\s*0,")
    derive_period = {
        path.stem
        for path in sources.glob("*.py")
        if pattern.search(path.read_text(encoding="utf-8"))
    }
    assert derive_period, (
        "скан не нашёл НИ ОДНОГО модуля, выводящего период к началу месяца, — значит он ищет не то, "
        "и «полнота» этого теста вакуумна. Проверьте форму выражения в источниках"
    )
    covered = set(_DECLARED_PRODUCTIVE_TEXTS.values())
    assert derive_period <= covered, (
        f"модули {sorted(derive_period - covered)} выводят период из даты 1С, но их текстов нет в "
        "`productive_period_sql()` — граница «нулевой даты» у них не проверяется никем. Допишите "
        "их сборщики в перечень ВМЕСТЕ с блоком, а не после неверного числа в отчёте"
    )
    assert covered <= derive_period, (
        f"в перечне объявлены модули {sorted(covered - derive_period)}, но скан не видит в них "
        "свёртки даты к началу месяца — объявление шире того, что существует, то есть «покрытие» "
        "частью вакуумно"
    )


def test_the_stub_date_still_falls_through_to_the_next_level() -> None:
    """Заглушка не занимает место периода: `COALESCE` в SQL получает `NULL`, а не `1753-01-01`.

    Проверяется формой выражения: `CASE` без `ELSE` даёт `NULL`, и следующий уровень `COALESCE`
    срабатывает. С `ELSE` заглушка перекрыла бы переход — тот самый дефект, из-за которого третий
    уровень правила не исполнялся бы никогда.
    """
    for name, raw in productive_period_sql().items():
        sql = " ".join(raw.split())
        for match in _MONTH_START.finditer(sql):
            tail = sql[match.end():match.end() + 40]
            assert not tail.lstrip().upper().startswith("ELSE"), (
                f"{name}: у проверки реальности даты появился `ELSE` — заглушка снова заняла бы "
                "место периода и перекрыла бы переход к следующему уровню правила"
            )


def test_the_python_rule_still_rejects_the_measured_stubs() -> None:
    """Замеренные заглушки (`1753-01-01`) не являются датой ни на одном уровне.

    Дублирует часть `test_period_and_sentinel.py` намеренно: там предмет — правило `period`
    целиком, здесь — общая граница. Если границу однажды поднимут выше 1753, упадут оба, и это
    правильно.
    """
    for stub in (datetime(1753, 1, 1), date(1753, 1, 1), datetime(1, 1, 1)):
        assert not is_real_date(stub)
        assert real_month_start(stub) is None
