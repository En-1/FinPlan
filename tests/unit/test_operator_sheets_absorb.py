"""Защита слияния словарей листа оператора — В2 (окно 131, «Лист-источник / П13»).

До окна шесть `combined.update(...)` при пересечении ключей `(channel, group_name, block, period)`
молча замещали пару `(qty, qty_fine)` последним слагаемым — масса терялась без ошибки, лога и
счётчика (класс «нарушение гранулярности»). Правило окна: `_absorb` отказывает прогоном
(`OperatorSheetGranularityError`), называя слагаемое-источник коллизии. Мутации применяются
подменой слагаемых правила сборки в модуле (`monkeypatch.setattr`) — тот же принцип, что у
`test_operator_sheets_mutations.py` (мутация обязана примениться, иначе прогон ничего не доказывает).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.transform import operator_sheets as ops
from src.transform.channel import CH_OSP

PERIOD = date(2026, 9, 1)
KEY = (CH_OSP, "Цепи", "ФактПлан", PERIOD)
OTHER_KEY = (CH_OSP, "Цепи", "ЗаяУтв", PERIOD)


# --- _absorb: функция слияния ----------------------------------------------------------------------


def test_absorb_merges_disjoint_keys() -> None:
    combined = {KEY: (Decimal(1), Decimal("0.5"))}
    ops._absorb(combined, {OTHER_KEY: (Decimal(2), Decimal("1.0"))}, "тест-слагаемое")
    assert set(combined) == {KEY, OTHER_KEY}, "непересекающиеся слагаемые сливаются без потерь"


def test_absorb_rejects_key_collision_and_names_origin() -> None:
    combined = {KEY: (Decimal(1), Decimal("0.5"))}
    with pytest.raises(ops.OperatorSheetGranularityError) as exc:
        ops._absorb(combined, {KEY: (Decimal(2), Decimal("1.0"))}, "А5 все каналы, как есть")
    assert "А5 все каналы, как есть" in str(exc.value), "отказ обязан называть слагаемое-источник"
    assert combined == {KEY: (Decimal(1), Decimal("0.5"))}, "при отказе значение не затёрто"


# --- build_operator_sheet_rows: коллизия двух слагаемых правила -----------------------------------


def test_sheet_build_rejects_cross_term_collision(monkeypatch: pytest.MonkeyPatch) -> None:
    """Коллизия между двумя слагаемыми правила сборки — отказ прогона, а не тихая перезапись.

    Первый прямой блок и синтетический выставочный ЗаяУтв возвращают один и тот же ключ — до
    окна 131 последний молча затирал бы первого; теперь `build_operator_sheet_rows` отказывает.
    """

    def fake_sum_direct(population, ctx, blocks, exhibition):
        if blocks is ops._NON_EXHIBITION_ONLY_BLOCKS:
            return {KEY: (Decimal(1), Decimal("0.5"))}
        return {}

    monkeypatch.setattr(ops, "_population", lambda *a, **k: [])
    monkeypatch.setattr(ops, "_sum_direct", fake_sum_direct)
    monkeypatch.setattr(
        ops, "_synthetic_zayautv_exhibition", lambda *a, **k: {KEY: (Decimal(2), Decimal("1.0"))}
    )
    monkeypatch.setattr(ops, "_subset_zayautvd", lambda *a, **k: {})
    with pytest.raises(ops.OperatorSheetGranularityError) as exc:
        ops.build_operator_sheet_rows([], None, reporting_month=PERIOD)  # type: ignore[arg-type]
    assert "выставочн" in str(exc.value), "имя слагаемого-источника попадает в отказ"


def test_sheet_build_absorbs_disjoint_terms(monkeypatch: pytest.MonkeyPatch) -> None:
    """Непересекающиеся слагаемые собираются вместе: оба ключа доходят до строк листа."""

    def fake_sum_direct(population, ctx, blocks, exhibition):
        if blocks is ops._NON_EXHIBITION_ONLY_BLOCKS:
            return {KEY: (Decimal(1), Decimal("0.5"))}
        return {}

    monkeypatch.setattr(ops, "_population", lambda *a, **k: [])
    monkeypatch.setattr(ops, "_sum_direct", fake_sum_direct)
    monkeypatch.setattr(
        ops, "_synthetic_zayautv_exhibition", lambda *a, **k: {OTHER_KEY: (Decimal(2), Decimal("1.0"))}
    )
    monkeypatch.setattr(ops, "_subset_zayautvd", lambda *a, **k: {})
    rows = ops.build_operator_sheet_rows([], None, reporting_month=PERIOD)  # type: ignore[arg-type]
    assert {(r.channel, r.group_name, r.block, r.period) for r in rows} == {KEY, OTHER_KEY}
