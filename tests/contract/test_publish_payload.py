"""Контракт тела публикации: заголовок, порядок колонок, нормализация значений — T045, FR-023.

Проверяется форма, **снятая с реализации сервиса** (боевой контур, 2026-08-18), а не форма из
`contracts/capture-publish.md`: они расходятся, и расхождение молча ломало бы загрузку. Каждая
проверка здесь соответствует конкретному отказу, который сервис выдаёт на неверном теле:

* `header_mismatch` — не тот разделитель или не тот состав колонок для гранулярности;
* `meta_invalid` — `checksums` не объект, меры не строками, отпечаток не 64 hex;
* `row_count_mismatch` — объявленное число строк не равно принятому.

Главное различие, которое нельзя выразить иначе как составом заголовка: `NULL` означает «измерения нет
на этой гранулярности», а `0x00…00` — «измерение есть, ссылка пустая». В CSV оба выглядят пустой
ячейкой, поэтому `summary` обязан ехать **без** колонок измерений, а не с пустым хвостом.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
from datetime import date, datetime
from decimal import Decimal

import pytest

from src.capture.model import (
    EMPTY_REF,
    CaptureMeta,
    CaptureRow,
    CheckResult,
    Checksum,
    Grain,
    ReadinessVerdict,
    SourceStamp,
)
from src.capture.publisher import (
    DETAIL_COLUMNS,
    DETAIL_ONLY_COLUMNS,
    SUMMARY_COLUMNS,
    meta_payload,
    rows_csv,
    rows_csv_gz,
)

AS_OF = datetime(2026, 8, 14, 9, 0, 42)

#: Заголовки, которые сервис перечисляет в диагностике `header_mismatch` (замер 2026-08-18).
#: Окно 110 (Э1-Б, F8.4, docs/issues/draft-f8-3-otvet-i-f8-4.md): `mass_fine_g` принято сервисом
#: десятым ОБЩИМ полем (в той же строке, что `mass_g`, для ОБЕИХ гранулярностей) — заголовок обновлён
#: вместе с контрактом, не является регрессией по формату провода.
SERVICE_SUMMARY_HEADER = (
    "period,channel,analytic_group_code,analytic_group_name,source_code,"
    "contract_type_d,use_flag,qty_pcs,mass_g,mass_fine_g"
)
SERVICE_DETAIL_HEADER = (
    SERVICE_SUMMARY_HEADER
    + ",request_ref,request_name,plan_ref,plan_name,cw_ref,cw_name,nomenclature_ref,plan_type_name"
)


def summary_row(**overrides: object) -> CaptureRow:
    base: dict[str, object] = {
        "period": date(2026, 5, 1),
        # Настоящее отчётное имя канала, а не произвольная строка: фикстура переиспользуется
        # проверками инвариантов, где канал вне списка восьми — нарушение INV-1.
        "channel": "Остатки Выст",
        "analytic_group_code": "00002",
        "analytic_group_name": "Массовка",
        "source_code": "ФактПлан",
        "contract_type_d": False,
        "use_flag": True,
        "qty_pcs": Decimal("10.000"),
        "mass_g": Decimal("20.500"),
    }
    base.update(overrides)
    return CaptureRow(**base)  # type: ignore[arg-type]


def detail_row(**overrides: object) -> CaptureRow:
    base: dict[str, object] = {
        "request_ref": bytes.fromhex("11" * 16),
        "request_name": "Заявка 1",
        "plan_ref": EMPTY_REF,
        "plan_name": "",
        "cw_ref": bytes.fromhex("22" * 16),
        "cw_name": "ЦР",
        "nomenclature_ref": bytes.fromhex("33" * 16),
        "plan_type_name": "Оперативный",
    }
    base.update(overrides)
    return summary_row(**base)


def meta_for(grain: Grain, rows: int = 1) -> CaptureMeta:
    check = CheckResult(name="stability", status="passed", detail="две одинаковые пробы")
    return CaptureMeta(
        as_of=AS_OF,
        grain=grain,
        as_of_source="max_non_rollbackable",
        status="accepted",
        row_count=rows,
        fingerprint="a" * 64,
        sources=(
            SourceStamp(
                source_code="ФактПлан",
                tables=("Документы.План",),
                load_class="incremental",
                vintage=datetime(2026, 8, 14, 8, 55),
                residual_gap_seconds=319,
                cutoff_applied=True,
                threshold_seconds=86400,
            ),
        ),
        checksums={
            "ФактПлан": Checksum(
                row_count=1, sum_qty_pcs=Decimal("10.000"), sum_mass_g=Decimal("20.500")
            ),
            "Остатки": Checksum(
                row_count=1, sum_qty_pcs=Decimal("1.500"), sum_mass_g=Decimal("2.250")
            ),
        },
        readiness=ReadinessVerdict(
            stability=check,
            propagation=CheckResult(name="propagation", status="passed", detail="20/20"),
            thresholds=CheckResult(name="thresholds", status="passed", detail="разрыв 319 с"),
            decided_at=AS_OF,
        ),
        created_at=AS_OF,
        created_by="tester",
        tool_version="2.5.0",
    )


def header_of(text: str) -> str:
    return text.splitlines()[0]


# --- заголовок и порядок колонок ---------------------------------------------------------------


def test_summary_header_is_exactly_what_the_service_expects() -> None:
    """Сервис сверяет заголовок посимвольно: любое отличие — `header_mismatch`."""
    assert header_of(rows_csv([summary_row()], "summary")) == SERVICE_SUMMARY_HEADER


def test_detail_header_is_exactly_what_the_service_expects() -> None:
    assert header_of(rows_csv([detail_row()], "detail")) == SERVICE_DETAIL_HEADER


def test_summary_omits_dimension_columns_entirely() -> None:
    """`summary` едет 10 колонками (окно 110: `mass_fine_g` десятой — F8.4), а не 18 с пустым хвостом.

    Пустой хвост означал бы `0x00…00`-подобное «значение есть, оно пустое», тогда как на этой
    гранулярности измерений нет вовсе (`NULL` в `capture_row`). Различить два смысла в CSV можно
    только составом заголовка.
    """
    columns = header_of(rows_csv([summary_row()], "summary")).split(",")
    assert len(columns) == 10
    assert not set(columns) & set(DETAIL_ONLY_COLUMNS)


def test_detail_carries_all_seventeen_columns() -> None:
    """Имя теста сохранено историческим (было 17 до окна 110) — сейчас 18 колонок (+ `mass_fine_g`)."""
    assert len(header_of(rows_csv([detail_row()], "detail")).split(",")) == 18
    assert DETAIL_COLUMNS == SUMMARY_COLUMNS + DETAIL_ONLY_COLUMNS


def test_delimiter_is_comma_not_semicolon() -> None:
    """Точка с запятой (наш локальный формат) даёт `header_mismatch` — замер 2026-08-18."""
    text = rows_csv([summary_row()], "summary")
    assert ";" not in header_of(text)
    assert header_of(text).count(",") == 9


def test_row_has_the_same_column_count_as_the_header() -> None:
    for grain, row in (("summary", summary_row()), ("detail", detail_row())):
        lines = rows_csv([row], grain).splitlines()  # type: ignore[arg-type]
        assert len(lines[1].split(",")) == len(lines[0].split(","))


# --- нормализация значений ---------------------------------------------------------------------


def parsed(row: CaptureRow, grain: Grain) -> dict[str, str]:
    text = rows_csv([row], grain)
    return next(iter(csv.DictReader(io.StringIO(text), delimiter=",")))


def test_measures_carry_exactly_three_decimals() -> None:
    """`numeric(18,3)` на стороне сервиса: форма записи меры не должна зависеть от формы `Decimal`."""
    record = parsed(summary_row(qty_pcs=Decimal("10"), mass_g=Decimal("20.5")), "summary")
    assert record["qty_pcs"] == "10.000"
    assert record["mass_g"] == "20.500"


def test_booleans_are_zero_and_one() -> None:
    record = parsed(summary_row(contract_type_d=True, use_flag=False), "summary")
    assert (record["contract_type_d"], record["use_flag"]) == ("1", "0")


def test_period_is_iso_and_absent_period_is_empty() -> None:
    assert parsed(summary_row(), "summary")["period"] == "2026-05-01"
    assert parsed(summary_row(period=None), "summary")["period"] == ""


def test_refs_are_lowercase_hex_and_empty_ref_is_thirty_two_zeros() -> None:
    """Пустая ссылка — 32 нуля, а НЕ пустая ячейка: в `detail` это значение, а не отсутствие."""
    record = parsed(detail_row(), "detail")
    assert record["request_ref"] == "11" * 16
    assert record["plan_ref"] == "0" * 32
    assert record["plan_ref"] != ""


def test_rows_go_in_canonical_order() -> None:
    """Порядок строк тот же, по которому считается отпечаток, — иначе сервис не сверит содержимое."""
    first = summary_row(analytic_group_code="00001")
    second = summary_row(analytic_group_code="00002")
    assert rows_csv([second, first], "summary") == rows_csv([first, second], "summary")


def test_measure_finer_than_declared_precision_is_refused() -> None:
    """Четвёртый знак — незадекларированная точность: молча округлять меру нельзя (принцип I)."""
    with pytest.raises(ValueError, match="точнее numeric"):
        rows_csv([summary_row(qty_pcs=Decimal("1.00049"))], "summary")


# --- квотирование: следствие перехода с `;` на запятую -------------------------------------------


def test_a_name_containing_a_comma_is_quoted() -> None:
    """Наименования 1С — свободный текст, и запятая в них вероятна.

    При разделителе `;` вопрос не стоял; с запятой некавыченное поле сдвинуло бы все последующие
    колонки строки. Здесь пинится RFC-4180 на нашей стороне: значение с запятой берётся в кавычки, а
    внутренняя кавычка удваивается. **Поведение парсера сервиса на квотированном поле не замерено** —
    это пункт проверки при первом живом прогоне (T058), потому что проявится оно как `row_invalid` или
    `row_count_mismatch` уже на боевых данных.
    """
    text = rows_csv([summary_row(analytic_group_name='Цепи, серебро 925 "Акция"')], "summary")
    line = text.splitlines()[1]
    assert '"Цепи, серебро 925 ""Акция"""' in line
    # Разбор своим же парсером возвращает исходное значение — сдвига колонок нет.
    record = next(iter(csv.DictReader(io.StringIO(text), delimiter=",")))
    assert record["analytic_group_name"] == 'Цепи, серебро 925 "Акция"'
    assert record["mass_g"] == "20.500", "колонки сдвинулись — квотирование не сработало"


def test_a_name_containing_a_newline_does_not_break_the_row_count() -> None:
    """Перевод строки внутри наименования не должен превращать одну строку в две.

    Сервис сверяет `row_count` с числом принятых строк, поэтому «лишняя» строка — прямой `422`.
    """
    rows = [summary_row(analytic_group_name="Цепи\nсеребро")]
    text = rows_csv(rows, "summary")
    assert len(list(csv.DictReader(io.StringIO(text), delimiter=","))) == len(rows)


# --- тело части rows ---------------------------------------------------------------------------


def test_rows_part_is_gzip_and_decompresses_to_the_csv() -> None:
    rows = [summary_row()]
    assert gzip.decompress(rows_csv_gz(rows, "summary")).decode("utf-8") == rows_csv(rows, "summary")


def test_gzip_body_is_byte_stable_for_the_same_capture() -> None:
    """Одинаковый захват — одинаковые байты: иначе «отправили то же самое» нечем проверить.

    Проверяется именно **обнулённая метка времени** в заголовке gzip (байты 4–8), а не равенство двух
    вызовов подряд: вызовы в пределах одной секунды совпадут и с меткой времени, поэтому такое
    сравнение пропустило бы ровно тот дефект, ради которого стоит `mtime=0`.
    """
    rows = [summary_row()]
    body = rows_csv_gz(rows, "summary")
    assert body == rows_csv_gz(rows, "summary")
    assert body[4:8] == b"\x00\x00\x00\x00", "в заголовке gzip осталась метка времени сжатия"


# --- часть meta --------------------------------------------------------------------------------


def test_meta_carries_every_field_the_service_requires() -> None:
    payload = meta_payload(meta_for("summary"))
    assert {"as_of", "grain", "fingerprint", "row_count", "checksums"} <= set(payload)


def test_checksums_are_totals_as_strings_not_per_source_numbers() -> None:
    """Сервис требует итоговый объект и строковые меры: литерал JSON — `float` и теряет точность."""
    checksums = meta_payload(meta_for("summary"))["checksums"]
    # Окно 110 (Э1-Б, F8.4): `mass_fine_g` — третья контрольная сумма, рядом с существующими.
    assert set(checksums) == {"qty_pcs", "mass_g", "mass_fine_g"}
    assert checksums == {"qty_pcs": "11.500", "mass_g": "22.750", "mass_fine_g": "0.000"}
    assert all(isinstance(v, str) for v in checksums.values())


def test_per_source_checksums_survive_in_diagnostics() -> None:
    """Разбивка по источникам не теряется: итог скрывает компенсирующие расхождения."""
    diagnostics = meta_payload(meta_for("summary"))["source_diagnostics"]
    assert set(diagnostics["checksums_by_source"]) == {"ФактПлан", "Остатки"}  # type: ignore[index]


def test_meta_is_json_serialisable_without_ascii_escaping() -> None:
    text = json.dumps(meta_payload(meta_for("detail")), ensure_ascii=False)
    assert "ФактПлан" in text


def test_fingerprint_travels_as_sixty_four_hex_characters() -> None:
    fingerprint = meta_payload(meta_for("summary"))["fingerprint"]
    assert isinstance(fingerprint, str)
    assert len(fingerprint) == 64
    assert all(c in "0123456789abcdef" for c in fingerprint)
