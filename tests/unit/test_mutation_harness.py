"""Тесты САМОЙ оснастки симметричных мутаций (фича 005, FR-008/FR-015).

Оснастка, которой доверяют доказательство «гейт падает», обязана быть проверена отдельно: если
`apply_symmetric` промолчит при неприменившейся подстановке, все мутационные прогоны станут
ложно-зелёными, а выглядеть будут как успех. Ровно этот класс ошибки нашла ревизия Ш3
(`docs/analysis-mutations-symmetry-2026-08-26.md`).
"""

from __future__ import annotations

import pytest

from src.extract.sources import balances_src
from src.reconcile import balance_terms
from tests.support.mutations import (
    LOGIC_COPIES,
    MutationNotApplied,
    apply_symmetric,
    copies_of,
)


def test_registry_declares_both_copies_of_reserve_match() -> None:
    """Полнота объявления: забытая копия = симметричная мутация её не тронет (S1)."""
    assert copies_of("reserve-match") == (
        (balances_src, "_REZ"),
        (balance_terms, "_REZ"),
    ), "в реестре должны быть ОБЕ копии: продуктивный путь и независимый пересчёт"


def test_unknown_unit_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """S3: необъявленная единица падает, а не мутирует молча ничего."""
    with pytest.raises(KeyError, match="не объявлена в LOGIC_COPIES"):
        apply_symmetric(monkeypatch, "нет-такой-единицы", "a", "b")


def test_applies_to_all_copies(monkeypatch: pytest.MonkeyPatch) -> None:
    """S1: подстановка вносится во ВСЕ копии за один вызов."""
    before = {
        (m.__name__, a): getattr(m, a) for m, a in copies_of("reserve-match")
    }
    apply_symmetric(
        monkeypatch, "reserve-match", "КлючиАналитики", "КлючиАналитикиXX"
    )
    for module, attr in copies_of("reserve-match"):
        assert getattr(module, attr) != before[(module.__name__, attr)], (
            f"{module.__name__}.{attr} не изменился — мутация асимметрична, "
            "а такая по конституции 1.6.0 гейтом не является"
        )


def test_raises_when_substring_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    """S2: подстановка, которой нет в тексте, — ошибка оснастки, а не «нечего менять»."""
    with pytest.raises(MutationNotApplied, match="НЕ применилась"):
        apply_symmetric(
            monkeypatch, "reserve-match", "ЗАВЕДОМО-ОТСУТСТВУЮЩАЯ-ПОДСТРОКА", "X"
        )


def test_raises_when_applied_to_only_one_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """S2, главный случай: подстановка подходит одной копии и не подходит второй.

    Это и есть скрытая асимметрия — самая опасная форма, потому что «частично применилось»
    выглядит как применилось.
    """
    monkeypatch.setattr(balances_src, "_REZ", balances_src._REZ + "\n-- уникальный маркер\n")
    with pytest.raises(MutationNotApplied) as exc:
        apply_symmetric(monkeypatch, "reserve-match", "-- уникальный маркер", "-- другое")
    assert "balance_terms" in str(exc.value), "в сообщении должна быть названа НЕзатронутая копия"
    assert "1 из 2" in str(exc.value), "сообщение обязано показать неполноту охвата"


def test_identity_mutation_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Тождественная подстановка ничего не проверяет — отвергается явно."""
    with pytest.raises(MutationNotApplied, match="тождественна"):
        apply_symmetric(monkeypatch, "reserve-match", "GROUP BY", "GROUP BY")


def test_registry_has_no_b6_specific_assumptions() -> None:
    """SC-008: механизм переиспользуем — реестр это данные, а не зашитая в код специфика B6."""
    assert isinstance(LOGIC_COPIES, dict)
    assert all(
        isinstance(copies, tuple) and len(copies) >= 1 for copies in LOGIC_COPIES.values()
    ), "каждая единица — кортеж копий; подключение B9a/B3 сводится к добавлению записи"


# --- Перекрёстная сверка двух реестров (найдено на повторном гейте verifier) ------------------------
#
# Контракт обещает, что механизм мутаций и структурный гейт читают «тот же реестр». Фактически
# реестра два: `granularity_gate.sql_of_copies()` знает, какие ТЕКСТЫ проверять, а `LOGIC_COPIES`
# знает, какие АТРИБУТЫ мутировать. Они не пересекаются в коде, и копия, добавленная в один и
# забытая в другом, оставила бы симметричную мутацию частичной — тот самый класс «неполное
# объявление», от которого контракт предостерегает.

def test_registry_covers_every_module_the_gate_reads() -> None:
    """Каждый модуль, чей SQL читает гейт, обязан быть представлен в реестре копий."""
    from src.reconcile.granularity_gate import sql_of_copies

    gate_modules = set()
    for name in sql_of_copies():
        # Имя копии начинается с модуля: «balances_src (…)» или «balance_terms._REZ_SUM (…)».
        gate_modules.add(name.split()[0].split(".")[0])

    registry_modules = {
        module.__name__.rsplit(".", 1)[-1]
        for copies in LOGIC_COPIES.values()
        for module, _ in copies
    }
    missing = gate_modules - registry_modules
    assert not missing, (
        f"гейт читает SQL модулей {sorted(missing)}, но в LOGIC_COPIES их нет — симметричная "
        "мутация не затронет эти копии и останется частичной, а `apply_symmetric` этого не заметит "
        "(он падает только на объявленных, но не изменившихся копиях)"
    )


def test_every_declared_term_has_a_matching_logic_unit() -> None:
    """Имя объявленного члена гейта совпадает с именем единицы в реестре копий.

    Контракт называет это одним реестром; раз в коде их два, связь обязана проверяться.
    """
    from src.reconcile.granularity_gate import DECLARED_TERMS

    for term in DECLARED_TERMS:
        assert term.unit in LOGIC_COPIES, (
            f"член {term.unit!r} объявлен в гейте, но единицы с таким именем нет в LOGIC_COPIES — "
            "симметрично сломать его нечем, значит требование FR-006 для него не доказуемо"
        )


# --- Копия — не обязательно текст (найдено на гейте /speckit-verify) --------------------------------
#
# `apply_symmetric` умел только `str` и падал `TypeError` на `bytes`. Это не косметика: значение,
# связываемое с `СерияНоменклатуры = ?`, — такая же копия логики, живёт в двух модулях и меняет
# публикуемые числа. Пока оснастка его не поддерживала, симметричную подмену параметра было НЕЧЕМ
# выразить — то есть дыру в гейте нечем было покрыть тестом (FR-015).

def test_applies_to_non_text_copies(monkeypatch: pytest.MonkeyPatch) -> None:
    """S1 для значения: подстановка вносится в обе `bytes`-копии за один вызов."""
    before = {(m.__name__, a): getattr(m, a) for m, a in copies_of("reserve-series-param")}
    apply_symmetric(
        monkeypatch, "reserve-series-param", b"\x00" * 16, b"\x01" + b"\x00" * 15
    )
    for module, attr in copies_of("reserve-series-param"):
        value = getattr(module, attr)
        assert value != before[(module.__name__, attr)], (
            f"{module.__name__}.{attr} не изменился — мутация асимметрична"
        )
        assert isinstance(value, bytes), "тип копии обязан сохраниться"


def test_type_mismatch_is_named_not_a_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Текстовая подстановка к `bytes`-копии — дефект объявления, и он обязан быть НАЗВАН.

    Прежняя редакция роняла `TypeError` из середины оснастки: такое читается как поломка теста, а
    не как «мутация задана неверно», и настоящую причину пришлось бы искать в трассировке.
    """
    with pytest.raises(MutationNotApplied, match="типы обязаны совпасть"):
        apply_symmetric(monkeypatch, "reserve-series-param", "пустая серия", "другая серия")


def test_every_declared_bound_parameter_is_mutable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Каждое объявленное гейтом значение параметра обязано быть представлено в реестре копий.

    Тот же класс, что и перекрёстная сверка выше: гейт объявляет, ЧТО проверять, реестр — ЧТО можно
    сломать. Объявление, которое нечем сломать симметрично, требование FR-006 не доказывает.
    """
    from src.reconcile.granularity_gate import DECLARED_TERMS

    registry = {
        (module.__name__, attr)
        for copies in LOGIC_COPIES.values()
        for module, attr in copies
    }
    for term in DECLARED_TERMS:
        for param in term.bound_params:
            for module_path, attr in param.constants:
                assert (module_path, attr) in registry, (
                    f"{term.unit}: значение {module_path}.{attr} для {param.predicate!r} гейт "
                    "проверяет, но в LOGIC_COPIES его нет — симметрично подменить нечем"
                )


# --- Задача П1: копия-ЗНАЧЕНИЕ произвольного типа ---------------------------------------------------
#
# Прежняя редакция поддерживала `str` и `bytes`. Копией логики бывает и значение другого типа:
# граница «нулевой даты» 1С (`onec_conventions.MIN_REAL_YEAR`) — `int`, и она ЕДИНСТВЕННАЯ копия
# правила, общая Python-правилу `period` и тексту SQL. Пока такой род копии был невыразим,
# симметричной мутации границы не существовало — а «покрытие» правила держалось на тесте
# Python-пути, который для `ФактПлан` / `ОстатокПланов` в проде почти не исполняется (T095 #1).

def test_a_whole_value_copy_is_replaced_not_substituted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Копия-значение заменяется ЦЕЛИКОМ: подстановки подстрокой у `int` нет."""
    from src.config import onec_conventions

    apply_symmetric(monkeypatch, "zero-date-boundary", 1900, 1800)
    assert onec_conventions.MIN_REAL_YEAR == 1800


def test_a_value_copy_is_not_mistaken_for_a_per_copy_tuple(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Одна подстановка не-текстового типа раздаётся на все копии, а не читается как кортеж.

    Прежняя редакция опознавала «одну подстановку на все копии» по `isinstance(old, str | bytes)`,
    поэтому `int` уезжал в ветку ПОКОПИЙНОЙ подстановки и падал на `len(int)`. То есть род копии,
    ради которого механизм расширяли, оставался невыразимым и после расширения `_substitute`.
    Признак покопийной подстановки теперь один и явный — `tuple`.
    """
    from src.config import onec_conventions

    # Одна копия, одна подстановка: раздача обязана сработать без кортежа.
    apply_symmetric(monkeypatch, "zero-date-boundary", 1900, 1801)
    assert onec_conventions.MIN_REAL_YEAR == 1801


def test_a_value_copy_of_the_wrong_type_is_a_declaration_defect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Подмена `int` на `str` — дефект объявления мутации, а не «подстановка не подошла».

    Молчаливый `TypeError` из середины оснастки читается как поломка теста; частичное применение —
    как успех. Оба исхода дают ложно-зелёный гейт, поэтому различие названо явно.
    """
    with pytest.raises(MutationNotApplied, match="копия-значение имеет тип int"):
        apply_symmetric(monkeypatch, "zero-date-boundary", 1900, "1800")


def test_a_value_copy_that_does_not_match_old_is_reported_as_not_applied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Значение, не равное `old`, объявляется НЕ применившимся — прогон не доказывает ничего."""
    with pytest.raises(MutationNotApplied, match="мутация НЕ применилась"):
        apply_symmetric(monkeypatch, "zero-date-boundary", 1234, 1800)


# --- Задача П1: перекрёстная сверка с реестром внешних форм ----------------------------------------

def test_every_bound_parameter_of_a_declared_query_is_mutable() -> None:
    """Значения параметров ВНЕШНЕГО текста тоже обязаны быть представлены в реестре копий.

    Тот же класс, что и сверка по членам: до задачи П1 параметры внешнего текста не объявлял никто,
    и подменить их симметрично было нечем — а `tp.СвойствоОснования = ?` задаёт `period` целого
    блока и текста не меняет вовсе.
    """
    from src.reconcile.granularity_gate import _QUERY_SHAPES

    registry = {
        (module.__name__, attr)
        for copies in LOGIC_COPIES.values()
        for module, attr in copies
    }
    for name, query in _QUERY_SHAPES.items():
        for param in query.bound_params:
            for module_path, attr in param.constants:
                assert (module_path, attr) in registry, (
                    f"{name}: значение {module_path}.{attr} для {param.predicate!r} гейт "
                    "проверяет, но в LOGIC_COPIES его нет — симметрично подменить нечем"
                )


def test_units_introduced_by_p1_declare_all_their_copies() -> None:
    """Полнота объявления новых единиц — данными, а не комментарием.

    Неполное объявление — дефект того же класса, что и сам долг симметрии: мутация не тронет
    забытую копию, гейт останется зелёным, и слепое пятно вернётся на новом месте.
    """
    expected = {
        # Одна копия значения на два языка — это условие, а не наблюдение.
        "zero-date-boundary": 1,
        # Текст CTE `fdp` физически существует четырежды: два модуля плюс два собранных запроса
        # B9a (конкатенация выполняется на импорте).
        "period-plan-date-attribute": 4,
        # Две SQL-записи третьего уровня правила; третья запись — Python-код, объявленный предел.
        "period-third-level-sql": 2,
        # Результат сведения трёх копий разбора JSON к одной.
        "capture-json-body": 1,
        # Результат сведения двух копий порядка ключей к одной.
        "capture-key-order": 1,
        # Собранный запрос B9a существует в одном экземпляре на вариант источника.
        "b9a-reg-outer": 1,
        "b9a-docs-outer": 1,
        "b9a-plan-date-property-param": 1,
    }
    for unit, count in expected.items():
        assert unit in LOGIC_COPIES, f"единица {unit!r} исчезла из реестра"
        assert len(LOGIC_COPIES[unit]) == count, (
            f"{unit}: копий {len(LOGIC_COPIES[unit])}, а объявлено {count}. Либо появилась новая "
            "копия и мутация стала частичной, либо копию убрали и вердикт устарел — оба случая "
            "требуют решения, а не молчания"
        )
