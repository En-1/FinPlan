"""Срабатывание `INV-9` обязано быть видно из результата прогона — окно 103, группа C, REQ-6.

## Что здесь предмет, а что явно НЕ предмет

Предмет — **видимость** отказа снаружи. `INV-9` срабатывает по качеству мастер-данных 1С: плановый
период не разрешается ни одним уровнем правила §4.1, и это свойство ДАННЫХ, а не наш дефект.
Отказ поэтому приходит без предупреждения и в момент, который мы не выбираем.

До окна 103 такой отказ выглядел снаружи так: `assert_valid` поднимается ДО `publish_local`, версия
захвата не создаётся, паспорт (`row_count`, отпечаток, счётчики) не печатается вовсе, а в `stderr`
уходит одна строка `ОШИБКА (CaptureValidationError): …` с кодом возврата 18. Громко — но
бесструктурно: планировщик и оператор видят «прогон упал», а не «сорвался INV-9». Незамеченный
отказ есть незамеченный пропуск ЦЕЛОГО прогона.

**Не предмет: само правило `INV-9`.** Вердикт «проверка права» вынесен 02.09 и не пересматривается.
Ни `xfail`, ни маскировка, ни смягчение сюда не входят — меняется только видимость срабатывания.
Дашборд, алерт и внешний запуск — внешний контур, вне окна (`docs/backlog.md`).

## Чем это доказано красным

Сигнал снимается двумя разными способами, и каждый обязан краснить свой тест:

* убрать `violated_invariants` из сводки — краснеет `test_the_rejection_summary_names_the_broken_invariant`;
* убрать перехват `CaptureValidationError` из команды `capture` — краснеет
  `test_the_capture_command_publishes_the_rejection_summary` (сканируется исходник команды, потому
  что живого прогона к BI в наборе кода нет и быть не должно).
"""

from __future__ import annotations

import ast
import json
import pathlib
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest

from src.capture.model import UNRESOLVED_PERIOD, CaptureRow
from src.capture.validate import (
    CaptureValidationError,
    assert_valid,
    check_rows,
    rejection_summary,
)

#: Корень репозитория: путь от `cwd` сделал бы разбор исходника зависимым от каталога запуска.
_REPO = pathlib.Path(__file__).resolve().parents[2]


def _row(*, period: date | None, use_flag: bool) -> CaptureRow:
    return CaptureRow(
        period=period,
        channel="Остатки ОСП",
        analytic_group_code="00002",
        analytic_group_name="Массовка",
        source_code="ЗаяУтв",
        contract_type_d=False,
        use_flag=use_flag,
        qty_pcs=Decimal("10.000"),
        mass_g=Decimal("20.500"),
    )


#: Строка, на которой `INV-9` срабатывает по существу: сентинел периода при `use_flag = 1`, то есть
#: строка ИДЁТ В ОТЧЁТ, а периода у неё нет. Подставить его нечем и спрятать нельзя.
_INV9_ROW = _row(period=UNRESOLVED_PERIOD, use_flag=True)


def test_the_inv9_row_is_what_actually_breaks_the_invariant() -> None:
    """Страховка от вакуума: образец обязан ронять именно `INV-9`, а не соседний инвариант.

    Без неё «сводка называет INV-9» могло бы держаться на строке, ломающей что-то другое, и красный
    приходил бы не оттуда, откуда думает тест.
    """
    codes = [v.code for v in check_rows([_INV9_ROW], "summary")]
    assert codes == ["INV-9"], f"образец ломает {codes}, а обязан ровно INV-9"


def test_the_rejection_summary_names_the_broken_invariant() -> None:
    """Сводка отказа называет `INV-9` кодом, а не только внутри текста сообщения.

    Коды берутся из `exc.codes` — структурно. Разбор кодов обратно из готовой строки был бы второй
    записью формата сообщения и разошёлся бы с первой молча.
    """
    with pytest.raises(CaptureValidationError) as caught:
        assert_valid(
            [_INV9_ROW],
            "summary",
            checksums={},
            declared_as_of=datetime(2026, 9, 6, 12, 0, 0),
            applied_as_of=datetime(2026, 9, 6, 12, 0, 0),
        )

    summary = rejection_summary(caught.value)
    assert summary["status"] == "rejected"
    assert summary["exit_code"] == 18, "код возврата обязан остаться прежним — сводка его не меняет"
    assert "INV-9" in summary["violated_invariants"], (
        "сводка отказа не называет INV-9: снаружи виден только факт «прогон упал», и срабатывание "
        "по качеству мастер-данных 1С неотличимо от любой другой ошибки"
    )
    # Сводка обязана быть машиночитаемой: её печатает CLI, и её читает планировщик.
    # `assert_valid` вызван без контрольных сумм, поэтому рядом законно стоит INV-5 — проверяется
    # присутствие INV-9, а не одиночество: «ровно INV-9» держит вакуум-страховка выше, на `check_rows`.
    assert "INV-9" in json.loads(json.dumps(summary, ensure_ascii=False))["violated_invariants"]


def test_the_summary_carries_every_broken_invariant_without_repeats() -> None:
    """Несколько нарушений — все коды в сводке, каждый один раз и в порядке проверки."""
    rows = [
        _INV9_ROW,
        # Второе нарушение INV-9 (пустой период) — оно же проверяет, что код НЕ дублируется.
        _row(period=None, use_flag=False),
        replace(_row(period=date(2026, 8, 1), use_flag=True), channel="нет такого канала"),
    ]
    exc = CaptureValidationError("x", tuple(check_rows(rows, "summary")))
    assert set(exc.codes) >= {"INV-1", "INV-9"}, f"коды {exc.codes}"
    assert len(exc.codes) == len(set(exc.codes)), f"код повторился: {exc.codes}"
    assert rejection_summary(exc)["violated_invariants"] == list(exc.codes)


def test_the_capture_command_publishes_the_rejection_summary() -> None:
    """Команда `capture` перехватывает отказ инварианта и печатает сводку, а не только падает.

    Проверяется по исходнику: живого прогона к BI в наборе кода нет и быть не должно, а «мы же
    помним, что перехват на месте» — не проверка. Снятие перехвата обязано краснить здесь.

    Перехват обязан ПЕРЕподнимать исключение: код возврата 18, лог и отказ от публикации остаются
    ровно теми же — добавлена только видимость. Проглоченный отказ был бы куда хуже незамеченного.

    **Обработчик обязан накрывать `build_capture`, а не стоять где-нибудь в функции** (найдено
    гейтом `review` окна 103, круг 1). Прежняя редакция собирала ВСЕ `ast.Try` тела команды и
    требовала лишь, чтобы у какого-то из них был обработчик `CaptureValidationError`: вынос
    `build_capture` из-под `try` при оставленном вхолостую обработчике проходил зелёным — зонд дал
    4 passed. То есть сторож `REQ-6` страдал ровно тем дефектом, который закрывает п. 3 мандата:
    объявление шире проверки. `assert_valid` вызывается ВНУТРИ `build_capture`, поэтому накрыт
    обязан быть именно он.
    """
    tree = ast.parse((_REPO / "src" / "cli.py").read_text(encoding="utf-8"))
    commands = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "capture_cmd"
    ]
    assert len(commands) == 1, (
        f"команда `capture` (`capture_cmd`) найдена {len(commands)} раз — разбор смотрит не туда"
    )

    def _calls(nodes: list[ast.stmt], name: str) -> bool:
        return any(
            isinstance(inner, ast.Call)
            and (
                (isinstance(inner.func, ast.Name) and inner.func.id == name)
                or (isinstance(inner.func, ast.Attribute) and inner.func.attr == name)
            )
            for node in nodes
            for inner in ast.walk(node)
        )

    guarding = [
        node
        for node in ast.walk(commands[0])
        if isinstance(node, ast.Try) and _calls(node.body, "build_capture")
    ]
    assert guarding, (
        "вызов `build_capture` не накрыт `try` — сводка отказа не печатается, даже если обработчик "
        "`CaptureValidationError` где-то в функции есть. `assert_valid` поднимается ВНУТРИ "
        "`build_capture`, и накрывать надо именно его"
    )

    handlers = [
        handler
        for node in guarding
        for handler in node.handlers
        if isinstance(handler.type, ast.Name) and handler.type.id == "CaptureValidationError"
    ]
    assert handlers, (
        "`try` вокруг `build_capture` не перехватывает CaptureValidationError — сводка отказа не "
        "печатается, и срабатывание INV-9 снова видно только как код возврата 18"
    )
    body = ast.dump(ast.Module(body=[s for h in handlers for s in h.body], type_ignores=[]))
    assert "rejection_summary" in body, (
        "перехват есть, но сводка не строится `rejection_summary` — сигнал снят"
    )
    assert "'Raise'" in body or "Raise(" in body, (
        "перехват не переподнимает исключение: отказ был бы проглочен, прогон завершился бы успехом, "
        "и незамеченный пропуск стал бы НЕОТЛИЧИМ от нормального прогона"
    )


def test_the_code_set_does_not_reach_the_database_through_this_import() -> None:
    """Условие, при котором соседний тест `test_admdeleted_gate` законен, — записано, а не подразумевается.

    `tests/unit/test_admdeleted_gate.py` импортирует модуль набора ДАННЫХ
    (`tests.integration.test_reservations_soft_delete`), чтобы сверить константу `FILTER` с
    продуктивным текстом в наборе, гейтящем MR. Это безопасно ровно пока на уровне МОДУЛЯ там нет
    обращений к БД: появись такое — набор кода начал бы требовать живую BI, и MR гейтил бы уже не
    код (найдено гейтом `review` окна 103).
    """
    tree = ast.parse(
        (_REPO / "tests" / "integration" / "test_reservations_soft_delete.py").read_text(
            encoding="utf-8"
        )
    )
    forbidden = {"get_connection", "fetch_all", "connect_with_retry"}
    top_level = [n for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.ClassDef))]
    reached = {
        inner.func.id
        for node in top_level
        for inner in ast.walk(node)
        if isinstance(inner, ast.Call)
        and isinstance(inner.func, ast.Name)
        and inner.func.id in forbidden
    }
    assert not reached, (
        f"на уровне модуля набора данных вызывается {sorted(reached)} — импорт из набора кода "
        "потянул бы за собой обращение к живой BI, и набор, гейтящий MR, перестал бы быть набором кода"
    )
