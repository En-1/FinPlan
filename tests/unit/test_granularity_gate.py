"""Мутации САМОГО структурного гейта гранулярности (фича 005, принцип X применим к гейту).

Гейт заявлен как гейт корректности расчёта, значит обязан доказать, что **падает**. Гейт без
собственных мутаций — та же декорация, что «57 мутаций, 56 красных» этапа 2.5, где все 56 оказались
асимметричными (`docs/analysis-mutations-symmetry-2026-08-26.md`).

Классы мутаций (полный перечень — сами тесты ниже, конкретное число здесь не приводится, чтобы не
устаревало молча):

* `M-G0` — baseline без мутаций, обязан быть ЗЕЛЁНЫМ;
* `M-G1…` — ключ свёртки и обе стороны условия соединения;
* `M-G2…` — отсечка по знаку: снята, порог, оператор, функция, не на ключе свёртки;
* `M-G3…` — возврат произвольного представителя, в том числе через CTE-посредника;
* `M-G4…` — нераспознанная форма (fail-closed), включая декой-CTE в комментарии;
* `M-G5…` — allow-list: добавленный предикат, подменённое выражение ресурса, подделка отсечки,
  удаление отсечки.

Отдельный класс — проверки ОТСУТСТВИЯ ложных красных: гейт обязан молчать на всех конфигурациях
источников, на обратном порядке равенства и на комментарии, ничего не меняющем.

Тесты работают на ТЕКСТЕ SQL и не требуют БД — гейт по построению не обращается к данным.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from src.extract.sources import balances_src
from src.reconcile import balance_terms
from src.reconcile.granularity_gate import (
    DECLARED_TERMS_B6,
    DeclaredTerm,
    GranularityViolation,
    assert_granularity,
    assert_granularity_all_copies,
    sql_of_copies,
)
from tests.support.mutations import apply_symmetric

from tests.unit.test_cutoff_gate import (  # переиспользуем разбор AST, а не копируем его
    _command_body,
    _direct_call_lines,
    _mentions_name,
)

#: Корень репозитория: путь от `cwd` сделал бы загрузку зонда зависимой от каталога запуска.
_REPO = pathlib.Path(__file__).resolve().parents[2]


def _productive_sql() -> str:
    return balances_src.build_balances_sql(
        None, placement_from_docs=False, request_source="itogi"
    )


# --- M-G0: baseline ---------------------------------------------------------------------------------

def test_mg0_baseline_gate_is_green() -> None:
    """Без мутаций гейт проходит — иначе «падает всегда» выглядело бы как успех."""
    assert_granularity_all_copies()


def test_gate_reads_every_copy_of_the_logic() -> None:
    """Гейт обязан читать ВСЕ копии: иначе симметричная мутация уронила бы только часть проверок.

    Копий четыре: продуктивный путь и три запроса независимого пересчёта. Три последних сегодня
    делят константы `_REZ`/`_REZ_JOIN`, но проверять их по отдельности нужно всё равно — общие
    константы это свойство сегодняшнего кода, а не гарантия на завтра (найдено на гейте verifier).
    """
    copies = sql_of_copies()
    assert set(copies) == {
        "balances_src (продуктивный путь)",
        "balance_terms._REZ_SUM (член резерва)",
        "balance_terms._PUBLISHED_SUM (публикуемое население)",
        "balance_terms._ROW_TERMS (построчная диагностика)",
        # Задача Ш10: блок B3 `ЗаяУтв` — своя логика сопоставления, своя единственная копия.
        "requests_src (B3 ЗаяУтв)",
        # Задача Ш9: блок B9a `ОстатокПланов`. Копия одна, но её ТЕКСТ зависит от ключа
        # `--placement-source`, и члены выбираются по варианту — см. `copies_with_terms`.
        "plan_balances_src (B9a ОстатокПланов)",
        # Окно 102: блок B9b `ОстатокПланов` — снимок `ОстаткиПланов.Итоги@3999`. До окна 102 копии
        # здесь не было вовсе, и fail-closed `G6` молчал не потому, что она покрыта, а потому, что
        # до неё не доходил. Текст один — ветки по `--placement-source` у блока нет.
        "plan_balances_src (B9b ОстатокПланов)",
    }, f"состав копий под гейтом изменился: {sorted(copies)}"
    assert all(sql.strip() for sql in copies.values())


# --- M-G1 / M-G1′: ключ свёртки != ключ соединения --------------------------------------------------

def test_mg1_dropped_group_by_column_reddens_gate() -> None:
    """M-G1: убрана колонка из GROUP BY — свёртка грубее соединения.

    Мутация вносится в СОБРАННЫЙ текст, а не в константу: allow-list константы
    (`_check_declared_shape`) стоит в `assert_granularity` ПЕРВЫМ, и подмена константы краснела бы
    на `G5`, оставив сверку ключа правилом `G1` недоказанной. `match=` узкий — у `G1` пять разных
    сообщений, и «красный есть» без адреса означает лишь «краснеет что-то» (окно 103, REQ-2).
    """
    mutated = _productive_sql().replace(
        "GROUP BY Заявка, Номенклатура, КлючиАналитики\n    HAVING",
        "GROUP BY Заявка, Номенклатура\n    HAVING",
    )
    assert mutated != _productive_sql(), "мутация не применилась — тест ничего не проверяет"
    with pytest.raises(GranularityViolation, match=r"^G1 \[reserve-match\]: ключ свёртки "):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_mg1_prime_extra_group_by_column_reddens_gate() -> None:
    """M-G1′: добавлена лишняя колонка — свёртка мельче соединения (fan-out на джойне).

    Узкий `match=` по тому же доводу, что и у `M-G1` выше.
    """
    mutated = _productive_sql().replace(
        "GROUP BY Заявка, Номенклатура, КлючиАналитики\n    HAVING",
        "GROUP BY Заявка, Номенклатура, КлючиАналитики, ИДХарактеристики\n    HAVING",
    )
    assert mutated != _productive_sql(), "мутация не применилась — тест ничего не проверяет"
    with pytest.raises(GranularityViolation, match=r"^G1 \[reserve-match\]: ключ свёртки "):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_mg1_join_key_change_reddens_gate() -> None:
    """M-G1: соединение переведено на другой ключ при неизменной свёртке.

    Краснеет ПАРНОСТЬ равенств, а не ключ свёртки: изменён внешний `JOIN`, а `GROUP BY` на месте.
    Узкий `match=` держит именно этот адрес — иначе красный от сверки ключа зачёлся бы за красный
    от сверки соединения, и «оба правила доказаны» стало бы неверным при одном работающем.
    """
    mutated = _productive_sql().replace(
        "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka",
        "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom",
    )
    assert mutated != _productive_sql(), "мутация не применилась — тест ничего не проверяет"
    with pytest.raises(
        GranularityViolation, match=r"^G1 \[reserve-match\]: соединение идёт парами"
    ):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


# --- M-G2: отсечка по знаку не на ключе свёртки -----------------------------------------------------

def test_mg2_having_before_group_by_reddens_gate() -> None:
    """M-G2: `HAVING` применён к более узкому ключу, чем итоговая свёртка."""
    sql = _productive_sql()
    mutated = sql.replace(
        "    GROUP BY Заявка, Номенклатура, КлючиАналитики\n"
        "    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0",
        "    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0\n"
        "    GROUP BY Заявка, Номенклатура, КлючиАналитики",
    )
    assert mutated != sql, "мутация не применилась — тест ничего не проверяет"
    with pytest.raises(GranularityViolation, match="G2"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


# --- M-G3: возврат произвольного представителя ------------------------------------------------------

def test_mg3_min_in_matching_path_reddens_gate() -> None:
    """M-G3: `MIN(` вернулся в путь сопоставления — форма (а) нарушения гранулярности."""
    sql = _productive_sql()
    mutated = sql.replace(
        "SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,",
        "SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka, MIN(ИДХарактеристики) AS idh,",
    )
    assert mutated != sql, "мутация не применилась — тест ничего не проверяет"
    with pytest.raises(GranularityViolation, match="G3"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_mg3_bridge_mode_is_red_for_the_gate() -> None:
    """Диагностический режим воспроизводит дефект — гейт обязан его отвергать.

    Это одновременно проверка ограждения FR-013: если бы `bridge` проходил гейт, режим стал бы
    неотличим от штатного пути.
    """
    bridge = balances_src.build_balances_sql(
        None, placement_from_docs=False, request_source="itogi", reserve_match="bridge"
    )
    with pytest.raises(GranularityViolation):
        assert_granularity(bridge, terms=DECLARED_TERMS_B6)


# --- M-G4: нераспознанная форма = КРАСНЫЙ (fail-closed) ---------------------------------------------

def test_mg4_renamed_cte_reddens_gate() -> None:
    """M-G4: CTE переименован — покрытие исчезло бы молча, поэтому гейт падает."""
    mutated = _productive_sql().replace("rez AS (", "reserve_cte AS (")
    assert mutated != _productive_sql(), "мутация не применилась — тест ничего не проверяет"
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_mg4_unparsable_group_by_reddens_gate() -> None:
    """M-G4: выражение вместо простой колонки в ключе свёртки — грамматикой не покрыто."""
    mutated = _productive_sql().replace(
        "GROUP BY Заявка, Номенклатура, КлючиАналитики\n    HAVING",
        "GROUP BY Заявка, Номенклатура, COALESCE(КлючиАналитики, 0x00)\n    HAVING",
    )
    assert mutated != _productive_sql(), "мутация не применилась — тест ничего не проверяет"
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_mg4_unparsable_join_condition_reddens_gate() -> None:
    """M-G4: условие соединения вне объявленной грамматики — отказ, не пропуск."""
    mutated = _productive_sql().replace(
        "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka",
        "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom AND rez.ka > o.ka",
    )
    assert mutated != _productive_sql(), "мутация не применилась — тест ничего не проверяет"
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_mg4_missing_join_reddens_gate() -> None:
    """M-G4: соединение с объявленным членом исчезло — гейт не должен молчать."""
    mutated = _productive_sql().replace(
        "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka", ""
    )
    assert mutated != _productive_sql(), "мутация не применилась — тест ничего не проверяет"
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


# --- Симметричная мутация: главный класс (а) --------------------------------------------------------

def test_symmetric_min_in_both_copies_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Класс (а): мост возвращён ОДНОВРЕМЕННО в обе копии.

    В тождестве сумм такая ошибка сократилась бы (обе стороны ошибаются одинаково) — именно поэтому
    инвариант её не ловил четыре раза подряд. Структурный гейт сумм не считает, поэтому обязан упасть.
    """
    before = (balances_src._REZ, balance_terms._REZ)
    apply_symmetric(
        monkeypatch,
        "reserve-match",
        "GROUP BY Заявка, Номенклатура, КлючиАналитики",
        "GROUP BY Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер",
    )
    assert (balances_src._REZ, balance_terms._REZ) != before, "мутация не применилась"
    assert balances_src._REZ != before[0] and balance_terms._REZ != before[1], (
        "мутация обязана быть симметричной — изменены ОБЕ копии"
    )
    with pytest.raises(GranularityViolation):
        assert_granularity_all_copies()


# --- Гейт обязан СТОЯТЬ на пути данных, а не только в тестах ----------------------------------------
#
# Мутации выше доказывают, что гейт УМЕЕТ падать. Этого мало: гейт, который никто не вызывает,
# не падает никогда. Проверка по исходнику — потому что «забыли подключить на новом пути данных»
# уже случалось в проекте (первый заход этапа 2.5, `_GATED_COMMANDS` в test_cutoff_gate.py).

#: Команды, строящие числа B6. Совпадает с `_GATED_COMMANDS` гейта отсечки не случайно: это один и
#: тот же путь данных — отчёт и захват.
_GRANULARITY_GATED = ("build_report_cmd", "capture_cmd")

_GATE_CALL = "assert_granularity_all_copies"


@pytest.mark.parametrize("command", _GRANULARITY_GATED)
def test_gate_is_wired_into_every_command_that_builds_b6(command: str) -> None:
    """Вызов гейта присутствует в теле команды БЕЗУСЛОВНО (не под `if`, не в `try`)."""
    func = _command_body(command)
    lines = _direct_call_lines(func, _GATE_CALL)
    assert lines, (
        f"{command}: нет безусловного вызова {_GATE_CALL}. Гейт, который никто не вызывает, "
        "не падает никогда — мутационное покрытие такого гейта ничего не значит"
    )


@pytest.mark.parametrize("command", _GRANULARITY_GATED)
def test_gate_stands_before_the_heavy_read(command: str) -> None:
    """Гейт обязан стоять ДО `build_tab`: он текстовый и обязан ловить дефект до чтения BI."""
    func = _command_body(command)
    gate_line = min(_direct_call_lines(func, _GATE_CALL))
    heavy_line = min(_direct_call_lines(func, "build_tab"))
    assert gate_line < heavy_line, (
        f"{command}: гейт на строке {gate_line} стоит ПОСЛЕ build_tab на {heavy_line} — "
        "проверка текста запроса не требует БД и обязана предшествовать чтению источников"
    )


def test_every_b6_data_path_decided_about_the_gate() -> None:
    """Список путей данных закрыт СО СТОРОНЫ КОДА: новая команда с `build_tab` не пройдёт молча.

    Без этой проверки `_GRANULARITY_GATED` — просто перечень уже подключённых мест, и он ничего не
    говорит о команде, добавленной завтра.
    """
    cli = _REPO / "src" / "cli.py"
    tree = ast.parse(cli.read_text(encoding="utf-8"))
    # Ищем ОБА признака пути данных B6: сборку `#таб` целиком и прямое чтение блока. Только
    # `build_tab` было мало: `reserve_match_ab_cmd` читает B6 напрямую через `fetch_balances` и в
    # замыкание не попадала — следующая такая команда прошла бы молча (найдено на `/speckit-review`).
    # Только функции ВЕРХНЕГО уровня: команды CLI. `ast.walk` затягивал бы и вложенные замыкания
    # (например `_totals` внутри `reserve_match_ab_cmd`), что превратило бы замок в шум.
    commands = {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and (_mentions_name(node, "build_tab") or _mentions_name(node, "fetch_balances"))
    }
    # `capture_verify_cmd` сверяет захват с живой BI на as_of УЖЕ принятой версии; та версия гейт
    # прошла, а текст запросов между прогонами не меняется — проверять его повторно нечего.
    # `reserve_match_ab_cmd` — диагностический замер: он НАМЕРЕННО считает ветку `bridge`, которую
    # гейт обязан отвергать, поэтому гейт к нему неприменим. Ничего не публикует (только JSON в stdout).
    exempt = {"capture_verify_cmd", "reserve_match_ab_cmd"}
    undecided = commands - set(_GRANULARITY_GATED) - exempt
    assert not undecided, (
        f"команды строят #таб, но про структурный гейт решения нет: {sorted(undecided)}. "
        "Добавьте их в _GRANULARITY_GATED либо в exempt с письменным обоснованием"
    )


# --- Ложные срабатывания: гейт обязан молчать там, где нарушения нет --------------------------------
#
# Ложный красный вреден так же, как пропуск: он приучает обходить гейт. Найдено при реализации —
# первая редакция G3 искала `MIN(`/`MAX(` по ВСЕМУ тексту запроса и падала на источнике остатков
# `itogi_plus_delta`, где есть законный `MAX(AdmInserted)`, к сопоставлению резерва отношения
# не имеющий.

@pytest.mark.parametrize("request_source", ["itogi", "moves", "itogi_plus_delta"])
@pytest.mark.parametrize("placement_from_docs", [False, True])
@pytest.mark.parametrize("with_as_of", [False, True])
def test_no_false_positive_on_any_source_configuration(
    request_source: str, placement_from_docs: bool, with_as_of: bool
) -> None:
    """Гейт зелёный на ВСЕХ конфигурациях источников — и без `as_of`, и с реальным.

    Параметр `with_as_of` добавлен по замечанию финального `formula-verifier`: прежде набор
    проверял только `as_of=None`, а обязательность отсечки (`cutoff_table`) работает именно при
    реальном моменте — то есть самая новая проверка гейта не была защищена от ложного красного.
    """
    from datetime import datetime

    as_of = datetime(2026, 8, 31, 9, 0, 0) if with_as_of else None
    sql = balances_src.build_balances_sql(
        as_of, placement_from_docs=placement_from_docs, request_source=request_source
    )
    assert_granularity(sql, as_of=as_of, terms=DECLARED_TERMS_B6)


def test_legitimate_max_outside_matching_path_is_ignored() -> None:
    """`MAX(AdmInserted)` в источнике остатков — не выбор представителя в пути сопоставления."""
    sql = balances_src.build_balances_sql(
        None, placement_from_docs=False, request_source="itogi_plus_delta"
    )
    assert "MAX(AdmInserted)" in sql, "проверяем именно тот запрос, где такой MAX есть"
    assert_granularity(sql, terms=DECLARED_TERMS_B6)


def test_g3_sees_min_in_an_intermediary_cte_reached_through_the_join() -> None:
    """Посредник в пути сопоставления НЕ прячет `MIN` от гейта.

    Именно так жил исходный дефект: `MIN` стоял не в CTE резерва, а в отдельном CTE `kamap`, к
    которому резерв присоединялся через алиас. Сузив область G3 до одного лишь CTE резерва, гейт
    промахнулся бы мимо самого дефекта, ради которого написан.
    """
    synthetic = """
WITH rez AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka, SUM(x) AS kolost
    FROM t
    GROUP BY Заявка, Номенклатура, КлючиАналитики
),
kamap AS (
    SELECT КлючиАналитики AS ka, MIN(ИДХарактеристики) AS idh
    FROM d
    GROUP BY КлючиАналитики
)
SELECT *
FROM ost o
    LEFT JOIN kamap km ON km.ka = o.ka
    LEFT JOIN rez ON rez.req = km.req AND rez.nom = km.nom AND rez.ka = km.ka
"""
    # Синтетический член без объявленных предикатов и отсечки: проверяем ИМЕННО область поиска G3.
    # Иначе тест покраснел бы на G1/G2/G5 и ничего не сказал бы про посредника. Населением здесь
    # объявлен сам посредник `kamap` — в этом синтетическом запросе член присоединён к нему, и
    # умолчать об этом нельзя: G1 обязан краснеть на чужом источнике (см.
    # `test_g1_rejects_join_against_the_wrong_source`), поэтому «просто не заметить» не получится.
    term = DeclaredTerm(
        unit="synthetic",
        cte_alias="rez",
        join_pairs=(("req", "req"), ("nom", "nom"), ("ka", "ka")),
        population_sources=("kamap",),
        group_key=("Заявка", "Номенклатура", "КлючиАналитики"),
        rationale="синтетический член для проверки области поиска G3",
    )
    with pytest.raises(GranularityViolation, match="G3"):
        assert_granularity(synthetic, terms=(term,))


# ====================================================================================================
# Симметричные мутации расчёта, которые ловит ТОЛЬКО структурный гейт
# ====================================================================================================
#
# Перенесены из `tests/integration/test_invariant_mutations.py` (найдено на гейте verifier): БД им не
# нужна — они бьют по ТЕКСТУ запроса, — а лежа в `tests/integration/` они скипались без `MSSQL_HOST`,
# то есть на форке без секретов свойство G5 оставалось недоказанным. Гейт, чьё доказательство
# доступно не везде, — наполовину декорация.
#
# Ожидание по инварианту у этих классов — ЗЕЛЁНЫЙ, и это не упущение: `netto` и `reserve` читают один
# и тот же текст CTE, поэтому симметричная правка сокращается. Соответствующие «инвариант зелёный»
# тесты остались в integration — им живая БД действительно нужна.

def test_symmetric_bridge_breaks_the_structural_gate(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Класс (а), главный: ту же симметричную ошибку обязан поймать структурный гейт.

    Гейт не считает сумм, поэтому сократиться с арифметической ошибкой не может — в этом и состоит
    его независимость (FR-006). БД не нужна: проверка идёт по тексту запроса.
    """
    apply_symmetric(
        monkeypatch, "reserve-match",
        "GROUP BY Заявка, Номенклатура, КлючиАналитики",
        "GROUP BY Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер",
    )
    with pytest.raises(GranularityViolation):
        assert_granularity_all_copies()


def test_symmetric_having_moved_off_the_fold_key_breaks_the_structural_gate(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Класс (в): `HAVING` перенесён с ключа свёртки на узкий — симметрично в обеих копиях.

    Имя уточнено после `/speckit-review`: прежнее («снятое HAVING») не соответствовало телу —
    мутация меняет ПОРЯДОК `GROUP BY`/`HAVING`, а не снимает отсечку. Именно этот мислейбл
    маскировал дыру: снятого `HAVING` не проверял никто. Снятие покрыто `M-G2′` ниже.
    """
    apply_symmetric(
        monkeypatch, "reserve-match",
        "    GROUP BY Заявка, Номенклатура, КлючиАналитики\n"
        "    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0",
        "    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0\n"
        "    GROUP BY Заявка, Номенклатура, КлючиАналитики",
    )
    with pytest.raises(GranularityViolation, match="G[25]"):
        assert_granularity_all_copies()


def test_symmetric_series_condition_breaks_the_structural_gate(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Класс (г), главный: ту же симметричную правку фильтра обязан поймать структурный гейт (G5)."""
    apply_symmetric(
        monkeypatch, "reserve-match",
        "СерияНоменклатуры = ?",
        "СерияНоменклатуры <> ?",
    )
    with pytest.raises(GranularityViolation, match="G5"):
        assert_granularity_all_copies()


def test_symmetric_activity_filter_breaks_the_structural_gate(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Класс (г), второй предикат: снятая `Активность = 0x01` — тоже только через гейт."""
    apply_symmetric(
        monkeypatch, "reserve-match",
        "Активность = 0x01 AND ", "",
    )
    with pytest.raises(GranularityViolation, match="G5"):
        assert_granularity_all_copies()


def test_symmetric_movement_sign_breaks_the_structural_gate(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Перевёрнутый знак `ВидДвижения` СИММЕТРИЧНО — классика, которая тоже сокращается в суммах.

    Асимметричный вариант этой мутации живёт в `tests/integration/test_invariant_mutations.py` и
    краснеет на инварианте. Симметричный — там не краснеет по построению, поэтому закреплён за
    структурным гейтом. Ловится на G2: выражение знака входит в объявленную отсечку `required_having`,
    и подмена делает её несовпадающей. (До правки по итогам `/speckit-review` эту мутацию ловил только
    G5 через `required_predicates`; теперь срабатывает более точная проверка.)
    """
    apply_symmetric(
        monkeypatch, "reserve-match",
        "CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END",
        "CASE WHEN ВидДвижения = 0 THEN -КоличествоШт ELSE КоличествоШт END",
    )
    with pytest.raises(GranularityViolation, match="G[25]"):
        assert_granularity_all_copies()


# --- M-G2′…M-G2⁗: отсечка по знаку снята или подменена (найдено на /speckit-review) -----------------
#
# Прежняя редакция G2 проверяла только ВЗАИМНОЕ РАСПОЛОЖЕНИЕ `HAVING` и `GROUP BY`, но не факт
# наличия и не порог. Все четыре мутации ниже проходили зелёными, меняя при этом публикуемые числа,
# и все четыре симметричны — то есть инвариант их тоже не видит. Их не ловило ничто.

_HAVING_CLAUSE = (
    "HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0"
)


@pytest.mark.parametrize(
    ("label", "replacement"),
    [
        ("M-G2′ отсечка снята целиком", None),
        ("M-G2″ порог ослаблен", _HAVING_CLAUSE.replace("> 0", "> -999999")),
        ("M-G2‴ оператор перевёрнут", _HAVING_CLAUSE.replace("> 0", "< 0")),
        ("M-G2⁗ SUM подменён на COUNT", "HAVING COUNT(*) > 0"),
    ],
)
def test_mg2_prime_having_tampering_reddens_gate(label: str, replacement: str | None) -> None:
    """Снятая или изменённая отсечка по знаку обязана ронять гейт (класс (в) FR-007)."""
    sql = _productive_sql()
    mutated = (
        sql.replace("\n    " + _HAVING_CLAUSE, "")
        if replacement is None
        else sql.replace(_HAVING_CLAUSE, replacement)
    )
    assert mutated != sql, f"{label}: мутация не применилась — тест ничего не проверяет"
    with pytest.raises(GranularityViolation, match="G2"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


# --- G1: правая часть равенства (найдено на /speckit-review) ----------------------------------------

def test_g1_checks_the_population_side_of_the_join() -> None:
    """`rez.ka = o.nom` — соединение по ключу, не являющемуся ключом единственности.

    Проверять только свою сторону равенства недостаточно: колонки CTE совпадают с объявленными,
    а сопоставление при этом перекрёстное.
    """
    mutated = _productive_sql().replace("rez.ka = o.ka", "rez.ka = o.nom")
    assert mutated != _productive_sql(), "мутация не применилась"
    with pytest.raises(GranularityViolation, match="G1"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_g1_rejects_join_against_another_cte() -> None:
    """Соединение члена не с населением, а с другим CTE — готовый fan-out."""
    mutated = _productive_sql().replace("AND rez.ka = o.ka", "AND rez.ka = rzm.ka")
    assert mutated != _productive_sql(), "мутация не применилась"
    with pytest.raises(GranularityViolation, match="G1"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_g1_rejects_join_against_the_wrong_source() -> None:
    """ВСЕ равенства переведены на другой CTE — источник по-прежнему один, и он не население.

    Промотировано из deferred в must-fix гейтом `/speckit-verify`: прежняя проверка спрашивала
    только «сколько источников справа», а не «какой». Ответ «один» её удовлетворял, поэтому
    `rez.* = rzm.*` — готовый fan-out — проходил зелёным, хотя комментарий в этом же месте объявлял
    класс закрытым. Проверять надо СТОРОНУ ссылки: алиас разрешается в имя источника, и оно обязано
    быть в объявленном `population_sources`.
    """
    mutated = _productive_sql().replace(
        "rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka",
        "rez.req = rzm.req AND rez.nom = rzm.nom AND rez.ka = rzm.ka",
    )
    assert mutated != _productive_sql(), "мутация не применилась"
    with pytest.raises(GranularityViolation, match="G1"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_g1_rejects_population_alias_pointing_at_another_source() -> None:
    """Алиас населения сохранён, а источник под ним подменён (`FROM rzm o`).

    Контроль того, что проверяется именно ИСТОЧНИК, а не имя алиаса: список допустимых алиасов
    закрыл бы предыдущий тест и остался бы слеп к этому. Класс тот же — «сравнивается тень предмета,
    а не предмет».
    """
    mutated = _productive_sql().replace("FROM ost o", "FROM rzm o")
    assert mutated != _productive_sql(), "мутация не применилась"
    with pytest.raises(GranularityViolation, match="G1"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_symmetric_join_against_another_source_reddens_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Тот же перевод на чужой источник, внесённый СИММЕТРИЧНО в обе копии.

    Асимметричная версия выше доказывает лишь, что разборщик видит подмену в тексте. Гейтом
    проверка становится здесь: обе копии соединяются с `rzm` одинаково, инвариант сокращается —
    краснеть обязан именно структурный гейт.

    В продуктивном пути это G1 (`rzm` — реальный CTE, но не население); в независимом пересчёте
    члена резерва `rzm` вообще нет, и алиас не разрешается ни в один источник — это G4. Оба ответа
    блокирующие, и оба обязаны быть ответом, а не молчанием.
    """
    apply_symmetric(
        monkeypatch,
        "reserve-join",
        (
            "rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka",
            "rez.req = pop.req AND rez.nom = pop.nom AND rez.ka = pop.ka",
        ),
        (
            "rez.req = rzm.req AND rez.nom = rzm.nom AND rez.ka = rzm.ka",
            "rez.req = rzm.req AND rez.nom = rzm.nom AND rez.ka = rzm.ka",
        ),
    )
    with pytest.raises(GranularityViolation, match="G1"):
        assert_granularity(_productive_sql(), terms=DECLARED_TERMS_B6)
    with pytest.raises(GranularityViolation, match="G[14]"):
        assert_granularity_all_copies()


def test_symmetric_swapped_join_pairing_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-G1⁵: ПАРНОСТЬ равенств перепутана симметрично в обеих копиях.

    Колонки с обеих сторон те же самые — меняется только то, что с чем соединяется. Прежняя
    редакция сравнивала множества имён и потому не видела разницы: мутация проходила зелёной И у
    гейта, И у инварианта (симметрична — сокращается), сдвигая публикуемое на +1 825 шт /
    +1 528 строк (замер `formula-verifier` на живом BI, 2026-09-01).
    """
    apply_symmetric(
        monkeypatch,
        "reserve-join",
        (
            "rez.nom = o.nom AND rez.ka = o.ka",
            "rez.nom = pop.nom AND rez.ka = pop.ka",
        ),
        (
            "rez.nom = o.ka AND rez.ka = o.nom",
            "rez.nom = pop.ka AND rez.ka = pop.nom",
        ),
    )
    with pytest.raises(GranularityViolation, match="G1"):
        assert_granularity_all_copies()


def test_symmetric_duplicated_join_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-G1⁸: условие соединения `JOIN rez ... ON` продублировано СИММЕТРИЧНО в обеих копиях.

    `_join_equalities` брала ПЕРВОЕ вхождение `JOIN {alias} ... ON` и не отказывала при
    неоднозначности — тот же класс, что и декой-CTE у `_extract_cte` (там неоднозначность уже
    отказывает), но для условия соединения приём применён не был. Замер `formula-verifier`
    (2026-09-01): при двух вхождениях G1 и оба инварианта проходят зелёными, публикуемое
    +1 895 шт / +1 593 строки, резерв обнулён.
    """
    apply_symmetric(
        monkeypatch,
        "reserve-join",
        (
            "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka",
            "rez.req = pop.req AND rez.nom = pop.nom AND rez.ka = pop.ka",
        ),
        (
            "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka"
            "\n    LEFT JOIN rez ON rez.nom = o.nom AND rez.ka = o.ka AND rez.req = o.req",
            "rez.req = pop.req AND rez.nom = pop.nom AND rez.ka = pop.ka"
            "\n    JOIN rez ON rez.nom = pop.nom AND rez.ka = pop.ka AND rez.req = pop.req",
        ),
    )
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity(_productive_sql(), terms=DECLARED_TERMS_B6)
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity_all_copies()


# --- M-G5⁷: значение связываемого параметра ---------------------------------------------------------
#
# Текст CTE содержит `?`. Значит allow-list, сравнивающий текст — хоть дословно, хоть с исходной
# константой, — про смысл предиката `СерияНоменклатуры = ?` не говорит НИЧЕГО. Значение живёт
# отдельно и в двух копиях, поэтому его симметричная подмена сокращается в тождестве сумм так же,
# как симметричная правка текста: до этой проверки её не видел никто, и ни один тест не утверждал
# это значение (найдено `/speckit-verify`, замер на живом BI: +1 825 шт / +1 528 строк).

def test_symmetric_series_parameter_substitution_reddens_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Значение, связываемое с `СерияНоменклатуры = ?`, подменено симметрично в обеих копиях."""
    apply_symmetric(
        monkeypatch,
        "reserve-series-param",
        b"\x00" * 16,
        b"\x01" + b"\x00" * 15,
    )
    with pytest.raises(GranularityViolation, match="G5"):
        assert_granularity_all_copies()


def test_every_placeholder_of_the_declared_shape_is_accounted_for() -> None:
    """Каждый `?` объявленной формы обязан иметь объявленное значение — правило, а не перечень.

    Класс закрывается тем, что НОВЫЙ связываемый параметр роняет объявление, а не проходит молча
    под дословно совпадающим текстом. Проверяется на реальных членах, а не на синтетике.
    """
    from src.reconcile.granularity_gate import DECLARED_TERMS

    from src.reconcile.granularity_gate import RUN_PARAM

    for term in DECLARED_TERMS:
        assert (term.required_shape or "").count("?") == len(term.bound_params), (
            f"{term.unit}: число `?` в объявленной форме разошлось с числом объявленных значений"
        )
        for param in term.bound_params:
            if param.expected is RUN_PARAM:
                # Объявленный ПРЕДЕЛ (задача Ш10): значение приходит из параметров прогона, а не из
                # константы модуля, — сверять его здесь не с чем. Молчаливым такой предел быть не
                # может: `DeclaredParam.__post_init__` требует назвать, чем значение проверяется.
                assert param.covered_by, (
                    f"{term.unit}/{param.predicate}: параметр прогона не назвал, чем он проверяется"
                )
                continue
            # Прежняя редакция требовала «не меньше двух копий». Двойка была ЧИСЛОМ КОПИЙ у
            # единственного тогда члена, то есть тенью нужного свойства. Свойство — «значение
            # объявлено для КАЖДОЙ копии текста»: у члена с одной копией двойка требовала бы
            # выдумать вторую, а у члена с тремя — пропустила бы забытую третью (задача Ш10).
            assert len(param.constants) == len(term.cte_constants), (
                f"{term.unit}/{param.predicate}: значение объявлено для {len(param.constants)} "
                f"копий, а текст CTE живёт в {len(term.cte_constants)} — симметричная подмена "
                "не затронет забытую копию, и проверка недоказуема"
            )


# --- M-G5′: СИММЕТРИЧНО ДОБАВЛЕННЫЙ предикат и подменённое выражение ресурса ------------------------
#
# Найдено гейтом `formula-verifier`. Проверки «объявленный предикат на месте» недостаточно: она
# ничего не говорит о предикатах ДОБАВЛЕННЫХ. Все четыре мутации ниже внесены СИММЕТРИЧНО в обе
# копии, меняют публикуемые числа (замер: ±4 шт / ±4 строки) и до введения allow-list оставались
# зелёными И у инварианта (сокращаются по построению), И у гейта, И у всего юнит-набора.
#
# Это и был самый опасный класс: не «сломали проверку», а «добавили условие, и никто не заметил».

@pytest.mark.parametrize(
    ("label", "old", "new"),
    [
        (
            "M-G5′ добавлен фильтр количества",
            "AdmDeleted IS NULL",
            "AdmDeleted IS NULL AND КоличествоШт > 1",
        ),
        (
            "M-G5″ добавлен фильтр вида движения",
            "Активность = 0x01",
            "Активность = 0x01 AND ВидДвижения = 0",
        ),
        (
            "M-G5‴ выражение ресурса удвоено",
            "END) AS kolost",
            "END) * 2 AS kolost",
        ),
        (
            "M-G5⁗ знак снят в SELECT (HAVING оставлен)",
            "SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) AS kolost",
            "SUM(КоличествоШт) AS kolost",
        ),
    ],
)
def test_mg5_prime_symmetric_addition_reddens_gate(
    monkeypatch: pytest.MonkeyPatch, label: str, old: str, new: str
) -> None:
    """Симметричное ДОБАВЛЕНИЕ условия или подмена выражения ресурса обязаны ронять гейт."""
    apply_symmetric(monkeypatch, "reserve-match", old, new)
    with pytest.raises(GranularityViolation, match="G5"):
        assert_granularity_all_copies()


def test_allow_list_tolerates_the_cutoff_clause_only() -> None:
    """Нормализация снимает ТОЛЬКО отсечку: с реальным `as_of` и без него гейт одинаково зелёный.

    Отсечка законно то есть, то нет (зависит от `as_of` и класса таблицы в реестре), а её
    корректность — предмет другого гейта (`assert_cutoff_order`). Если бы allow-list её не снимал,
    штатный прогон краснел бы; если бы снимал слишком много — пропускал бы добавленные условия.
    """
    from datetime import datetime

    assert_granularity_all_copies(None)
    assert_granularity_all_copies(datetime(2026, 8, 30, 9, 8, 42))


# --- Симметричная мутация КЛЮЧА СОЕДИНЕНИЯ (найдено на повторном /speckit-review) -------------------
#
# `_REZ_JOIN` живёт в двух копиях, тексты которых различаются алиасом населения (`o.` против `pop.`).
# Прежняя редакция реестра разводила их по двум единицам «потому что тексты разные» — и симметрично
# сломать ключ соединения было нечем, хотя реестр выглядел полным. Теперь единица одна, подстановка
# покопийная.

def test_symmetric_join_key_change_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ключ соединения подменён ОДИНАКОВО в обеих копиях — гейт обязан упасть на G1."""
    apply_symmetric(
        monkeypatch,
        "reserve-join",
        ("rez.ka = o.ka", "rez.ka = pop.ka"),
        ("rez.ka = o.nom", "rez.ka = pop.nom"),
    )
    with pytest.raises(GranularityViolation, match="G1"):
        assert_granularity_all_copies()


def test_symmetric_cutoff_lookalike_predicate_reddens_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-G5⁵: добавленный предикат, ОДЕТЫЙ В ФОРМУ ОТСЕЧКИ, обязан краснеть.

    Самая тонкая из найденных дыр: две редакции нормализации подряд снимали «что-нибудь похожее на
    отсечку» по шаблону с произвольным литералом, и такой предикат исчезал ДО сравнения с
    `required_shape`. Мутация обнуляла резерв целиком и меняла публикуемые числа, оставаясь зелёной
    у гейта, у инварианта и у всего юнит-набора. Нашли независимо `formula-verifier` и
    `code-reviewer`; вторая, «почти правильная» редакция вскрылась уже при проверке первого фикса.

    Лечится сравнением с ТОЧНЫМ текстом отсечки для текущего `as_of`, а не с шаблоном.
    """
    fake_cut = (
        "AND AdmInserted < DATEADD(microsecond, 1, "
        "CONVERT(datetime2, '1900-01-01 00:00:00', 126))"
    )
    apply_symmetric(
        monkeypatch, "reserve-match", "AdmDeleted IS NULL", f"AdmDeleted IS NULL {fake_cut}"
    )
    with pytest.raises(GranularityViolation, match="G5"):
        assert_granularity_all_copies()
    # И с реальным `as_of` тоже: там подделка становится ВТОРОЙ отсечкой.
    from datetime import datetime

    with pytest.raises(GranularityViolation, match="G5"):
        assert_granularity_all_copies(datetime(2026, 8, 31, 9, 0, 0))


# --- Недостающие мутации разборщика (найдено на повторном /speckit-review, S5) ----------------------

def test_mg4_two_group_by_in_cte_reddens_gate() -> None:
    """M-G4: два `GROUP BY` в одном CTE — грамматика этого не покрывает, значит отказ."""
    mutated = _productive_sql().replace(
        "GROUP BY Заявка, Номенклатура, КлючиАналитики\n    HAVING",
        "GROUP BY Заявка, Номенклатура, КлючиАналитики\n    GROUP BY Заявка\n    HAVING",
    )
    assert mutated != _productive_sql(), "мутация не применилась"
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_mg4_aliased_cte_in_join_reddens_gate() -> None:
    """M-G4: `JOIN rez AS r ON r.…` — вполне вероятная правка, грамматикой не покрыта."""
    mutated = _productive_sql().replace(
        "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka",
        "LEFT JOIN rez AS r ON r.req = o.req AND r.nom = o.nom AND r.ka = o.ka",
    )
    assert mutated != _productive_sql(), "мутация не применилась"
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_reversed_equality_order_is_accepted() -> None:
    """Обратный порядок равенства (`o.ka = rez.ka`) — та же логика, гейт не должен краснеть.

    Проверка против ложного срабатывания: разборщик обязан понимать обе записи, иначе безобидное
    переписывание условия дало бы красный и приучило обходить гейт.
    """
    mutated = _productive_sql().replace(
        "rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka",
        "o.req = rez.req AND o.nom = rez.nom AND o.ka = rez.ka",
    )
    assert mutated != _productive_sql(), "мутация не применилась"
    assert_granularity(mutated, terms=DECLARED_TERMS_B6)


def test_symmetric_cutoff_removal_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-G5⁶: отсечка симметрично УДАЛЕНА из обеих копий — гейт обязан упасть.

    Найдено `formula-verifier` на третьем прогоне. Прежний allow-list принимал обе формы («с
    отсечкой» и «без»), потому что при `as_of=None` отсечки законно нет — и удаление становилось
    неотличимо от штатного случая. Теперь обязательность решает ТОТ ЖЕ реестр источников
    (`cutoff_as_of`), которым пользуется продуктивный путь.

    Проверяется на РЕАЛЬНОМ `as_of`: при `as_of=None` отсечки нет по определению, и отличить её
    удаление там не от чего — это граница метода, а не недосмотр.
    """
    from datetime import datetime

    apply_symmetric(
        monkeypatch,
        "reserve-match",
        ("AdmDeleted IS NULL{cut}", "AdmDeleted IS NULL{cut_rez}"),
        ("AdmDeleted IS NULL", "AdmDeleted IS NULL"),
    )
    with pytest.raises(GranularityViolation, match="G5"):
        assert_granularity_all_copies(datetime(2026, 8, 31, 9, 0, 0))


def test_cutoff_presence_follows_the_source_registry() -> None:
    """Обязательность отсечки берётся из реестра источников, а не зашита в гейт.

    Если класс таблицы резерва в реестре изменится (отсечка перестанет применяться), гейт обязан
    перестать её требовать — иначе он начал бы краснеть на корректном коде. Это то же решение, что
    принимает продуктивный путь через `cutoff_as_of`.
    """
    from src.config.source_registry import TABLE_RESERVE_MOVES
    from src.reconcile.granularity_gate import DECLARED_TERMS

    term = next(t for t in DECLARED_TERMS if t.unit == "reserve-match")
    assert term.cutoff_table == TABLE_RESERVE_MOVES, (
        "член обязан ссылаться на таблицу реестра, а не решать про отсечку самостоятельно"
    )


# --- M-G4′: декой-CTE в комментарии (найдено formula-verifier на финальном прогоне) -----------------
#
# `_extract_cte` брал ПЕРВОЕ вхождение `alias AS (` и не снимал SQL-комментарии. Блочный комментарий
# с копией объявленного текста перехватывал разбор: G1, G2, G3 и G5 проверяли КОММЕНТАРИЙ, пока
# исполнялся настоящий CTE ниже. Симметричная мутация такого вида меняла публикуемые числа (+128 шт)
# и оставалась зелёной у всего.
#
# Сценарий бытовой, а не злонамеренный: в этом коде принято цитировать SQL в комментариях
# (`_REZ_BRIDGE` — почти копия `_REZ`), и достаточно вписать «было: rez AS (…)» В ТЕКСТ ЗАПРОСА.

def _decoy() -> str:
    """Блочный комментарий с дословной копией объявленного CTE + настоящее объявление следом."""
    return "/* " + balances_src._REZ.replace("{cut}", "") + " */\nrez AS ("


@pytest.mark.parametrize(
    ("label", "old", "new"),
    [
        (
            "M-G4′ декой + подмена серии",
            "    WHERE Активность = 0x01 AND СерияНоменклатуры = ?",
            "    WHERE Активность = 0x01 AND СерияНоменклатуры <> ?",
        ),
        (
            "M-G4″ декой + снятая отсечка по знаку",
            "\n    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0",
            "",
        ),
        (
            "M-G4‴ декой + добавленный фильтр",
            "AdmDeleted IS NULL",
            "AdmDeleted IS NULL AND КоличествоШт > 1",
        ),
    ],
)
def test_mg4_prime_decoy_cte_does_not_hide_a_mutation(
    monkeypatch: pytest.MonkeyPatch, label: str, old: str, new: str
) -> None:
    """Копия текста CTE в комментарии НЕ должна прятать настоящую мутацию."""
    from datetime import datetime

    apply_symmetric(monkeypatch, "reserve-match", "rez AS (", _decoy())
    apply_symmetric(monkeypatch, "reserve-match", old, new)
    with pytest.raises(GranularityViolation, match="G[245]"):
        assert_granularity_all_copies(datetime(2026, 8, 31, 9, 0, 0))


def test_comment_added_to_the_constant_reddens_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Комментарий, добавленный В КОНСТАНТУ, — тоже изменение объявленного текста, и он краснеет.

    Это НЕ перегиб, а прямое следствие allow-list и осознанная цена, записанная в контракте: любая
    правка CTE требует правки объявления. Комментарий — ровно тот вектор, которым дважды пытались
    спрятать мутацию (декой-CTE и вложенный комментарий с фальшивой скобкой), поэтому исключения
    для него быть не может.

    Ложных красных на ЧУЖИХ комментариях это не создаёт: комментарий в шаблоне запроса вне
    объявленного CTE снимается перед разбором и на сравнение константы не влияет — см.
    `test_comment_elsewhere_in_the_query_is_not_a_false_positive`.
    """
    from datetime import datetime

    apply_symmetric(monkeypatch, "reserve-match", "rez AS (", _decoy())
    with pytest.raises(GranularityViolation, match="G5"):
        assert_granularity_all_copies(datetime(2026, 8, 31, 9, 0, 0))


def test_comment_elsewhere_in_the_query_is_not_a_false_positive() -> None:
    """Комментарий ВНЕ объявленного CTE — не повод краснеть, даже многострочный.

    Контроль против перегиба: люди комментируют SQL, и гейт, краснеющий на любом комментарии,
    приучал бы себя обходить.
    """
    from datetime import datetime

    as_of = datetime(2026, 8, 31, 9, 0, 0)
    sql = balances_src.build_balances_sql(
        as_of, placement_from_docs=False, request_source="itogi"
    )
    comment = "/* многострочный\n   комментарий\n   вне CTE резерва */\n"
    with_comment = sql.replace("netto AS (", comment + "netto AS (", 1)
    assert with_comment != sql, "мутация не применилась"
    assert_granularity(with_comment, as_of=as_of, terms=DECLARED_TERMS_B6)


def test_duplicate_cte_declaration_reddens_gate() -> None:
    """Два НАСТОЯЩИХ объявления одного CTE — гейт не вправе угадывать, какое исполняется."""
    mutated = _productive_sql().replace(
        "rez AS (", "rez AS (SELECT 1 AS x), rez AS (", 1
    )
    assert mutated != _productive_sql(), "мутация не применилась"
    with pytest.raises(GranularityViolation, match="G4"):
        assert_granularity(mutated, terms=DECLARED_TERMS_B6)


# --- Объявление члена обязано быть fail-closed (замечание ревью) ------------------------------------
#
# Гейт объявляет себя fail-closed, значит и его собственное ОБЪЯВЛЕНИЕ не должно тихо ослаблять
# проверку забытым полем. Обе дыры ниже были ровно такими: значение по умолчанию отключало половину
# G1 или разрешало обе формы отсечки.

def test_declaration_without_population_sources_is_rejected() -> None:
    """Без `population_sources` G1 знал бы лишь «источник один» — объявление отвергается.

    Проверка «один источник» без «какой именно» и была той дырой, через которую перевод ВСЕХ
    равенств на чужой CTE проходил зелёным. Значение по умолчанию `()` осталось ради порядка полей
    dataclass, поэтому пустое объявление обязано падать, а не молча выключать половину G1.
    """
    with pytest.raises(ValueError, match="population_sources"):
        DeclaredTerm(
            unit="x",
            cte_alias="rez",
            join_pairs=(("req", "req"),),
            group_key=("Заявка",),
            rationale="—",
        )


def test_declaration_without_join_pairs_is_rejected() -> None:
    """Без `join_pairs` парность сверять не с чем — объявление отвергается."""
    with pytest.raises(ValueError, match="join_pairs"):
        DeclaredTerm(
            unit="x",
            cte_alias="rez",
            join_pairs=(),
            population_sources=("ost",),
            group_key=("Заявка",),
            rationale="—",
        )


def test_declaration_with_unaccounted_bound_parameter_is_rejected() -> None:
    """`?` в объявленной форме без объявленного значения — fail-open, отвергается.

    Это и есть правило, закрывающее класс: не «проверьте вот этот параметр», а «каждый `?` обязан
    быть объявлен вместе со значением». Новый связываемый параметр, добавленный завтра, уронит
    объявление, а не пройдёт молча под дословно совпадающим текстом.
    """
    with pytest.raises(ValueError, match="связываемых параметров"):
        DeclaredTerm(
            unit="x",
            cte_alias="rez",
            join_pairs=(("req", "req"),),
            population_sources=("ost",),
            group_key=("Заявка",),
            rationale="—",
            required_shape="SELECT 1 FROM t WHERE Серия = ? GROUP BY Заявка",
        )


def test_declaration_with_cutoff_marker_requires_a_registry_table() -> None:
    """Маркер отсечки в `required_shape` без `cutoff_table` — фактически fail-open, отвергается."""
    with pytest.raises(ValueError, match="cutoff_table"):
        DeclaredTerm(
            unit="x",
            cte_alias="rez",
            join_pairs=(("req", "req"),),
            population_sources=("ost",),
            group_key=("Заявка",),
            rationale="—",
            required_shape="SELECT 1 FROM t WHERE AdmDeleted IS NULL <CUT> GROUP BY Заявка",
        )


# --- Сверки уровня объявления (`G4` на импорте) — доказаны красным, окно 103, п. 7 ------------------
#
# `_unassigned` и `_mismatched` поднимаются В ТЕЛЕ МОДУЛЯ, на импорте. Проверить их обычным тестом
# нельзя: к моменту сбора тестов модуль уже импортирован, и подменять его словари поздно —
# `monkeypatch.setattr` меняет атрибут ПОСЛЕ того, как сверка отработала. Поэтому обе сверки жили
# без единого красного: они выглядели работающими и не были доказаны ничем.
#
# Способ — загрузить МУТИРОВАННЫЙ ИСХОДНИК в отдельное пространство имён: тело модуля выполняется
# заново, и сверка отрабатывает на подменённом объявлении. Продуктивный модуль при этом не трогается
# (собственный `dict`, своё имя в `sys.modules` не регистрируется), поэтому соседние тесты видят
# исходный `granularity_gate`.

def _load_mutated_gate(old: str, new: str) -> None:
    """Выполнить тело `granularity_gate` с одной подменённой строкой объявления."""
    import importlib.util
    import sys

    path = _REPO / "src" / "reconcile" / "granularity_gate.py"
    source = path.read_text(encoding="utf-8")
    assert source.count(old) == 1, (
        f"якорь мутации {old!r} встречается {source.count(old)} раз(а) — мутация не применилась бы "
        "однозначно, и «красный» доказывал бы не то место"
    )
    mutated = source.replace(old, new)
    assert mutated != source, "мутация не применилась — тест ничего не проверяет"

    probe_name = "granularity_gate_probe"
    spec = importlib.util.spec_from_loader(probe_name, loader=None)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    module.__file__ = str(path)
    # Зонд регистрируется под СВОИМ именем: `@dataclass` ищет модуль объявления в `sys.modules`, и
    # без записи разбор объявлений падал бы `AttributeError` — красный не от предмета проверки.
    # Продуктивный `src.reconcile.granularity_gate` при этом обязан остаться ТЕМ ЖЕ объектом, иначе
    # соседние тесты сравнивали бы классы из двух разных загрузок модуля.
    before = sys.modules.get("src.reconcile.granularity_gate")
    sys.modules[probe_name] = module
    try:
        exec(compile(mutated, str(path), "exec"), module.__dict__)
    except Exception as exc:  # noqa: BLE001 — переносим, а не глотаем; см. ниже
        # Зонд выполняет тело модуля заново, поэтому `GranularityViolation` внутри него — ДРУГОЙ
        # объект класса, и `pytest.raises` по продуктивному классу его не поймал бы. Тождество
        # правила проверяется по имени класса ЗДЕСЬ, а сообщение — узким `match=` в тесте.
        assert type(exc).__name__ == "GranularityViolation", (
            f"тело модуля упало не сверкой объявления, а {type(exc).__name__}: {exc}"
        )
        raise GranularityViolation(str(exc)) from exc
    finally:
        sys.modules.pop(probe_name, None)
        assert sys.modules.get("src.reconcile.granularity_gate") is before, (
            "загрузка зонда подменила продуктивный модуль — побочный эффект на соседние тесты"
        )


def test_a_term_assigned_to_no_query_is_red_on_import() -> None:
    """`_unassigned`: объявленный член, не отнесённый ни к одному запросу, роняет импорт.

    Без красного эта сверка обещала бы, что «объявление есть покрытие»: член, забытый в
    `_TERMS_OF_QUERY`, не проверялся бы НИКОГДА, а список `DECLARED_TERMS` выглядел бы полным.
    """
    with pytest.raises(GranularityViolation, match=r"^G4: члены \['reserve-match'\] объявлены"):
        _load_mutated_gate('    "B6": ("reserve-match",),', '    "B6": (),')


def test_a_query_key_out_of_sync_with_its_name_is_red_on_import() -> None:
    """`_mismatched`: ключ `_QUERY_SHAPES` разошёлся с `DeclaredQuery.name` — импорт падает.

    Имя едет в сообщения `G6` и `G5-param` и в узкие `match=` тестов: рассинхрон дал бы ВЕРНЫЙ
    красный с НЕВЕРНЫМ адресом, то есть починку не того места. Доказательство — то же, что у
    `_unassigned` выше (окно 103, п. 7).
    """
    with pytest.raises(GranularityViolation, match=r"^G4: ключ `_QUERY_SHAPES` разошёлся"):
        _load_mutated_gate(
            'name="requests_src (B3 ЗаяУтв)",',
            'name="requests_src (B3 ЗаяУтв) РАССИНХРОН",',
        )


def test_the_branched_copies_are_named_explicitly_and_completely() -> None:
    """`_BRANCHED_BY_SOURCE` объявлен явно и согласован с `_QUERY_SHAPES` — окно 103, группа D.

    Ветвление ключа формы раньше опознавалось по ПРЕФИКСУ имени копии
    (`name.startswith("plan_balances_src (B9a")`). Префикс — это необъявленное утверждение «любая
    будущая копия с таким началом имени раздваивается по варианту источника»; проверял его никто,
    а ошибиться он мог молча: копия без пары форм получила бы ключ, которого нет в allow-list.

    Здесь сверяется ровно то, что комментарий у объявления обещает: у каждого имени из множества
    есть ОБЕ формы, `/register` и `/docs`, и лишних ветвлений в allow-list нет.
    """
    from src.reconcile.granularity_gate import _BRANCHED_BY_SOURCE, _QUERY_SHAPES

    assert _BRANCHED_BY_SOURCE, "множество пусто — сверка ниже доказывала бы пустоту"
    for name in _BRANCHED_BY_SOURCE:
        missing = [b for b in ("register", "docs") if f"{name}/{b}" not in _QUERY_SHAPES]
        assert not missing, (
            f"копия {name!r} объявлена раздваивающейся, но форм {missing} нет в `_QUERY_SHAPES` — "
            "прогон дал бы красный G4 на ветке, которую никто не объявлял"
        )

    branched_in_shapes = {key.rsplit("/", 1)[0] for key in _QUERY_SHAPES if key.endswith(("/register", "/docs"))}
    assert branched_in_shapes == set(_BRANCHED_BY_SOURCE), (
        f"allow-list содержит раздвоенные формы для {sorted(branched_in_shapes)}, а объявлено "
        f"{sorted(_BRANCHED_BY_SOURCE)} — одно из двух объявлений неверно, и «ключ соберётся» "
        "держалось бы на совпадении имён"
    )
