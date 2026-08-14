"""Словарь каналов 8 → 8 и разрешимость в направления — FR-013…FR-016.

Проверяется то, что ломается тихо: биекция (два внутренних канала не должны склеиться в один
отчётный), полнота (все значения `classify_channel` принадлежат списку восьми) и разрешимость
(каждое отчётное имя имеет направление в `dict_plan_direction`).

Список направлений — фикстура замера `app_fin_plan_db.dbo.dict_plan_direction` от 2026-08-14
(`specs/004-registr-vyborki/research.md` §6). Живая сверка справочника — вне юнит-теста; здесь важно,
что наши восемь имён разрешаются в значения, которые в справочнике **есть**.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from src.capture.channels import (
    CHANNEL_TO_DIRECTION,
    REPORT_CHANNELS,
    UnknownChannelError,
    rename_legacy_keys,
    to_internal,
    to_report,
)

# Замер dict_plan_direction 2026-08-14: 8 значений, все активны. `Итого` — агрегат справочника,
# из расчёта не пишется (контракт §4.5), поэтому приёмником канала быть не может.
DICT_PLAN_DIRECTION = frozenset(
    {"ВЭД", "Е-ком", "Итого", "Казахстан", "ОПТ заявки", "ОПТ остатки", "Розница", "Сети"}
)

LEGACY_CHANNELS = ("Выст", "ВЭД", "Е-ком", "Казахстан", "ОСП", "Розн", "Сетевики+ТМ", "Суриков")


def test_mapping_is_eight_to_eight() -> None:
    assert len(LEGACY_CHANNELS) == 8
    assert len(REPORT_CHANNELS) == 8


def test_mapping_is_a_bijection() -> None:
    """Обратный проход обязан вернуть исходное значение — иначе сверка потеряет разрешающую способность."""
    for legacy in LEGACY_CHANNELS:
        assert to_internal(to_report(legacy)) == legacy
    for report in REPORT_CHANNELS:
        assert to_report(to_internal(report)) == report


def test_two_different_internal_channels_stay_distinguishable() -> None:
    """`Суриков` и `ОСП` — РАЗНЫЕ каналы; их склейка спрятала бы ошибку атрибуции.

    Пара «Клиенты ОСП» / «Остатки ОСП» приходит из двух разных внутренних каналов, а не из разбиения
    одного по типу источника (контракт §4.5).
    """
    assert to_report("Суриков") == "Клиенты ОСП"
    assert to_report("ОСП") == "Остатки ОСП"
    assert to_report("Суриков") != to_report("ОСП")


def test_unchanged_channels_are_identity() -> None:
    assert to_report("Е-ком") == "Е-ком"
    assert to_report("Казахстан") == "Казахстан"


def test_unknown_channel_is_rejected_not_passed_through() -> None:
    """Молчаливый пропуск дал бы девятое значение канала в захвате и упал бы только на INV-1."""
    with pytest.raises(UnknownChannelError):
        to_report("Неведомый")
    with pytest.raises(UnknownChannelError):
        to_internal("Неведомый")


# --- Разрешимость в направления (задел этапа 3) ----------------------------------------------------

def test_every_report_channel_resolves_to_a_direction() -> None:
    assert set(CHANNEL_TO_DIRECTION) == REPORT_CHANNELS


def test_every_direction_exists_in_the_dictionary() -> None:
    unknown = sorted(set(CHANNEL_TO_DIRECTION.values()) - DICT_PLAN_DIRECTION)
    assert not unknown, f"направления отсутствуют в dict_plan_direction: {unknown}"


def test_directions_collapse_only_where_the_contract_says_so() -> None:
    """На выходе схлопывание допустимо ровно одно: «Остатки Выст» + «Остатки ОСП» → `ОПТ остатки`."""
    collapsed = [
        d for d in set(CHANNEL_TO_DIRECTION.values())
        if sum(1 for v in CHANNEL_TO_DIRECTION.values() if v == d) > 1
    ]
    assert collapsed == ["ОПТ остатки"]
    assert CHANNEL_TO_DIRECTION["Остатки Выст"] == CHANNEL_TO_DIRECTION["Остатки ОСП"]


def test_aggregate_direction_is_not_a_target() -> None:
    """`Итого` — агрегат справочника: из расчёта в него писать нельзя."""
    assert "Итого" not in set(CHANNEL_TO_DIRECTION.values())


# --- Сверка со стороной эталона --------------------------------------------------------------------

def test_legacy_golden_keys_are_renamed() -> None:
    renamed = rename_legacy_keys({"Розн": 1, "ОСП": 2, "Суриков": 3})
    assert renamed == {"Розница": 1, "Остатки ОСП": 2, "Клиенты ОСП": 3}


def test_renaming_is_idempotent() -> None:
    """Повторное применение к уже переименованному golden не должно ломать сверку."""
    once = rename_legacy_keys({"Розн": 1})
    assert rename_legacy_keys(once) == once


def test_renaming_rejects_an_unknown_key() -> None:
    with pytest.raises(UnknownChannelError):
        rename_legacy_keys({"Неведомый": 1})


# --- Полнота: classify_channel не может вернуть значение вне словаря --------------------------------

def test_classify_channel_returns_only_report_names() -> None:
    """Проверка по исходнику: все `return` классификатора — константы канала из словаря.

    Тест на фикстурах покрыл бы только пройденные ветви; здесь проверяются **все** без БД.
    """
    source = pathlib.Path("src/transform/channel.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    func = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "classify_channel"
    )
    returned = {
        node.value.id
        for node in ast.walk(func)
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Name)
    }
    assert returned, "классификатор не возвращает именованных констант — проверка была бы пустой"

    from src.transform import channel as channel_module

    values = {getattr(channel_module, name) for name in returned}
    assert values <= REPORT_CHANNELS, f"вне словаря каналов: {sorted(values - REPORT_CHANNELS)}"
