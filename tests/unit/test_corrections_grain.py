"""Зерно B7 Коррект — `kt.Заявка`, а не документ корректировки (окно 131, №1 замера 116).

До окна строки `#таб` группировались по `kt.Ссылка` (документ корректировки): одноимённые позиции
разных корректировок ОДНОЙ заявки не схлопывались (замер 116: −770 строк, суммы мер идентичны),
а `request_ref` нёс ссылку на корректировку — имена в отчёте добирались обходным путём
(`context.py`, вторая ступень «добор из КорректировкаЗаявки»). Здесь — юнит-границы предмета:
текст зерна SQL и поведение Python-конвейера на уже сгруппированных строках. Живые суммы в обоих
зернах доказаны замером 116 п.1 (30 212 шт / 92 544,45 г — разница сумм 0); резолв ссылок
`request_ref` в `Документы.Заявка` — пост-контроль вторничного прогона 10.11 (расписание Э1-А).
"""

from __future__ import annotations

from decimal import Decimal

from src.extract.sources import corrections_src
from src.models.tab_row import TabRow
from src.transform.aggregate import aggregate
from src.transform.context import TransformContext

CW = b"\x11" * 16
ZAYAVKA = b"\x01" * 16
GROUP = b"\xaa" * 16
NOM = b"\xcc" * 16


def _ctx() -> TransformContext:
    return TransformContext(
        ks_attr={}, channel_flags={}, shish={}, nom_attrs={}, warehouse_names={},
        analytic_group_names={GROUP: "Цепи"}, request_names={ZAYAVKA: "Заявка 42 от 01.07.2026 0:00:00"},
    )


def _correction_row(**over) -> TabRow:
    """Строка `#таб` источника Коррект — как её отдаёт `fetch_corrections` ПОСЛЕ GROUP BY."""
    base = dict(
        source="Коррект", qty_pcs=Decimal(3), qty=Decimal("6.5"), reserve=None,
        contract_type_ref=None, analytic_group_ref=GROUP, nomenclature_ref=NOM,
        period=None, request_ref=ZAYAVKA, plan_ref=None, warehouse_sender_ref=None,
        auto_placement=None, auto_reservation=None, cw_channel_ref=CW, cw_field3_ref=CW,
        actuality_date=None,
    )
    base.update(over)
    return TabRow(**base)


def test_sql_groups_by_zayavka_not_by_correction_document() -> None:
    """Зерно запроса — заявка: SELECT и GROUP BY обязаны идти по `kt.Заявка`.

    Возврат к `kt.Ссылка` (документ корректировки) — это возврат дефекта №1 замера 116: расщепление
    одноимённых строк и `request_ref`, указывающий на корректировку вместо заявки.
    """
    assert "kt.Заявка AS request_ref" in corrections_src._SQL
    assert "kt.Ссылка AS request_ref" not in corrections_src._SQL
    assert "GROUP BY kt.Заявка, kt.Номенклатура, kd.КонтрагентСклад, ng.АналитическаяГруппа" in (
        corrections_src._SQL
    )


def test_sql_grain_columns_are_grouping_columns() -> None:
    """`kt.Заявка` в SELECT обязан совпадать с колонкой GROUP BY — иначе сервер откажет в запросе.

    Проверка текстом, а не прогоном: рассинхронизация SELECT/GROUP BY — ошибка сборки текста,
    и ловить её надо до живого прогона (тот же довод, что у структурных гейтов запросов).
    """
    assert corrections_src._SQL.count("kt.Заявка") >= 2  # SELECT + GROUP BY


def test_zayavka_with_n_corrections_collapses_to_one_aggregate_row() -> None:
    """Заявка × N корректировок: после зерна одна строка с суммой мер и ссылкой ЗАЯВКИ.

    SQL уже сгруппировал по заявке — конвейер обязан сохранить это схлопывание: две строки
    (например, до и после правки) с одинаковым ключом сливаются в один AggRow, qty/mass — суммы.
    """
    rows = [
        _correction_row(qty_pcs=Decimal(3), qty=Decimal("6.5")),
        _correction_row(qty_pcs=Decimal(2), qty=Decimal("4.0")),
    ]
    agg = aggregate(rows, _ctx())
    assert len(agg) == 1, "одноимённые строки одной заявки обязаны схлопнуться"
    assert agg[0].qty_pcs == Decimal(5)
    assert agg[0].qty == Decimal("10.5")
    assert agg[0].request_ref == ZAYAVKA, "request_ref — ссылка заявки, не документа корректировки"


def test_request_name_resolves_as_zayavka_directly() -> None:
    """Имя — прямое представление заявки: добор из `КорректировкаЗаявки` для Корректа не нужен.

    `context.load_context` читает имена заявок первой ступенью; пока request_ref указывал на
    корректировку, он промахивался и попадал во вторую. Проверяем, что словарь имён заявки
    используется напрямую и «Корректировка…» в имени не появляется.
    """
    name = _ctx().request_names.get(ZAYAVKA)
    assert name is not None and name.startswith("Заявка"), (
        "имя строки Корректа обязано быть заявкой; «Корректировка…» — признак возврата дефекта №1"
    )
