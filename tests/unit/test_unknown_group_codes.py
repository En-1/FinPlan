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

from dataclasses import replace
from decimal import Decimal

import pytest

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
    assert "Коррект" not in CAPTURE_SOURCES  # ЗаяФакт включён окном 151 — посторонний теперь Коррект
    broken = [summary_row(source_code="Коррект")]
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


# --- Задача П1, долг W23: порядок ключей существует в ОДНОЙ копии -----------------------------------
#
# До П1 `dict(sorted(...))` стоял дословно дважды: в `store.meta_json` и в `publisher.meta_payload`
# (там под именем `unresolved_group_codes`). Решение «отдельный тест не нужен, порядок очевиден»
# принималось, глядя ТОЛЬКО на первую копию, — то есть было верным ровно про половину кода.
#
# Почему это не косметика. Карта уезжает в две разные стороны — в файл прогона и в сервис, — и
# сравнение «что записали» с «что отправили» возможно только при детерминированном порядке. Двум
# копиям достаточно разойтись однажды, чтобы `meta.json` и тело публикации перестали описывать одну
# версию, а отпечаток этого не поймает: он считается не по этой карте.

_SHUFFLED = {"00099": "missing", "00001": "inactive", "00050": "missing"}


def test_the_key_order_is_declared_once() -> None:
    """Копия ОДНА, и реестр фиксирует это данными."""
    from src.capture import model
    from tests.support.mutations import LOGIC_COPIES

    assert LOGIC_COPIES["capture-key-order"] == ((model, "sorted_group_codes"),)


def test_both_destinations_get_the_same_deterministic_order() -> None:
    """`meta.json` и тело публикации выдают ОДИН порядок ключей — по возрастанию кода."""
    from src.capture.publisher import meta_payload
    from src.capture.store import _meta_to_json
    from tests.contract.test_publish_payload import meta_for

    meta = replace(meta_for("detail"), unknown_group_codes=_SHUFFLED)
    expected = ["00001", "00050", "00099"]

    local = _meta_to_json(meta)
    assert list(local["unknown_group_codes"]) == expected
    payload = meta_payload(meta)
    assert list(payload["source_diagnostics"]["unresolved_group_codes"]) == expected


def test_mutating_the_single_copy_changes_both_destinations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-П1-11: одна подмена меняет ОБА направления сразу.

    Это и есть доказательство, что копия одна. До сведения такая мутация была невыразима: пришлось
    бы править два места, и «красный» доказывал бы расхождение копий, а не работу проверки
    (конституция 1.6.0, принцип X).
    """
    from src.capture import model
    from src.capture.publisher import meta_payload
    from src.capture.store import _meta_to_json
    from tests.contract.test_publish_payload import meta_for
    from tests.support.mutations import apply_symmetric

    def reversed_order(codes: dict[str, str]) -> dict[str, str]:
        return dict(sorted(codes.items(), reverse=True))

    apply_symmetric(
        monkeypatch, "capture-key-order", model.sorted_group_codes, reversed_order
    )

    meta = replace(meta_for("detail"), unknown_group_codes=_SHUFFLED)
    mutated = ["00099", "00050", "00001"]
    assert list(_meta_to_json(meta)["unknown_group_codes"]) == mutated, (
        "`meta.json` не прошёл через общую копию — она не общая"
    )
    assert list(
        meta_payload(meta)["source_diagnostics"]["unresolved_group_codes"]
    ) == mutated, "тело публикации не прошло через общую копию — она не общая"


def test_the_two_destinations_still_use_their_own_field_names() -> None:
    """Сведение логики не свело НАЗВАНИЯ полей: `unknown_group_codes` против `unresolved_…`.

    Имена задают два разных контракта — локального файла и сервиса, — и совпадать не обязаны.
    Утверждение записано затем, чтобы «привести к одному» не выглядело безобидным упрощением.
    """
    from src.capture.publisher import meta_payload
    from src.capture.store import _meta_to_json
    from tests.contract.test_publish_payload import meta_for

    meta = replace(meta_for("detail"), unknown_group_codes=_SHUFFLED)
    local = _meta_to_json(meta)
    service = meta_payload(meta)["source_diagnostics"]
    assert "unknown_group_codes" in local
    assert "unresolved_group_codes" in service
    # Строго в ОБЕ стороны: утверждение о присутствии не покраснело бы, начни мы слать оба имени
    # сразу — а это уже третий контракт, о котором никто не договаривался (найдено гейтом `review`).
    assert "unresolved_group_codes" not in local
    assert "unknown_group_codes" not in service
