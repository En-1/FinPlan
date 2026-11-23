"""Окно 152: справочник ГруппировкиСкладов в домене — анти-фильтр ДопРозн + ветки «ОСП ТТ».

Первоисточник — `out/Запрос_1с.txt` (дословность): оба под-SELECT'а ДопРозн несут
`(НЕ ГруппировкаСклада.Наименование ПОДОБНО "Магазины ОСП%" ИЛИ ЕСТЬ NULL)`; ветка «ОСП ТТ»
таб2 стоит ПОСЛЕ «Концепт» и ДО «КЗХ» — и в ТипСклад, и в ТипСкладОст. GUID группы НЕ
хардкодится: связка по наименованию через JOIN (как у 1С). До окна 152 справочник не был
синхронизирован в BI (замер 09.11) — допущение Б3, закрыто 23.11.
"""

from __future__ import annotations

import inspect

import pytest

from src.extract.sources import goods_balances_src as gbs


# --- REQ-1: анти-фильтр «Магазины ОСП%» в ДопРозн (обе части UNION) -----------------------------

def _dop_into() -> str:
    """Блок #dop фазы 1: сегмент от `INTO #dop` до точки с запятой."""
    return gbs._PHASE1.split("INTO #dop", 1)[1].split(";", 1)[0]


def _require_dop_antifilter(dop: str) -> None:
    """Анти-фильтр ДопРозн дословно из 1С (строки 17–52 первоисточника): LEFT JOIN справочника
    и `(НЕ Наименование ПОДОБНО "Магазины ОСП%" ИЛИ ЕСТЬ NULL)` — в ОБОИХ под-запросах;
    склады без группировки остаются (`OR gg.Наименование IS NULL`)."""
    join = f"LEFT JOIN {gbs._GRUP} gg ON gg.Ссылка = s.ГруппировкаСклада"
    assert dop.count(join) == 2, "анти-фильтр обязан быть в ОБОИХ под-запросах ДопРозн"
    predicate = "AND (gg.Наименование NOT LIKE N'Магазины ОСП%' OR gg.Наименование IS NULL)"
    assert dop.count(predicate) == 2, "анти-фильтр дословен, включая «ИЛИ NULL», в обоих"


def test_dop_antifilter_pinned_in_both_union_parts() -> None:
    _require_dop_antifilter(_dop_into())


def test_dop_antifilter_removal_mutation_is_red() -> None:
    """Мутация «анти-фильтр удалён» (возврат к состоянию до окна 152) обязана краснить пин."""
    dop = _dop_into()
    mutated_dop = dop.replace(
        f"    LEFT JOIN {gbs._GRUP} gg ON gg.Ссылка = s.ГруппировкаСклада\n", ""
    ).replace(
        "      AND (gg.Наименование NOT LIKE N'Магазины ОСП%' OR gg.Наименование IS NULL)\n", ""
    )
    assert mutated_dop != dop, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_dop_antifilter(mutated_dop)


# --- REQ-2: ветки «ОСП ТТ» в wh_type/wh_type_rest (позиция таб2 дословна) -----------------------

def _require_osp_tt_branches(tail: str) -> None:
    """Ветка «ОСП ТТ» — в wh_type (gg1 к s1) и wh_type_rest (gg2 к s2); позиция первоисточника
    (таб2, строки ~744–770): ПОСЛЕ «Концепт», ДО «КЗХ» — и в ТипСклад, и в ТипСкладОст."""
    assert f"LEFT JOIN {gbs._GRUP} gg1 ON gg1.Ссылка = s1.ГруппировкаСклада" in tail
    assert f"LEFT JOIN {gbs._GRUP} gg2 ON gg2.Ссылка = s2.ГруппировкаСклада" in tail
    wh_type_case = tail.split("AS wh_type", 1)[0]
    wh_type_rest_case = tail.split("AS wh_type", 1)[1].split("AS wh_type_rest", 1)[0]
    for fragment, alias in ((wh_type_case, "gg1"), (wh_type_rest_case, "gg2")):
        branch = f"WHEN {alias}.Наименование LIKE N'Магазины ОСП%' THEN N'ОСП ТТ'"
        assert branch in fragment, f"ветка «ОСП ТТ» пропала из CASE ({alias})"
        concept = fragment.index("N'Концепт'")
        osp_tt = fragment.index(branch)
        kzh = fragment.index("N'КЗХ'")
        assert concept < osp_tt < kzh, f"позиция дословна ({alias}): после «Концепт», до «КЗХ»"


def test_osp_tt_branches_pinned_in_wh_type_and_rest() -> None:
    _require_osp_tt_branches(gbs._TAIL)


def test_osp_tt_branches_removal_mutation_is_red() -> None:
    """Мутация «ветки „ОСП ТТ“ удалены из обоих CASE» (возврат к состоянию до окна 152)."""
    mutated = gbs._TAIL.replace(
        "                WHEN gg1.Наименование LIKE N'Магазины ОСП%' THEN N'ОСП ТТ'\n", ""
    ).replace(
        "                WHEN gg2.Наименование LIKE N'Магазины ОСП%' THEN N'ОСП ТТ'\n", ""
    )
    assert mutated != gbs._TAIL, "мутация не применилась"
    with pytest.raises(AssertionError):
        _require_osp_tt_branches(mutated)


# --- REQ-3: живых допущений про ГруппировкиСкладов в модуле нет ---------------------------------

def test_no_stale_gruppirovka_assumptions_in_module() -> None:
    """Греп «ДОПУЩЕНИЕ» по goods_balances_src.py не находит живых допущений про
    ГруппировкиСкладов: докстринг шапки, комментарий #dop, комментарий _TAIL и лог-примечание
    переписаны окном 152 (допущение Б3 закрыто синхронизацией справочника)."""
    module_source = inspect.getsource(gbs)
    for stale in ("не синхронизирован", "ОПУЩЕН", "пропущена"):
        assert stale not in module_source, f"в модуле осталось живое допущение: {stale!r}"
