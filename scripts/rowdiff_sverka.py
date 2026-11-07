"""Построчная сверка отчёта по запуску с эталоном 1С (ad hoc, окно 104).

Зачем файл в репозитории. Сверка 03.09 собиралась разово, и повторить её оказалось нельзя: ключ,
допуск массы и эквивалентность литерала «Мес» существовали только прозой в протоколе приёмки.
Продуктизация как команды CLI в задачу не входит (решение владельца 07.09) — но прогон обязан
воспроизводиться на тех же входах, поэтому логика лежит здесь, а не в истории чата.

Что делает: сворачивает обе стороны по самой мелкой ОБЩЕЙ гранулярности, сравнивает штуки точно и
массу с допуском, пишет CSV со всеми расходящимися ключами и сводку по источникам и каналам.

Запуск (валидация на паре 03.09 — обязана дать 34952 / 34537 / 415):

    .venv/Scripts/python.exe -X utf8 scripts/rowdiff_sverka.py \
        --ours out/otchet_zapusk_2026-06-01_f2fa529f.xlsx \
        --etalon out/ФП_03.09.26_v2.xlsx \
        --out out/rowdiff_check.csv --summary out/rowdiff_check.txt

Печать русского текста в консоль cp1251 падает, поэтому сводка пишется в файл (--summary), а не в
stdout.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.capture.channels import to_report  # noqa: E402

#: Допуск по массе на ключ, г. 1С отдаёт два знака, мы три — различие округления расхождением не является.
MASS_TOLERANCE_G = 0.02

#: Литерал, который 1С пишет в позицию периода у блоков без периода (принятое решение №10).
#: Приравнен к нашему пустому периоду: иначе сверка показала бы 100 % расхождение по имени столбца.
PERIOD_LITERAL_MONTH = "Мес"

#: Ключ строки — самая мелкая ОБЩАЯ гранулярность сторон. У 1С есть ещё `Поле3` и `СкладОтправитель`,
#: у нас их в выводе нет, поэтому в ключ они не входят и обе стороны по ключу сворачиваются.
KEY_FIELDS = (
    "Канал", "Источник", "АналГруппа", "Период",
    "Заявка", "План", "КонтрагентСклад", "Ручник", "ВидДоговораД",
)

#: Наша сторона: лист и колонки отчёта `build-report`.
OURS_SHEET = "Запуск"
OURS_MAP = {
    "Канал": "Канал", "Источник": "Источник", "АналГруппа": "АналитическаяГруппа",
    "Период": "Период", "Заявка": "Заявка", "План": "План",
    "КонтрагентСклад": "КонтрагентСклад", "Ручник": "Ручник", "ВидДоговораД": "ВидДоговораД",
}
OURS_QTY, OURS_MASS, OURS_BIROM = "КоличествоШт", "МассаКоличество", "Биром"

#: Сторона 1С: лист и колонки выгрузки `ВыборкаЭталон.sel`.
ETALON_SHEET = "TDSheet"
ETALON_MAP = {
    "Канал": "Поле2", "Источник": "Поле1",
    "АналГруппа": "НоменклатураНоменклатурнаяГруппаАналитическаяГруппа",
    "Период": "Период", "Заявка": "Зая", "План": "План",
    "КонтрагентСклад": "КонтрагентСклад1", "Ручник": "Ручник",
    "ВидДоговораД": "СсылкаДоговорКонтрагентаВидДоговора",
}
ETALON_QTY, ETALON_MASS, ETALON_BIROM = "КоличествоШт", "Количество", "Биром"


#: Значения, считающиеся пустыми в поле ключа. Литерал `<>` (так 1С печатает пустую ссылку)
#: добавляется флагом `--equate-empty-ref`: он выключен по умолчанию, чтобы прогон на паре 03.09
#: воспроизводил Часть B протокола дословно (415 расхождений), а не «улучшенный» результат.
_EMPTY_TOKENS = {"", "0", "None"}
EMPTY_REF_LITERAL = "<>"


def _norm_text(value: object) -> str:
    """Текстовое поле ключа. Пусто на любой стороне — пустая строка, а не None/0/'0'."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return "" if text in _EMPTY_TOKENS else text


def _norm_period(value: object) -> str:
    """Период → ISO-дата или пусто. Литерал «Мес» и пустое значение эквивалентны (решение №10)."""
    if value is None:
        return ""
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    text = str(value).strip()
    if text == "" or text == PERIOD_LITERAL_MONTH:
        return ""
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return dt.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("не разобран период: " + repr(text))


def _num(value: object) -> float:
    if value is None or value == "":
        return 0.0
    if isinstance(value, str):
        value = value.replace("\xa0", "").replace(" ", "").replace(",", ".")
    return float(value)


def _load(path: Path, sheet: str, mapping: dict, qty_col: str, mass_col: str,
          birom_col: str, side: str, fold_without_warehouse: frozenset = frozenset()):
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet]
    rows = ws.iter_rows(values_only=True)
    header = [None if c is None else str(c).strip() for c in next(rows)]
    needed = set(mapping.values()) | {qty_col, mass_col, birom_col}
    idx = {name: header.index(name) for name in needed}

    # [штуки, масса, строк, фактические значения КонтрагентСклад]. Четвёртый элемент нужен только
    # для полной выгрузки: при --fold-without-warehouse значение уходит из ключа, но не из данных,
    # и в выгрузке обе стороны должны показывать своё фактическое наполнение колонки.
    folded = defaultdict(lambda: [0.0, 0.0, 0, set()])
    stats = {"строк в файле": 0, "строк Биром=1": 0, "отброшено итоговых": 0, "каналы": set()}
    for row in rows:
        if all(cell is None for cell in row):
            continue
        stats["строк в файле"] += 1
        channel_raw = row[idx[mapping["Канал"]]]
        source_raw = row[idx[mapping["Источник"]]]
        # Итоговая строка выгрузки 1С: без канала и без источника, но с числами.
        if channel_raw in (None, "") or source_raw in (None, ""):
            stats["отброшено итоговых"] += 1
            continue
        if int(_num(row[idx[birom_col]])) != 1:
            continue
        stats["строк Биром=1"] += 1
        channel = str(channel_raw).strip()
        stats["каналы"].add(channel)
        if side == "1С":
            channel = to_report(channel)
        source = _norm_text(source_raw)
        # Источник из --fold-without-warehouse: `КонтрагентСклад` исключён из ключа СИММЕТРИЧНО,
        # у обеих сторон и независимо от значения. Нужно, когда стороны наполняют колонку по-разному
        # (07.09: у `ЗаяУтв` эталон стал писать в неё `СсылкаКонтрагентСклад`, у нас она пуста, а
        # штуки и масса совпадают). Свёртка без неё честнее подгонки: она объявлена и обратима.
        warehouse = "" if source in fold_without_warehouse else _norm_text(
            row[idx[mapping["КонтрагентСклад"]]]
        )
        key = (
            channel,
            source,
            _norm_text(row[idx[mapping["АналГруппа"]]]),
            _norm_period(row[idx[mapping["Период"]]]),
            _norm_text(row[idx[mapping["Заявка"]]]),
            _norm_text(row[idx[mapping["План"]]]),
            warehouse,
            _norm_text(row[idx[mapping["Ручник"]]]),
            _norm_text(row[idx[mapping["ВидДоговораД"]]]),
        )
        acc = folded[key]
        acc[0] += _num(row[idx[qty_col]])
        acc[1] += _num(row[idx[mass_col]])
        acc[2] += 1
        acc[3].add(_norm_text(row[idx[mapping["КонтрагентСклад"]]]))
    wb.close()
    stats["каналы"] = sorted(stats["каналы"])
    stats["ключей"] = len(folded)
    return folded, stats


def _classify(ours, theirs) -> str:
    if theirs is None:
        return "только у нас"
    if ours is None:
        return "только в 1С"
    if int(round(ours[0])) != int(round(theirs[0])):
        return "расходится"
    if abs(ours[1] - theirs[1]) > MASS_TOLERANCE_G:
        return "только масса"
    return "сошлось"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ours", required=True, type=Path)
    ap.add_argument("--etalon", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path, help="CSV с расходящимися ключами")
    ap.add_argument("--summary", required=True, type=Path, help="Сводка (текст)")
    ap.add_argument("--fold-without-warehouse", default="",
                    help="Источники (через запятую), у которых `КонтрагентСклад` исключается из "
                         "ключа у ОБЕИХ сторон — объявленная эквивалентность, а не подгонка")
    ap.add_argument("--all-keys", type=Path, default=None,
                    help="CSV со ВСЕМИ сверенными ключами, а не только расходящимися: обе стороны "
                         "рядом, Δ и класс на каждой строке")
    ap.add_argument("--equate-empty-ref", action="store_true",
                    help="Считать литерал `<>` (пустая ссылка в печати 1С) равным нашему пустому "
                         "значению. Выключено по умолчанию: с ним прогон на паре 03.09 даёт 411 "
                         "расхождений вместо 415 из Части B, то есть теряет свойство дословного "
                         "воспроизведения прежней сверки")
    ap.add_argument("--match-empty-period", action="store_true",
                    help="Правило владельца 07.11 (а), окно 134: поле `Период` сверяется ТОЛЬКО "
                         "на строках эталона с заполненной датой. Неспаренный эталонный ключ с "
                         "пустым периодом (пусто или литерал «Мес») сливается со всеми нашими "
                         "неспаренными ключами, отличающимися от него ТОЛЬКО периодом, — наши "
                         "значения суммируются, строки из сверки не выбрасываются. Выключено по "
                         "умолчанию: без флага прогон воспроизводит прежний режим дословно")
    args = ap.parse_args()

    if args.equate_empty_ref:
        _EMPTY_TOKENS.add(EMPTY_REF_LITERAL)
    fold = frozenset(x.strip() for x in args.fold_without_warehouse.split(",") if x.strip())
    ours, ours_stats = _load(args.ours, OURS_SHEET, OURS_MAP, OURS_QTY, OURS_MASS, OURS_BIROM,
                             "ФП", fold)
    theirs, theirs_stats = _load(
        args.etalon, ETALON_SHEET, ETALON_MAP, ETALON_QTY, ETALON_MASS, ETALON_BIROM, "1С", fold
    )


    # Правило владельца 07.11 (а), окно 134: фаза-2 матчинг по периоду. Индекс 3 ключа — период
    # (`KEY_FIELDS`). Эталонные ключи с пустым периодом, неспаренные точным ключом, принимают
    # наши неспаренные ключи, отличающиеся ТОЛЬКО периодом; шт/масса/строки суммируются, строки
    # из сверки не выбрасываются. Объявлено флагом --match-empty-period, off по умолчанию.
    phase2_targets = phase2_merged = 0
    if args.match_empty_period:
        for tk in [k for k in theirs if k not in ours and k[3] == ""]:
            candidates = [k for k in ours if k not in theirs
                          and k[:3] == tk[:3] and k[4:] == tk[4:]]
            if not candidates:
                continue
            acc = ours[tk]  # наша сторона под ключом эталона: создаётся суммой кандидатов
            for ok in candidates:
                src_acc = ours.pop(ok)
                acc[0] += src_acc[0]
                acc[1] += src_acc[1]
                acc[2] += src_acc[2]
                acc[3] |= src_acc[3]
                phase2_merged += 1
            phase2_targets += 1

    all_keys = sorted(set(ours) | set(theirs))
    counts = defaultdict(int)
    by_source = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    by_channel = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    diff_rows = []
    for key in all_keys:
        a, b = ours.get(key), theirs.get(key)
        cls = _classify(a, b)
        counts[cls] += 1
        oq, om = (a[0], a[1]) if a else (0.0, 0.0)
        tq, tm = (b[0], b[1]) if b else (0.0, 0.0)
        for bucket, name in ((by_source, key[1]), (by_channel, key[0])):
            acc = bucket[name]
            acc[0] += oq
            acc[1] += tq
            acc[2] += om
            acc[3] += tm
        if cls != "сошлось":
            diff_rows.append((cls, key, a, b))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["класс"] + list(KEY_FIELDS) + ["ФП шт", "1С шт", "Δ шт",
                                                   "ФП масса", "1С масса", "Δ масса",
                                                   "строк ФП", "строк 1С"])
        for cls, key, a, b in diff_rows:
            oq = "" if a is None else int(round(a[0]))
            tq = "" if b is None else int(round(b[0]))
            om = "" if a is None else format(a[1], ".3f")
            tm = "" if b is None else format(b[1], ".3f")
            dq = (a[0] if a else 0.0) - (b[0] if b else 0.0)
            dm = (a[1] if a else 0.0) - (b[1] if b else 0.0)
            w.writerow([cls] + list(key) + [oq, tq, int(round(dq)), om, tm, format(dm, ".3f"),
                                            "" if a is None else a[2],
                                            "" if b is None else b[2]])

    if args.all_keys:
        args.all_keys.parent.mkdir(parents=True, exist_ok=True)
        with args.all_keys.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(
                ["класс"] + list(KEY_FIELDS)
                + ["КонтрагентСклад ФП", "КонтрагентСклад 1С",
                   "ФП шт", "1С шт", "Δ шт", "ФП масса", "1С масса", "Δ масса",
                   "строк ФП", "строк 1С"]
            )
            for key in all_keys:
                a, b = ours.get(key), theirs.get(key)
                cls = _classify(a, b)
                dq = (a[0] if a else 0.0) - (b[0] if b else 0.0)
                dm = (a[1] if a else 0.0) - (b[1] if b else 0.0)
                w.writerow(
                    [cls] + list(key)
                    + ["" if a is None else " | ".join(sorted(v for v in a[3] if v)),
                       "" if b is None else " | ".join(sorted(v for v in b[3] if v)),
                       "" if a is None else int(round(a[0])),
                       "" if b is None else int(round(b[0])),
                       int(round(dq)),
                       "" if a is None else format(a[1], ".3f"),
                       "" if b is None else format(b[1], ".3f"),
                       format(dm, ".3f"),
                       "" if a is None else a[2],
                       "" if b is None else b[2]]
                )

    lines = []
    lines.append("=== Входы ===")
    lines.append("наша сторона : " + str(args.ours))
    lines.append("сторона 1С   : " + str(args.etalon))
    lines.append("литерал `<>` = пусто: " + ("да" if args.equate_empty_ref else "нет"))
    lines.append("ключ без КонтрагентСклад у источников: "
                 + (", ".join(sorted(fold)) if fold else "— (полный ключ)"))
    for name, st in (("ФП", ours_stats), ("1С", theirs_stats)):
        lines.append(
            "{0}: строк в файле {1}, Биром=1 {2}, итоговых отброшено {3}, ключей после свёртки {4}"
            .format(name, st["строк в файле"], st["строк Биром=1"],
                    st["отброшено итоговых"], st["ключей"])
        )
        lines.append(name + ": каналы = " + ", ".join(st["каналы"]))
    lines.append("")
    lines.append("=== Результат сверки ===")
    if args.match_empty_period:
        lines.append("фаза-2 (правило 07.11 (а)): слито наших ключей {0} в {1} эталонных "
                     "ключей без периода".format(phase2_merged, phase2_targets))
    lines.append("ключей у нас / у 1С       : {0} / {1}".format(ours_stats["ключей"],
                                                                theirs_stats["ключей"]))
    lines.append("сверено (объединение)     : {0}".format(len(all_keys)))
    lines.append("сошлось точно             : {0} ({1:.1f} %)".format(
        counts["сошлось"], 100.0 * counts["сошлось"] / max(len(all_keys), 1)))
    lines.append("расходится всего          : {0}".format(len(diff_rows)))
    lines.append("  по штукам               : {0}".format(counts["расходится"]))
    lines.append("  только по массе (>{0} г) : {1}".format(MASS_TOLERANCE_G, counts["только масса"]))
    lines.append("  только у нас            : {0}".format(counts["только у нас"]))
    lines.append("  только в 1С             : {0}".format(counts["только в 1С"]))
    lines.append("")
    for title, bucket in (("=== Сверка по источникам ===", by_source),
                          ("=== Сверка по каналам ===", by_channel)):
        lines.append(title)
        lines.append("{0:<16}{1:>12}{2:>12}{3:>10}{4:>9}{5:>15}{6:>15}{7:>13}".format(
            "имя", "ФП шт", "1С шт", "Δ шт", "Δ % шт", "ФП масса", "1С масса", "Δ масса"))
        oq_all = tq_all = om_all = tm_all = 0.0
        for name in sorted(bucket):
            oq, tq, om, tm = bucket[name]
            oq_all, tq_all = oq_all + oq, tq_all + tq
            om_all, tm_all = om_all + om, tm_all + tm
            pct = format(100.0 * (oq - tq) / tq, "+.2f") if tq else "—"
            lines.append("{0:<16}{1:>12.0f}{2:>12.0f}{3:>+10.0f}{4:>9}{5:>15.3f}{6:>15.3f}{7:>+13.3f}"
                         .format(name, oq, tq, oq - tq, pct, om, tm, om - tm))
        pct = format(100.0 * (oq_all - tq_all) / tq_all, "+.2f") if tq_all else "—"
        lines.append("{0:<16}{1:>12.0f}{2:>12.0f}{3:>+10.0f}{4:>9}{5:>15.3f}{6:>15.3f}{7:>+13.3f}"
                     .format("ИТОГО", oq_all, tq_all, oq_all - tq_all, pct,
                             om_all, tm_all, om_all - tm_all))
        lines.append("")
    args.summary.write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
