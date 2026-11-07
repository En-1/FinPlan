"""Сверка пробы: эталон 1С против BI (ad hoc, окно 134, решение владельца 07.11).

Правило владельца 07.11 (б): колонка «Проба» эталона СВЕРЯЕТСЯ. Наш отчёт (`build-report`, лист
«Запуск») пробы не выводит, поэтому наша сторона подтягивается из BI тем же путём, что и
продуктивный код (`src/extract/nomenclature.py`, запрос NOMENCLATURE_FINENESS_QUERY):
`Справочники.Номенклатура.ОсновнаяПроба → Справочники.КлассификаторПроб.Наименование`.

Ограничение, объявленное сразу: строка эталона НЕ содержит номенклатуру (только аналитическую
группу), поэтому сверка идёт на уровне АНАЛИТИЧЕСКОЙ ГРУППЫ: эталонное множество проб группы
против множества проб номенклатуры этой группы в BI. Совпадением считается непустое пересечение
множеств; группы, которых нет в BI-справочнике, или эталонные пробы вне BI-множества — расходятся.

Запуск:

    .venv/Scripts/python.exe -X utf8 scripts/rowdiff_probe.py \
        --etalon out/ФП_07.11.26_т.xlsx \
        --out out/rowdiff_20261107_probe.csv --summary out/rowdiff_20261107_probe.txt
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config.settings import load_mssql_settings, load_retry_settings  # noqa: E402
from src.db.connection import fetch_all, get_connection  # noqa: E402

ETALON_SHEET = "TDSheet"
#: Колонки эталона: группа, проба, Биром.
ETALON_GROUP_COL = "НоменклатураНоменклатурнаяГруппаАналитическаяГруппа"
ETALON_PROBE_COL = "Проба"
ETALON_BIROM_COL = "Биром"

#: BI: проба номенклатуры по аналитической группе. Тот же JOIN, что в продуктивном
#: NOMENCLATURE_EXT_QUERY (группа) + NOMENCLATURE_FINENESS_QUERY (проба); фильтр ПометкаУдаления
#: классификатора — как в продуктивном коде. Read-only.
BI_QUERY = """
SELECT ag.Наименование AS group_name,
       kp.Наименование AS probe_name,
       COUNT(n.Ссылка) AS n_cnt
FROM bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] AS n
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] AS ng
    ON ng.Ссылка = n.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.АналитическиеГруппы] AS ag
    ON ag.Ссылка = ng.АналитическаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.КлассификаторПроб] AS kp
    ON kp.Ссылка = n.ОсновнаяПроба AND kp.ПометкаУдаления = 0x00
GROUP BY ag.Наименование, kp.Наименование
"""


def _norm_probe(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _load_etalon(path: Path) -> dict[str, Counter]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[ETALON_SHEET]
    rows = ws.iter_rows(values_only=True)
    header = [None if c is None else str(c).strip() for c in next(rows)]
    gi, pi, bi = (header.index(ETALON_GROUP_COL), header.index(ETALON_PROBE_COL),
                  header.index(ETALON_BIROM_COL))
    groups: dict[str, Counter] = defaultdict(Counter)
    stat = {"строк": 0, "проба пуста": 0}
    for row in rows:
        if all(cell is None for cell in row):
            continue
        # Итоговая строка выгрузки 1С: без канала и источника (тот же фильтр, что rowdiff_sverka).
        if row[header.index("Поле2")] in (None, "") or row[header.index("Поле1")] in (None, ""):
            continue
        if int(row[bi] or 0) != 1:
            continue
        stat["строк"] += 1
        group = _norm_probe(row[gi])
        probe = _norm_probe(row[pi])
        if probe == "":
            stat["проба пуста"] += 1
            groups[group][""] += 1
        else:
            groups[group][probe] += 1
    wb.close()
    return groups, stat


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--etalon", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--summary", required=True, type=Path)
    args = ap.parse_args()

    etalon, et_stat = _load_etalon(args.etalon)

    bi: dict[str, Counter] = defaultdict(Counter)
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        for group_name, probe_name, n_cnt in fetch_all(conn, BI_QUERY):
            bi[_norm_probe(group_name)][_norm_probe(probe_name)] = n_cnt

    args.out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "=== Сверка пробы (уровень аналитической группы) ===",
        "эталон        : " + str(args.etalon),
        "строк эталона (Биром=1): {0}, из них с пустой пробой: {1}".format(
            et_stat["строк"], et_stat["проба пуста"]),
        "наша сторона  : BI, Справочники.Номенклатура.ОсновнаяПроба -> КлассификаторПроб.Наименование",
        "групп в эталоне: {0}, групп в BI: {1}".format(len(etalon), len(bi)),
        "",
    ]
    verdicts: Counter = Counter()
    with args.out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["группа", "пробы эталона (шт строк)", "пробы BI (шт номенклатуры)",
                    "пересечение", "вердикт"])
        for group in sorted(set(etalon) | set(bi)):
            e_probes = etalon.get(group, Counter())
            b_probes = bi.get(group, Counter())
            inter = sorted(set(e_probes) & set(b_probes) - {""})
            e_nonempty = set(e_probes) - {""}
            if group not in etalon:
                verdict = "только в BI (эталон группу не содержит)"
            elif group not in bi:
                verdict = "группы нет в BI"
            elif not e_nonempty:
                verdict = "в эталоне все пробы пусты"
            elif inter:
                verdict = "сошлось (пересечение непусто)"
            else:
                verdict = "РАСХОДИТСЯ (пробы эталона вне BI-множества)"
            verdicts[verdict] += 1
            w.writerow([
                group,
                "; ".join(f"{p}:{c}" for p, c in sorted(e_probes.items())),
                "; ".join(f"{p}:{c}" for p, c in sorted(b_probes.items())),
                "; ".join(inter),
                verdict,
            ])
    lines.append("=== Вердикты по группам ===")
    for v, c in sorted(verdicts.items()):
        lines.append("{0:<48} {1}".format(v, c))
    args.summary.write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
