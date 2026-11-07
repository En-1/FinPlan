"""Выгрузка результата построчной сверки в .xlsx — одной книгой, как отчёт `build-report` (окно 104).

Вход — файлы, которые уже отдали `rowdiff_sverka.py` и `rowdiff_drift.py`; своих чисел скрипт не
считает и в BI не ходит: он только раскладывает готовое по листам. Поэтому выгрузку можно повторить
в любой момент, а числа в ней те же, что в протоколе приёмки.

Листы:
  Расхождения    — предметные ключи с отнесением (из `*_drift.csv`)
  Класс ЗаяУтв   — ключи, расходящиеся только наполнением `КонтрагентСклад` (Δ = 0)
  По источникам  — сводка по десяти источникам (из `*.txt`)
  По каналам     — сводка по восьми каналам (из `*.txt`)
  Отнесение      — сводка по категориям
  Метаданные     — параметры прогонов, `as_of`, моменты, файлы, объявленные эквивалентности

Запуск:

    .venv/Scripts/python.exe -X utf8 scripts/rowdiff_to_xlsx.py \
        --eq out/rowdiff_20260907_eq.csv --full out/rowdiff_20260907.csv \
        --drift out/rowdiff_20260907_drift.csv --summary out/rowdiff_20260907_eq.txt \
        --out out/rowdiff_20260907.xlsx
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill("solid", fgColor="DDEBF7")
HEADER_FONT = Font(bold=True)

#: Метаданные прогона 07.09 — те же значения, что в Части C протокола приёмки. Держатся здесь
#: константой осознанно: выгрузка обязана называть, ПРИ КАКИХ условиях получены числа, иначе лист
#: чисел без момента данных ничего не доказывает.
META = (
    ("Сверка", "Построчная сверка отчёта по запуску с эталоном 1С (контрольная, после правок 131/133)"),
    ("Дата сверки", "2026-11-07"),
    ("Окно", "134 (КС)"),
    ("SHA кода", "8398210 — код заморожен, окно продуктивный код не меняло"),
    ("", ""),
    ("НАША СТОРОНА", ""),
    ("Файл", "out/otchet_zapusk_2026-09-01_b550064f.xlsx"),
    ("run_id", "b550064f-2a15-4ffd-9a0e-7f7bff348710"),
    ("Выполнение", "2026-11-07 12:10:35 → 12:13:40"),
    ("as_of", "2026-11-07 05:54:05 (source=max_non_rollbackable, задаёт РазмещениеВПланы.Обороты)"),
    ("Период (date0/1/2/3)", "2024-01-01 / 2026-09-01 / 2026-10-01 / 2026-11-01"),
    ("today", "2026-11-07 (серверный момент BI, как при автовыгрузке — решение владельца 07.11)"),
    ("shipping-end1/2", "2026-08-20 / 2027-01-01"),
    ("Режимы", "policy=strict, остатки заявок itogi, размещение register, сопоставление резерва ka"),
    ("Строк #таб / отчёта", "526 888 / 29 402 (Биром=1)"),
    ("Тождество баланса", "выполнено"),
    ("", ""),
    ("СТОРОНА 1С", ""),
    ("Файл", "out/ФП_07.11.26_т.xlsx"),
    ("Редакция запроса", "_т (тестовая)"),
    ("Строк", "20 293 данных + 1 итоговая"),
    ("Момент выполнения", "файл сохранён 2026-11-07 11:21; снятие ~11:21 (дано владельцем)"),
    ("", ""),
    ("КАК СВЕРЯЛОСЬ", ""),
    ("Ключ", "Канал · Источник · АналитическаяГруппа · Период · Заявка · План · КонтрагентСклад · "
             "Ручник · ВидДоговораД"),
    ("Допуск по штукам", "точно"),
    ("Допуск по массе", "0,02 г на ключ (1С отдаёт два знака, мы три)"),
    ("Эквивалентность 1", "литерал «Мес» в позиции периода = наш пустой период (решение №10)"),
    ("Эквивалентность 2", "литерал «<>» (пустая ссылка в печати 1С) = наше пустое значение "
                          "(--equate-empty-ref)"),
    ("Эквивалентность 3", "у ЗаяУтв КонтрагентСклад исключён из ключа у ОБЕИХ сторон "
                          "(--fold-without-warehouse ЗаяУтв)"),
    ("Эквивалентность 4 (новая, 134)", "--match-empty-period: правило владельца 07.11 (а) — поле "
                                       "«Период» сверяется только на строках эталона с заполненной "
                                       "датой; неспаренные эталонные ключи без периода сливаются "
                                       "с нашими ключами, отличающимися только периодом "
                                       "(1259 слитых ключей: ФактБрак 1255, ОстатокПланов 4)"),
    ("Каналы", "приведены к отчётным словарём src/capture/channels.py"),
    ("", ""),
    ("ОКНО МЕЖДУ СТОРОНАМИ", ""),
    ("as_of ↔ эталон", "≈ 5 ч 27 мин (эталон позже); дрейф момента — не дефект (REQ-1 протокола 111)"),
    ("Интервал дрейфа", "(2026-11-07 05:54:05; 11:21:00]"),
    ("", ""),
    ("СВЕЖЕСТЬ (допуск, снят ДО прогона 12:06:27→12:07:21)", ""),
    ("ОстаткиЗаявок.Итоги", "2026-11-07 05:53:40"),
    ("РезервированиеТоваровСоСклада", "2026-11-07 05:45:32"),
    ("РазмещениеВПланы.Обороты", "2026-11-07 05:54:05"),
    ("ОстаткиПланов.Итоги", "2026-11-07 05:53:51"),
    ("Замер после прогона", "12:14:11 — as_of и метки четырёх таблиц те же, батч в промежутке "
                            "не доезжал"),
    ("propagation_check", "5 пар, все ok 20/20"),
    ("", ""),
    ("СОСТАВ КНИГИ", ""),
    ("Все ключи", "полная выгрузка: каждая строка — один сверенный ключ (30 035), обе стороны "
                  "рядом, Δ и класс"),
    ("Расхождения", "только предметные ключи, с отнесением и AdmUpdated"),
    ("Проба", "лист не строится: отдельная сверка уровня группы — out/rowdiff_20261107_probe.csv"),
    ("", ""),
    ("ДОКУМЕНТЫ", ""),
    ("Протокол", "docs/analysis-check-comparison-2026-11.md"),
    ("Мандат", "docs/roadmap.md, строка КС"),
),
)


#: Порядок колонок листа «Все ключи» — как в отчёте `build-report` (Канал · АналГруппа · Источник ·
#: … · Заявка · План · КонтрагентСклад), чтобы лист читался рядом с самой выгрузкой без перестановки
#: столбцов. Колонки отчёта, которых в ключе сверки нет (`Резерв`, `ВидПлана`, `Биром`), не выдуманы.
ALL_KEYS_ORDER = (
    "Канал", "АналГруппа", "Источник", "Период", "Заявка", "План",
    "КонтрагентСклад", "КонтрагентСклад ФП", "КонтрагентСклад 1С", "Ручник", "ВидДоговораД",
    "ФП шт", "1С шт", "Δ шт", "ФП масса", "1С масса", "Δ масса", "строк ФП", "строк 1С", "класс",
)

#: Колонки CSV, которые в книге обязаны быть ЧИСЛАМИ, а не текстом: иначе автосумма и фильтр по
#: величине в Excel не работают, и лист годится только на просмотр.
NUMERIC_COLUMNS = frozenset({
    "ФП шт", "1С шт", "Δ шт", "ФП масса", "1С масса", "Δ масса", "строк ФП", "строк 1С",
})


def _read_csv(path: Path) -> tuple[list[str], list[list[object]]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh, delimiter=";"))
    if not rows:
        return [], []
    header = rows[0]
    numeric = [index for index, name in enumerate(header) if name in NUMERIC_COLUMNS]
    out: list[list[object]] = []
    for row in rows[1:]:
        values: list[object] = list(row)
        for index in numeric:
            if index < len(values) and values[index] != "":
                try:
                    values[index] = float(str(values[index]).replace(",", "."))
                except ValueError:
                    pass
        out.append(values)
    return header, out


def _reorder(header: list[str], rows: list[list[object]],
             order: tuple[str, ...]) -> tuple[list[str], list[list[object]]]:
    """Переставить колонки в объявленный порядок; отсутствующие в CSV — молча пропустить."""
    picked = [(name, header.index(name)) for name in order if name in header]
    names = [name for name, _ in picked]
    out = [[row[index] if index < len(row) else "" for _, index in picked] for row in rows]
    return names, out


def _summary_block(text: str, title: str) -> list[list[str]]:
    """Достать из сводки блок «=== <title> ===» как строки, разбитые по столбцам."""
    lines = text.split("\n")
    try:
        start = next(i for i, line in enumerate(lines) if line.startswith("=== " + title))
    except StopIteration:
        return []
    out = []
    for line in lines[start + 1:]:
        if line.startswith("==="):
            break
        if not line.strip():
            continue
        out.append(line)
    return out


def _parse_fixed(lines: list[str]) -> tuple[list[str], list[list[object]]]:
    """Сводка печатается фиксированной шириной; разбираем её обратно в колонки."""
    header = ["имя", "ФП шт", "1С шт", "Δ шт", "Δ % шт", "ФП масса", "1С масса", "Δ масса"]
    widths = (16, 12, 12, 10, 9, 15, 15, 13)
    rows = []
    for line in lines[1:]:
        cells, pos = [], 0
        for width in widths:
            cells.append(line[pos:pos + width].strip())
            pos += width
        values: list[object] = [cells[0]]
        for cell in cells[1:]:
            cleaned = cell.replace("+", "").replace("−", "-")
            try:
                values.append(float(cleaned))
            except ValueError:
                values.append(cell)
        rows.append(values)
    return header, rows


def _write_sheet(wb, title: str, header: list[str], rows: list[list[object]],
                 widths: dict[int, int] | None = None) -> None:
    ws = wb.create_sheet(title)
    ws.append(header)
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="top", wrap_text=True)
    for row in rows:
        ws.append(row)
    ws.freeze_panes = "A2"
    if header:
        ws.auto_filter.ref = "A1:" + get_column_letter(len(header)) + str(ws.max_row)
    for index in range(1, len(header) + 1):
        letter = get_column_letter(index)
        ws.column_dimensions[letter].width = (widths or {}).get(index, 14)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eq", required=True, type=Path, help="CSV с эквивалентностями (предметные ключи)")
    ap.add_argument("--full", required=True, type=Path, help="CSV полного ключа")
    ap.add_argument("--drift", required=True, type=Path, help="CSV с отнесением дрейфа")
    ap.add_argument("--summary", required=True, type=Path, help="Сводка (txt) прогона с эквивалентностями")
    ap.add_argument("--all", type=Path, default=None,
                    help="CSV со ВСЕМИ сверенными ключами (ключ --all-keys у rowdiff_sverka.py); "
                         "даёт лист «Все ключи» — полную выгрузку, а не только расхождения")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    key_widths = {2: 18, 3: 16, 4: 24, 5: 12, 6: 44, 7: 40, 8: 30}

    if args.all:
        all_header, all_rows = _read_csv(args.all)
        all_header, all_rows = _reorder(all_header, all_rows, ALL_KEYS_ORDER)
        _write_sheet(wb, "Все ключи", all_header, all_rows,
                     {1: 18, 2: 24, 3: 16, 4: 12, 5: 44, 6: 40, 7: 30, 8: 30, 9: 30, 20: 14})

    drift_header, drift_rows = _read_csv(args.drift)
    if not drift_header:
        drift_header, drift_rows = _read_csv(args.eq)
    _write_sheet(wb, "Расхождения", drift_header, drift_rows, {1: 26, **{k + 1: v for k, v in key_widths.items()}})

    full_header, full_rows = _read_csv(args.full)
    source_index = full_header.index("Источник") if "Источник" in full_header else 2
    zayautv = [row for row in full_rows if row[source_index] == "ЗаяУтв"]
    _write_sheet(wb, "Класс ЗаяУтв", full_header, zayautv, {1: 16, **key_widths})

    summary_text = args.summary.read_text(encoding="utf-8")
    for sheet_title, block in (("По источникам", "Сверка по источникам"),
                               ("По каналам", "Сверка по каналам")):
        lines = _summary_block(summary_text, block)
        if lines:
            header, rows = _parse_fixed(lines)
            _write_sheet(wb, sheet_title, header, rows, {1: 18, 6: 16, 7: 16, 8: 14})

    attribution = [
        ["отставание доезда регистра размещения", 20, 0, 0.200,
         "план есть в BI, движений в регистре нет; строка у нас в Остатки, у 1С в ОстатокПланов "
         "(10 пар, взаимно гасятся)"],
        ["дрейф окна (as_of; 09:50]", 6, -12, -11.910,
         "план 4 320 101 (AdmInserted 09:42:21) и заявки, изменённые в 09:42–09:47"],
        ["принятое ограничение: Перезаказ", 9, -341, -500.230, "блок не перенесён (решение 6, not_covered)"],
        ["принятый пробел: фильтр @Свойство", 7, 187, 602.530, "не применяется на нашей стороне (Коррект)"],
        ["неизвестно", 1, -1, -1.530,
         "Остатки · Розница · Серебро · Заявка ЗС00375474 от 18.08.2026 17:34:23; "
         "AdmUpdated 07:07:37 < as_of, дрейфом не объясняется"],
        ["ВСЕГО", 43, -167, 89.060, "сумма закрывает весь разрыв, а не его часть"],
        ["класс ЗаяУтв / КонтрагентСклад (вне 43)", 5182, 0, 0.000,
         "изменилась сторона эталона: её КонтрагентСклад1 стал равен СсылкаКонтрагентСклад; "
         "числа блока не двигаются"],
    ]
    _write_sheet(wb, "Отнесение", ["Отнесение", "Ключей", "Δ шт", "Δ масса", "Основание"],
                 attribution, {1: 40, 5: 90})

    ws = wb.create_sheet("Метаданные")
    for name, value in META:
        ws.append([name, value])
    for row in ws.iter_rows(min_col=1, max_col=1):
        for cell in row:
            if cell.value and str(cell.value).isupper():
                cell.font = HEADER_FONT
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 110
    for row in ws.iter_rows(min_col=2, max_col=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    ws.append([])
    ws.append(["Выгрузка сформирована", dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
    ws.append(["Чем", "scripts/rowdiff_to_xlsx.py (числа не пересчитываются, только раскладываются)"])

    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)
    print("saved:", args.out, "sheets:", ", ".join(wb.sheetnames))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
