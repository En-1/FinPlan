"""Незнакомый код аналитической группы — предупреждение в метаданных, а не отказ захвата.

Правило изменено 2026-08-18 по реализации сервиса: `capture/load` такие коды **принимает** и
возвращает списком. Прежнее правило (`assert_groups_resolvable` + инвариант INV-2) роняло захват — и,
как выяснилось при переходе, **не было закрыто ни одним тестом**: снятие обоих не покраснело ни на
одной проверке. Поэтому новое правило заводится сразу с проверками, которые умеют падать
(конституция 1.5.0, принцип X): и на «перестали замечать», и на «снова начали отклонять».

Почему предупреждение, а не отказ: `dict_analytic_group` — зеркало, которое наполняет соседний контур.
Новая группа появляется в BI раньше, и отказ наказывал бы корректный захват за отставание чужого
справочника ровно в тот день, когда группу завели.
"""

from __future__ import annotations

from decimal import Decimal

from src.capture.analytic_groups import unresolved_group_codes
from src.capture.model import CAPTURE_SOURCES
from src.capture.validate import check_rows
from tests.contract.test_publish_payload import summary_row

#: Справочник-зеркало: код активен, код неактивен. Третий («00099») в нём отсутствует вовсе.
REGISTER = {"00002": ("Массовка", True), "00003": ("Снята с учёта", False)}


def test_known_active_code_is_not_reported() -> None:
    assert unresolved_group_codes({"00002"}, REGISTER) == {}


def test_missing_code_is_reported() -> None:
    assert unresolved_group_codes({"00002", "00099"}, REGISTER) == {"00099": "missing"}


def test_inactive_code_is_reported_with_its_own_reason() -> None:
    """Неактивная группа непригодна для сопоставления, но лечится иначе — активацией, не заведением."""
    assert unresolved_group_codes({"00003"}, REGISTER) == {"00003": "inactive"}


def test_missing_and_inactive_stay_distinguishable() -> None:
    """Слить их в один список нельзя: «завести код» и «включить код» — разные действия."""
    verdicts = unresolved_group_codes({"00099", "00003"}, REGISTER)
    assert verdicts == {"00003": "inactive", "00099": "missing"}


def test_codes_are_listed_individually_and_sorted() -> None:
    """Перечисляются конкретные коды: «есть незнакомые» не позволяет их завести."""
    assert list(unresolved_group_codes({"00099", "00003", "00098"}, REGISTER)) == [
        "00003",
        "00098",
        "00099",
    ]


def test_unknown_code_does_not_violate_any_invariant() -> None:
    """Захват со незнакомым кодом обязан проходить инварианты: это предупреждение, не отказ."""
    rows = [summary_row(analytic_group_code="00099", analytic_group_name="Новая группа")]
    assert check_rows(rows, "summary") == []


def test_invariants_still_reject_a_genuinely_broken_row() -> None:
    """Смягчение касается ТОЛЬКО кодов групп: остальные инварианты продолжают отклонять.

    Без этой проверки предыдущая ничего не значила бы — она проходила бы и на инвариантах,
    выключенных целиком.
    """
    assert "ЗаяФакт" not in CAPTURE_SOURCES
    broken = [summary_row(source_code="ЗаяФакт")]
    codes = [v.code for v in check_rows(broken, "summary")]
    assert "INV-3" in codes

    off_channel = [summary_row(channel="Такого канала нет")]
    assert "INV-1" in [v.code for v in check_rows(off_channel, "summary")]

    excluded = [summary_row(use_flag=False)]
    assert "INV-4" in [v.code for v in check_rows(excluded, "summary")]


def test_empty_code_is_not_an_unresolved_code() -> None:
    """Пустой код — «группа не определена в источнике», и заводить в справочнике нечего.

    Прежняя редакция проверяла это на ПУСТОМ множестве, то есть вакуумно: пустой код в неё не попадал
    вовсе, и удаление фильтра не покраснело бы (найдено на code-review). Теперь проверяется именно
    пустая строка среди кодов.
    """
    assert unresolved_group_codes({""}, REGISTER) == {}
    assert unresolved_group_codes({"", "00002"}, REGISTER) == {}
    assert unresolved_group_codes({"", "00099"}, REGISTER) == {"00099": "missing"}, (
        "фильтр пустого кода не должен глушить настоящие незнакомые коды"
    )
    assert unresolved_group_codes(set(), REGISTER) == {}

    # А вот в СТРОКАХ захвата пустого кода быть уже не может: отсутствие группы обозначается сентинелом
    # `'00000'` в обеих колонках, и пустоту ловит INV-10 (введён 2026-08-19). Прежняя редакция теста
    # утверждала обратное и тем закрепляла поведение, отменённое решением владельца.
    rows = [summary_row(analytic_group_code="", analytic_group_name="", qty_pcs=Decimal("1.000"))]
    assert "INV-10" in [v.code for v in check_rows(rows, "summary")]
