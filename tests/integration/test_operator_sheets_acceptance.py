"""Приёмочный тест листа-источника против контракта — окно 110, Э1-Б. T014 (tasks.md).

Скипается без `MSSQL_HOST` (см. tests/conftest.py) — громкий skip, не тихий зелёный (принцип V).
Сверяет СТРУКТУРУ (колонки, уникальность ключа, тип `Период`) на периоде golden, тем же, что и
`tests/integration/test_build_report.py`: не числа (эталона чистоты нет, предусловие Э1-П2, FR-018),
а форму — то, что действительно можно утверждать сегодня.
"""

from __future__ import annotations

from datetime import date

from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import get_connection
from src.excel.operator_sheets_writer import COLUMNS
from src.models.run_metadata import PeriodParams
from src.transform.aggregate import aggregate
from src.transform.context import load_context
from src.transform.operator_sheets import build_operator_sheet_rows
from src.transform.sources import build_tab

_PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 5, 1), date2=date(2026, 6, 1), date3=date(2026, 7, 1),
    today=date(2026, 7, 7), shipping_end1=date(2026, 4, 20), shipping_end2=date(2026, 9, 1),
)


def _build_rows():  # type: ignore[no-untyped-def]
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        tab = build_tab(conn, _PERIOD)
        ctx = load_context(conn, tab)
    agg = aggregate(tab, ctx)
    return build_operator_sheet_rows(agg, ctx, reporting_month=_PERIOD.date1)


def test_columns_match_contract_exactly() -> None:
    """Имена и порядок колонок — посимвольно как в файле оператора (docs/contracts/operator-sheets-v1.md)."""
    assert COLUMNS == ["Поле2", "Группа", "Поле1", "Период", "Масса", "Монтировка", "Металл", "Масса в чистоте"]


def test_key_is_unique() -> None:
    """FR-003: ключ канал×группа×блок×период×металл уникален (0 дублей, как в эталонном файле)."""
    rows = _build_rows()
    assert rows, "лист-источник не должен быть пуст на периоде golden"
    keys = [(r.channel, r.group_name, r.block, r.period, r.metal) for r in rows]
    assert len(keys) == len(set(keys)), "найдены дублирующиеся ключи — нарушение FR-003"


def test_period_is_always_a_real_date() -> None:
    """FR-005: Период — настоящая дата во всех строках, не Excel-serial (не int)."""
    rows = _build_rows()
    assert rows
    for r in rows:
        assert isinstance(r.period, date), f"Период не является датой: {r.period!r} (блок {r.block})"


def test_block_dictionary_is_within_nine_named_values() -> None:
    """Блоки листа — подмножество девяти именованных значений контракта (включая ЗаяУтвД, R4)."""
    rows = _build_rows()
    assert rows
    known = {
        "ЗаяНеСогл", "ЗаяУтв", "ЗаяУтвД", "Коррект", "Остатки", "ОстаткиНепр",
        "ОстатокПланов", "ФактБрак", "ФактПлан",
    }
    blocks = {r.block for r in rows}
    assert blocks <= known, f"неизвестные блоки в выходе: {blocks - known}"


def test_metal_dictionary_is_exactly_two_values() -> None:
    """FR-006.1: Металл — строго {Золото, Серебро}, тотальная функция от имени группы."""
    rows = _build_rows()
    assert rows
    assert {r.metal for r in rows} <= {"Золото", "Серебро"}


def test_mass_fine_g_proportional_and_sign_matches_mass_g() -> None:
    """Обобщённый инвариант: |mass_fine_g| <= |mass_g|, знак совпадает (доля из [0,1]).

    Найдено на живом прогоне (T014, 2026-09-23): блок `Коррект` бывает ОТРИЦАТЕЛЬНЫМ (корректировка
    в минус) — контрактное «отрицательных и нулевых нет» было фактом ОДНОГО снимка (эталонный файл),
    а не структурным правилом (в PowerQuery нет фильтра на знак массы). Буквальный
    `0 <= mass_fine_g <= mass_g` из F8.4 относится к ПУБЛИКУЕМОМУ капчуру (`CAPTURE_SOURCES`, восемь
    источников), а `Коррект` в него не входит (`src/capture/model.py`, «Коррект исключён вместе с
    задокументированной дельтой +16,1 %») — конфликта с принятым соседями инвариантом здесь нет.
    """
    rows = _build_rows()
    assert rows
    violations = [
        r for r in rows
        if abs(r.mass_fine_g) > abs(r.mass_g) or (r.mass_fine_g < 0) != (r.mass_g < 0) and r.mass_g != 0
    ]
    assert not violations, f"нарушений инварианта: {len(violations)} (первое: {violations[0]})"


def test_capture_sources_mass_fine_g_within_declared_invariant() -> None:
    """Буквальный `0 <= mass_fine_g <= mass_g` (F8.4) — на подмножестве ВОСЬМИ источников капчура."""
    from src.capture.model import CAPTURE_SOURCES

    rows = [r for r in _build_rows() if r.block in CAPTURE_SOURCES]
    assert rows
    violations = [r for r in rows if not (0 <= r.mass_fine_g <= r.mass_g)]
    assert not violations, f"нарушений инварианта капчура: {len(violations)} (первое: {violations[0]})"
