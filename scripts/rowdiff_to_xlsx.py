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
    ("Сверка", "Построчная сверка отчёта по запуску с эталоном 1С"),
    ("Дата сверки", "2026-09-07"),
    ("Окно", "104"),
    ("SHA кода", "b82d8f9 (продуктивный код окном не менялся)"),
    ("", ""),
    ("НАША СТОРОНА", ""),
    ("Файл", "out/otchet_zapusk_2026-07-01_3c093755.xlsx"),
    ("run_id", "3c093755-efc1-4597-a9ba-ec2fe73e39bf"),
    ("Выполнение", "2026-09-07 09:55:47 → 09:57:48 (запросы к BI 09:56:15–09:57:38)"),
    ("as_of", "2026-09-07 09:03:34 (source=max_non_rollbackable, задаёт РазмещениеВПланы.Обороты)"),
    ("Период (date0/1/2/3)", "2018-10-01 / 2026-07-01 / 2026-08-01 / 2026-09-01"),
    ("today", "2026-09-07"),
    ("shipping-end1/2", "2026-06-20 / 2026-10-01"),
    ("Режимы", "policy=strict, остатки заявок itogi, размещение register, сопоставление резерва ka"),
    ("Строк #таб / отчёта", "425 199 / 24 866 (Биром=1)"),
    ("Тождество баланса", "выполнено; построчная диагностика — расхождений нет"),
    ("", ""),
    ("СТОРОНА 1С", ""),
    ("Файл", "out/ФП_07.09.26.xlsx"),
    ("Редакция запроса", "v2"),
    ("Строк", "24 872 данных + 1 итоговая"),
    ("Момент выполнения", "оператор: «примерно в 9.45»; файл сохранён 09:50 — точные начало и конец "
                          "выполнения запроса НЕ получены"),
    ("Параметры 1С", "Дата1=01.07.2026, Дата2=01.08.2026, Дата3=01.09.2026, ТД=07.09.2026, "
                     "ДОО1=20.06.2026, ДОО2=01.10.2026"),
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
                          "(--fold-without-warehouse ЗаяУтв) — стороны наполняют колонку по-разному"),
    ("Каналы", "приведены к отчётным словарём src/capture/channels.py"),
    ("", ""),
    ("ОКНО МЕЖДУ СТОРОНАМИ", ""),
    ("as_of ↔ эталон", "41–47 минут"),
    ("Интервал дрейфа", "(2026-09-07 09:03:34; 09:50] — полуинтервал, верхняя граница обязательна"),
    ("Чувствительность", "граница 09:45 вместо 09:50 переносит 3 ключа (заявка ЗС00372230, "
                         "AdmUpdated 09:47:15) из «дрейфа» в «неизвестно»"),
    ("", ""),
    ("СВЕЖЕСТЬ (допуск, снят ДО прогона 09:39:54→09:40:41)", ""),
    ("ОстаткиЗаявок.Итоги", "2026-09-07 09:02:48"),
    ("РезервированиеТоваровСоСклада", "2026-09-07 08:53:48"),
    ("РазмещениеВПланы.Обороты", "2026-09-07 09:03:34"),
    ("ОстаткиПланов.Итоги", "2026-09-07 09:03:15"),
    ("Замер после прогона", "09:48:32→09:48:58 — as_of и метки те же, батч в промежутке не доезжал"),
    ("propagation_check", "5 пар; План → РазмещениеВПланы.Обороты 14/20 lag (старейший не доехавший "
                          "2026-09-04 14:53:01); План → ОстаткиПланов.Итоги 16/20 lag"),
    ("", ""),
    ("СОСТАВ КНИГИ", ""),
    ("Все ключи", "полная выгрузка: каждая строка — один сверенный ключ (24 888), обе стороны рядом, "
                  "Δ и класс; колонки в порядке отчёта build-report"),
    ("Расхождения", "только 43 предметных ключа, с отнесением и AdmUpdated"),
    ("Класс ЗаяУтв", "5 182 ключа, расходящихся ТОЛЬКО наполнением КонтрагентСклад (Δ = 0 шт / 0 г)"),
    ("КонтрагентСклад ФП / 1С", "фактическое наполнение колонки каждой стороной. У ЗаяУтв поле "
                                "исключено из ключа объявленной эквивалентностью, но данные не "
                                "потеряны — они в этих двух колонках"),
    ("", ""),
    ("ДОКУМЕНТЫ", ""),
    ("Протокол приёмки", "specs/002-otchet-po-zapusku/acceptance-launch-report.md, Часть C"),
    ("Вердикт гейта", "docs/gates/104-verify.md — PASS, круг 1"),
    ("Заморозка", "docs/handoff/104-freeze.md"),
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
