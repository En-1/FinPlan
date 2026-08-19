"""Правило заполнения `period` и сентинел группы `'00000'` — контракт §4.1 и §4.4.

Оба правила решают одну задачу: у колонок регистра `NOT NULL`, а в данных значения законно отсутствуют.
Оба решают её **подстановкой из данных строки**, а не заглушкой, и оба обязаны быть видны в метаданных —
иначе подстановка со временем становится неотличима от настоящего значения.

Мутации, на которых обязано краснеть (конституция 1.5.0, принцип X):

* убрать третий уровень правила `period` — строки без заявки потеряют период;
* включить сентинел в проверку «незнакомый код группы» — список перестанет быть сигналом;
* заполнить `analytic_group_name` читаемой подписью («Без группы») или оставить пустым — первое
  расходится с решением владельца, второе отклоняется сервисом (`422` у всех строк, не только
  сентинельных);
* взять для периода дату прогона вместо `ДатаАктуальности` — сломается свойство «повтор захвата даёт тот
  же `period`», ради которого вариант «текущий месяц» и был отклонён.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from src.capture.analytic_groups import AnalyticGroup, unresolved_group_codes
from src.capture.grains import fold, resolve_period
from src.capture.model import EMPTY_GROUP_CODE, EMPTY_GROUP_NAME
from src.capture.validate import check_rows
from src.models.tab_row import TabRow
from src.transform.context import TransformContext

PLAN_REF = b"\x0a" * 16
OTHER_PLAN = b"\x0b" * 16
GROUP_REF = b"\x02" * 16
GROUP_REF2 = b"\x05" * 16
GROUPS = {
    GROUP_REF: AnalyticGroup(code="00002", name="Массовка"),
    GROUP_REF2: AnalyticGroup(code="00005", name="Цепи"),
}

#: Справочник-зеркало сервиса. Сентинела в нём НЕТ — и это важно: именно поэтому включение сентинела в
#: проверку немедленно дало бы ему вердикт `missing`.
REGISTER = {"00002": ("Массовка", True), "00005": ("Цепи", True)}


def ctx(plan_shipping_end: dict[bytes, date] | None = None) -> TransformContext:
    return TransformContext(
        ks_attr={},
        channel_flags={},
        shish={},
        nom_attrs={},
        warehouse_names={},
        plan_shipping_end=plan_shipping_end or {},
    )


def tab_row(
    source: str = "Остатки",
    period: date | None = None,
    actuality: datetime | None = None,
    plan_ref: bytes | None = None,
    group_ref: bytes | None = GROUP_REF,
) -> TabRow:
    return TabRow(
        source=source,  # type: ignore[arg-type]
        qty_pcs=Decimal("10.000"),
        qty=Decimal("20.500"),
        reserve=None,
        contract_type_ref=None,
        analytic_group_ref=group_ref,
        nomenclature_ref=b"\x03" * 16,
        period=period,
        request_ref=None,
        plan_ref=plan_ref,
        warehouse_sender_ref=None,
        auto_placement=None,
        auto_reservation=None,
        cw_channel_ref=None,
        cw_field3_ref=None,
        actuality_date=actuality,
    )


# --- правило period: три уровня ------------------------------------------------------------------


def test_first_level_own_expression_wins() -> None:
    """Свою дату блока правило не трогает: оно закрывает пропуски, а не переводит блоки на одну ось."""
    row = tab_row(period=date(2026, 5, 1), actuality=datetime(2026, 7, 15))
    assert resolve_period(row, ctx()) == (date(2026, 5, 1), False)


def test_first_level_is_normalised_to_the_month_start() -> None:
    """Колонка описана как плановый период-**месяц**: дата середины месяца в ней означала бы другое поле.

    Блоки, считающие дату сами, и так дают начало месяца — нормализация страхует от источника, который
    однажды отдаст день. Красная на мутации «уровень 1 без `real_month_start`».
    """
    row = tab_row(source="ФактПлан", period=date(2026, 5, 17))
    assert resolve_period(row, ctx()) == (date(2026, 5, 1), False)


def test_second_level_uses_the_request_actuality_month() -> None:
    """`Остатки`/`ОстаткиНепр`/`ЗаяНеСогл` — те, у кого в эталоне литерал «Мес»."""
    row = tab_row(actuality=datetime(2026, 7, 15, 13, 40))
    assert resolve_period(row, ctx()) == (date(2026, 7, 1), False)


def test_third_level_uses_the_plan_shipping_end() -> None:
    """Строки БЕЗ заявки: у `ФактБрак` и у `ОстатокПланов` из `ОстаткиПланов.Итоги` заявки нет.

    Красная на мутации «убрать третий уровень»: без него период не разрешается вовсе, и версию
    отклоняет INV-9.
    """
    row = tab_row(source="ФактБрак", plan_ref=PLAN_REF)
    period, from_plan = resolve_period(row, ctx({PLAN_REF: date(2026, 6, 20)}))
    assert period == date(2026, 6, 1)
    assert from_plan is True, "срабатывание третьего уровня обязано быть отмечено для счётчика"


def test_levels_are_tried_in_order() -> None:
    """Заявка важнее плана: план — последний резерв, а не равноправная ось."""
    row = tab_row(actuality=datetime(2026, 7, 15), plan_ref=PLAN_REF)
    assert resolve_period(row, ctx({PLAN_REF: date(2026, 6, 20)})) == (date(2026, 7, 1), False)


def test_unresolvable_period_stays_none_and_is_not_invented() -> None:
    """Ни своей даты, ни заявки, ни плана — подставлять нечем, выдумывать нельзя (принцип I)."""
    assert resolve_period(tab_row(), ctx()) == (None, False)
    assert resolve_period(tab_row(plan_ref=OTHER_PLAN), ctx({PLAN_REF: date(2026, 6, 20)})) == (
        None,
        False,
    )


def test_zero_date_from_1c_is_not_a_period_at_any_level() -> None:
    """1С пишет в незаполненную дату «нулевую» (`0001-01-01`) — это не дата, а её отсутствие.

    Первая редакция этого теста утверждала ОБРАТНОЕ — что нулевая дата становится периодом — и тем
    зафиксировала дыру как норму (найдено гейтом `verifier`). Цена дыры двойная: строка получала бы
    формально валидный период «январь 1 года», проходила бы `NOT NULL` сервиса и INV-9, а заодно
    нулевая дата **перекрывала бы** переход к следующему уровню правила.
    """
    # Уровень 3: нулевая дата плана не годится — период не разрешается вовсе.
    assert resolve_period(tab_row(source="ФактБрак", plan_ref=PLAN_REF), ctx({PLAN_REF: date(1, 1, 1)})) == (
        None,
        False,
    )

    # Уровень 2: нулевая `ДатаАктуальности` не годится и НЕ мешает уровню 3 подобрать период.
    row = tab_row(source="ФактБрак", actuality=datetime(1, 1, 1), plan_ref=PLAN_REF)
    assert resolve_period(row, ctx({PLAN_REF: date(2026, 6, 20)})) == (date(2026, 6, 1), True)

    # Уровень 1: нулевая своя дата блока тоже не годится.
    own_zero = tab_row(source="ФактБрак", period=date(1, 1, 1), plan_ref=PLAN_REF)
    assert resolve_period(own_zero, ctx({PLAN_REF: date(2026, 6, 20)})) == (date(2026, 6, 1), True)

    # И ни одного уровня — `None`, который отклонит INV-9.
    assert resolve_period(tab_row(actuality=datetime(1, 1, 1)), ctx()) == (None, False)


def test_a_real_date_just_above_the_boundary_is_accepted() -> None:
    """Граница не должна отсекать настоящие давние даты: фильтр про нулевую дату, а не про «старое»."""
    from src.capture.grains import real_month_start

    assert real_month_start(date(1900, 5, 17)) == date(1900, 5, 1)
    assert real_month_start(date(1899, 12, 31)) is None
    assert real_month_start(None) is None


def test_period_does_not_depend_on_the_run_date() -> None:
    """Свойство, ради которого «текущий месяц» отклонён: повтор захвата даёт ТОТ ЖЕ период.

    Красная на мутации «взять дату прогона вместо `ДатаАктуальности`»: значение перестало бы выводиться
    из строки, отпечаток стал бы функцией дня запуска, а повторная публикация того же момента получала бы
    `409` — уже навсегда, потому что уникальность стоит на (`as_of`, `grain`).
    """
    row = tab_row(actuality=datetime(2026, 3, 10))
    assert resolve_period(row, ctx())[0] == date(2026, 3, 1)
    assert resolve_period(row, ctx())[0] == date(2026, 3, 1)
    assert resolve_period(row, ctx())[0] != date.today().replace(day=1) or date.today().replace(
        day=1
    ) == date(2026, 3, 1), "период совпал с текущим месяцем — проверка вырождена, поменяйте фикстуру"


def test_invariant_rejects_a_row_whose_period_never_resolved() -> None:
    """INV-9: колонка регистра `NOT NULL`, но отклоняем мы своим инвариантом и с разбивкой по источникам.

    Иначе тот же отказ пришёл бы `422` от сервиса — за минуты до конца прогона и без разбивки.
    """
    from tests.contract.test_publish_payload import summary_row

    ok = summary_row(period=date(2026, 5, 1))
    assert [v.code for v in check_rows([ok], "summary")] == []

    broken = summary_row(period=None)
    violations = check_rows([broken], "summary")
    assert [v.code for v in violations] == ["INV-9"]
    assert "ФактПлан" in str(violations[0]), "в диагностике нет разбивки по источникам"


def test_the_plan_lookup_is_cut_off_by_as_of() -> None:
    """Третий уровень выводит ИЗМЕРЕНИЕ строки, поэтому шапка плана обязана читаться на `as_of`.

    Без отсечки правка `ДатаОкончанияОтгрузки` после `as_of` меняла бы `period` уже зафиксированной
    версии, а с ним отпечаток и ключ идемпотентности: повторная публикация того же момента получила бы
    `409` навсегда. Остальные лукапы контекста — атрибутивные и не отсекаются сознательно
    (конституция 1.4.0), поэтому проверяется именно этот запрос.

    Проверка по исходнику: запрос требует живого соединения, а различие «отсечён / не отсечён» видно
    только в тексте SQL. Красная на мутации «убрать `as_of_clause` из лукапа плана».
    """
    import pathlib as _pathlib

    source = (_pathlib.Path(__file__).resolve().parents[2] / "src/transform/context.py").read_text(
        encoding="utf-8"
    )
    plan_query_at = source.index("pl.ДатаОкончанияОтгрузки AS shipping_end")
    tail = source[plan_query_at : plan_query_at + 700]
    assert 'as_of_clause(as_of, "pl")' in tail, (
        "лукап даты окончания отгрузки читается без отсечки по as_of — период перестал быть "
        "воспроизводимым"
    )


def test_load_context_accepts_as_of() -> None:
    """Момент обязан доезжать до контекста: без параметра отсечку применить нечем."""
    import inspect

    from src.transform.context import load_context

    assert "as_of" in inspect.signature(load_context).parameters


# --- сентинел группы ----------------------------------------------------------------------------


def test_row_without_a_group_gets_the_sentinel_in_both_columns() -> None:
    """Код `'00000'` И наименование `'00000'` (контракт §4.4, уточнено 2026-08-18 по замеру сервиса).

    Прежняя редакция требовала **пустого** наименования ради сверки колонка-в-колонку с эталоном. Замер
    это обоснование снял: сервис отклоняет пустое наименование у **всех** строк, а не только у
    сентинельных, — значит равенство с пустой ячейкой эталона недостижимо при любом значении. Из непустых
    выбран `'00000'`: повторяет сентинел кода, читается как заглушка и не столкнётся с реальным
    наименованием.

    Красная на мутации «читаемая подпись вместо сентинела» («Без группы») и на «вернуть пустую строку»:
    первое разошлось бы с решением, второе снова упёрлось бы в `422`.
    """
    folded = fold(
        [tab_row(source="ФактПлан", period=date(2026, 5, 1), group_ref=None)], ctx(), GROUPS, "summary"
    )
    assert len(folded.rows) == 1
    assert folded.rows[0].analytic_group_code == EMPTY_GROUP_CODE == "00000"
    assert folded.rows[0].analytic_group_name == EMPTY_GROUP_NAME == "00000"


def test_sentinel_name_is_not_empty_and_not_a_readable_caption() -> None:
    """Обе отвергнутые альтернативы названы прямо: пусто — `422`, «Без группы» — не решение владельца."""
    assert EMPTY_GROUP_NAME, "пустое наименование сервис отклоняет у всех строк (замер 2026-08-18)"
    assert EMPTY_GROUP_NAME == EMPTY_GROUP_CODE, "единое «все нули» для пустоты (§4.4)"
    assert not EMPTY_GROUP_NAME.strip("0 "), "заглушка не должна быть читаемой подписью"


def test_sentinel_keeps_the_five_digit_format() -> None:
    """`'0'` был бы тоже свободен, но ронял бы любую проверку вида `LEN(code) = 5`."""
    assert len(EMPTY_GROUP_CODE) == 5
    assert EMPTY_GROUP_CODE.isdigit()


def test_a_resolved_group_keeps_its_own_code_and_name() -> None:
    """Обратная сторона: сентинел не подменяет настоящую группу."""
    folded = fold(
        [tab_row(source="ФактПлан", period=date(2026, 5, 1))], ctx(), GROUPS, "summary"
    )
    assert folded.rows[0].analytic_group_code == "00002"
    assert folded.rows[0].analytic_group_name == "Массовка"


def test_sentinel_is_excluded_from_the_unknown_code_check() -> None:
    """Обязательное условие §4.4.

    Красная на мутации «включить сентинел в проверку»: сентинела в зеркале нет, поэтому он немедленно
    получил бы вердикт `missing` — и оказался бы в списке КАЖДОГО захвата, утопив единственный сигнал,
    ради которого список существует: «в BI появилась новая группа».
    """
    assert unresolved_group_codes({EMPTY_GROUP_CODE}, REGISTER) == {}
    assert unresolved_group_codes({EMPTY_GROUP_CODE, "00002"}, REGISTER) == {}


def test_a_genuinely_new_group_is_still_reported_next_to_the_sentinel() -> None:
    """Исключение сентинела не должно глушить настоящий сигнал — иначе лечение хуже болезни."""
    assert unresolved_group_codes({EMPTY_GROUP_CODE, "00099"}, REGISTER) == {"00099": "missing"}


def test_sentinel_rows_do_not_violate_any_invariant() -> None:
    """Сентинел в ОБЕИХ колонках инварианты проходит — это штатная конвенция, а не дефект."""
    from tests.contract.test_publish_payload import summary_row

    row = summary_row(
        period=date(2026, 5, 1),
        analytic_group_code=EMPTY_GROUP_CODE,
        analytic_group_name=EMPTY_GROUP_NAME,
    )
    assert check_rows([row], "summary") == []


def test_empty_group_columns_are_rejected_by_inv_10() -> None:
    """Пустота в колонках группы — дефект проводки: отсутствие обозначается сентинелом, а не пустотой.

    Сервис отклоняет пустое значение у ВСЕХ строк, поэтому без своего инварианта отказ пришёл бы `422`
    за минуты до конца прогона и без разбивки по источникам — то же, от чего INV-9 защищает `period`.
    """
    from tests.contract.test_publish_payload import summary_row

    no_code = summary_row(period=date(2026, 5, 1), analytic_group_code="")
    assert "INV-10" in [v.code for v in check_rows([no_code], "summary")]

    no_name = summary_row(period=date(2026, 5, 1), analytic_group_name="")
    assert "INV-10" in [v.code for v in check_rows([no_name], "summary")]

    # В диагностике назван источник — иначе на 144 тыс. строк непонятно, где искать.
    violations = check_rows([no_name], "summary")
    assert "ФактПлан" in str(violations[0])


# --- счётчики в метаданных ----------------------------------------------------------------------


def test_fold_counts_sentinel_rows() -> None:
    """Без счётчика через полгода не отличить настоящую группу от заглушки."""
    # Оба источника — `ФактПлан`: в `summary` попадают только строки с `use_flag = 1`, и счётчик
    # считает именно принятые. Смешивать сюда источник, который отфильтруется, значило бы проверять
    # фильтр, а не счётчик.
    rows = [
        tab_row(source="ФактПлан", period=date(2026, 5, 1), group_ref=None),
        tab_row(source="ФактПлан", period=date(2026, 6, 1), group_ref=None),
        tab_row(source="ФактПлан", period=date(2026, 5, 1)),
    ]
    folded = fold(rows, ctx(), GROUPS, "summary")
    assert len(folded.rows) == 3, "фикстура должна давать три разных ключа"
    assert folded.empty_group_rows == 2
    assert folded.period_from_plan_rows == 0


def test_fold_counts_rows_whose_period_came_from_the_plan() -> None:
    """Без счётчика строки с неразрешённой датой плана исчезли бы из вида совсем."""
    rows = [
        tab_row(source="ФактПлан", plan_ref=PLAN_REF),
        tab_row(source="ФактПлан", plan_ref=PLAN_REF, group_ref=GROUP_REF2),
        tab_row(source="ФактПлан", period=date(2026, 5, 1)),
    ]
    folded = fold(rows, ctx({PLAN_REF: date(2026, 6, 20)}), GROUPS, "summary")
    assert folded.period_from_plan_rows == 2
    assert folded.empty_group_rows == 0


def test_counters_are_zero_when_no_convention_applied() -> None:
    """Ноль и «не считали» обязаны различаться: ноль — это утверждение, что подстановок не было."""
    folded = fold([tab_row(source="ФактПлан", period=date(2026, 5, 1))], ctx(), GROUPS, "summary")
    assert (folded.empty_group_rows, folded.period_from_plan_rows) == (0, 0)


def test_counters_are_measured_in_capture_rows_not_tab_rows() -> None:
    """Единицы счётчиков — строки ЗАХВАТА, чтобы их можно было сопоставлять с `row_count`.

    Первая редакция считала до свёртки и давала 261 при `row_count = 729`: выглядело как «36 % строк с
    заглушкой», хотя это были 261 строка `#таб` из 83 143. Счётчик, единицы которого расходятся с
    `row_count`, вводит в заблуждение ровно тот аудит, ради которого заведён.
    """
    same_key = [
        tab_row(source="ФактПлан", period=date(2026, 5, 1), group_ref=None) for _ in range(3)
    ]
    folded = fold(same_key, ctx(), GROUPS, "summary")
    assert len(folded.rows) == 1, "фикстура должна давать один ключ, иначе проверка ничего не значит"
    assert folded.empty_group_rows == 1, "три строки #таб свернулись в одну — счётчик обязан дать 1"
    assert folded.empty_group_rows <= len(folded.rows), "счётчик не может превышать row_count"


def test_period_from_plan_counter_is_also_in_capture_rows() -> None:
    same_key = [tab_row(source="ФактПлан", plan_ref=PLAN_REF) for _ in range(4)]
    folded = fold(same_key, ctx({PLAN_REF: date(2026, 6, 20)}), GROUPS, "summary")
    assert len(folded.rows) == 1
    assert folded.period_from_plan_rows == 1
    assert folded.period_from_plan_rows <= len(folded.rows)


# --- лукапы плана: атрибутивный без отсечки, датный с отсечкой -----------------------------------


def test_attribute_lookup_of_the_plan_is_not_cut_off() -> None:
    """Наименование вида плана — атрибутивный лукап, и он не отсекается (конституция 1.4.0).

    Отсекать его вместе с датой нельзя: `WHERE … AND pl.AdmInserted < …` убирает строку целиком, и у
    плана, созданного после `as_of`, пропало бы наименование вида плана — а с ним признак «Ручник» в
    `detail`. Проверяется по выходу чистого сборщика, а не поиском подстроки в исходнике.
    """
    from src.transform.context import plan_attrs_sql

    sql = plan_attrs_sql("?, ?")
    assert "vp.Наименование" in sql
    assert "AdmInserted" not in sql, "атрибутивный лукап отсекается — потеряется вид плана"


def test_shipping_end_lookup_is_cut_off_by_as_of() -> None:
    """`ДатаОкончанияОтгрузки` — источник `period`, то есть измерение строки: отсечка обязательна.

    Без неё правка даты после `as_of` меняла бы период уже зафиксированной версии, а с ним отпечаток и
    ключ идемпотентности: повторная публикация того же момента получила бы `409` навсегда.
    """
    from datetime import datetime as _dt

    from src.transform.context import plan_shipping_end_sql

    cut = plan_shipping_end_sql("?, ?", _dt(2026, 8, 19, 8, 57, 38))
    assert "ДатаОкончанияОтгрузки" in cut
    assert "AdmInserted" in cut, "лукап даты отгрузки не отсечён — период перестал быть воспроизводимым"

    # Без момента отсечки нет — так работают прочие вызывающие `load_context`.
    assert "AdmInserted" not in plan_shipping_end_sql("?, ?", None)


def test_the_two_plan_lookups_are_separate_queries() -> None:
    """Разделение — суть правки: одна выборка не может быть одновременно отсечённой и неотсечённой."""
    from datetime import datetime as _dt

    from src.transform.context import plan_attrs_sql, plan_shipping_end_sql

    attrs = plan_attrs_sql("?")
    dates = plan_shipping_end_sql("?", _dt(2026, 8, 19, 8, 57, 38))
    assert "ДатаОкончанияОтгрузки" not in attrs
    assert "vp.Наименование" not in dates


def test_a_group_resolved_only_partially_in_bi_is_not_resolved() -> None:
    """Группа с пустым кодом ИЛИ пустым наименованием не разрешает строку — она получит сентинел.

    Обе колонки регистра `NOT NULL`, и сервис отклоняет пустое значение у всех строк: принять такую
    группу значило бы получить `422` за минуты до конца прогона. Мутация «принимать неполную группу»
    выживала, пока правило было условием внутри функции, требующей БД (найдено на code-review).
    """
    from src.capture.analytic_groups import is_resolved_group

    assert is_resolved_group("00002", "Массовка") is True
    assert is_resolved_group("", "Массовка") is False
    assert is_resolved_group("00002", "") is False
    assert is_resolved_group("", "") is False


def test_load_bi_groups_actually_applies_the_predicate() -> None:
    """Проводка: корректный предикат, который не вызывают, — мёртвый код.

    Мутация «не вызывать `is_resolved_group`» выживала: числа предиката проверены отдельно, а его
    подключение — нет. `load_bi_groups` требует соединения, поэтому проверяется по исходнику.
    """
    import ast
    import pathlib as _pathlib

    tree = ast.parse(
        (_pathlib.Path(__file__).resolve().parents[2] / "src/capture/analytic_groups.py").read_text(
            encoding="utf-8"
        )
    )
    func = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "load_bi_groups"
    )
    called = [
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "is_resolved_group"
    ]
    assert called, "is_resolved_group не вызывается из load_bi_groups — отбраковка мертва"
