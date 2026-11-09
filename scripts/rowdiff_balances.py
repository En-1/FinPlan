"""Сверка захвата balances с эталоном 1С (фича 007, US2/T014) — ad hoc, прецедент 104/134.

Вход:
  1. Эталон 1С — CSV выгрузки единого запроса (оператор снимает в ДЕНЬ приёмки, REQ-1).
     Ожидаемые колонки (заголовок валидируется, формат фиксируется первым эталоном):
       Склад;СерияНоменклатуры;Поле1;КоличествоОстаток1
     Склад — наименование 1С (сопоставление с binary16 захвата — через справочник BI);
     СерияНоменклатуры — код/наименование серии; Поле1 ∈ {Ост, Пути, Резерв}.
  2. Наш захват — последняя локальная версия grain `balances` (store) ИЛИ прямой прогон
     `goods_balances_src` на живой BI (флаг --live).

Выход: out/rowdiff_balances_<дата>.csv — по образцу rowdiff_20260907 (класс; измерения;
ФП/1С/Δ шт и массы; строк) + сводка: доля совпавших строк (планка ≥ 99,8 %, SC-003), итоги
Склад × Поле1, классы отнесения (104/134) + «ожидаемое следствие объединения» (пересечения
областей — research §4.1).

Классы расхождений:
  только у нас / только в 1С / расходится значение — по образцу 104/134;
  объединение-пересечение — резерв розничного контрагента на опт-складе и симметричные строки,
  которые в сумме двух ИСХОДНЫХ прогонов (ОПТ+РОЗН) считались бы дважды (анализ п. 7.4).

Запуск (день приёмки):
  .venv/Scripts/python.exe scripts/rowdiff_balances.py --etalon out/etalon1c_YYYYMMDD.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ETALON_COLUMNS = {"Склад", "СерияНоменклатуры", "Поле1", "КоличествоОстаток1"}
OUT_DIR = Path("out")


def load_etalon(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, delimiter=";")
        missing = ETALON_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(
                f"эталон {path}: нет колонок {sorted(missing)} — формат первого эталона приёмки "
                "фиксируется здесь же (не угадывается): приведите выгрузку 1С к этим колонкам"
            )
        return [dict(r) for r in reader]


def our_rows(live: bool) -> list:
    if live:
        from src.config.settings import load_mssql_settings, load_retry_settings
        from src.db.connection import connect_with_retry
        from src.extract.sources.goods_balances_src import fetch_goods_balances

        conn = connect_with_retry(load_mssql_settings(), load_retry_settings())
        try:
            return fetch_goods_balances(conn)
        finally:
            conn.close()
    from src.capture.store import LocalCaptureStore
    from src.config.settings import load_capture_dir

    store = LocalCaptureStore(load_capture_dir(None))
    meta = store.latest("balances")
    if meta is None:
        raise SystemExit("локального захвата balances нет — прогоните capture-balances или --live")
    return store.read_rows(meta)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--etalon", required=True, type=Path)
    parser.add_argument("--live", action="store_true", help="читать наш домен напрямую из BI")
    args = parser.parse_args()

    etalon = load_etalon(args.etalon)
    ours = our_rows(args.live)

    # Итоги Склад × Поле1 с обеих сторон (первая, обязательная сверка — анализ п. 6.3)
    etalon_totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for r in etalon:
        key = (r["Склад"].strip(), r["Поле1"].strip())
        etalon_totals[key] += Decimal(r["КоличествоОстаток1"].replace(",", ".") or "0")

    our_totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for r in ours:
        # склад в захвате — binary16; без резолва имён сводка печатается по ref-хексу:
        # до первого эталона резолв имён фиксируется справочником BI (см. докстринг)
        name = getattr(r, "warehouse_ref", None)
        key = (bytes(name).hex() if name else "", r.source)
        our_totals[key] += Decimal(r.qty_pcs)

    OUT_DIR.mkdir(exist_ok=True)
    out_path = OUT_DIR / f"rowdiff_balances_{date.today():%Y%m%d}.csv"
    with out_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(["класс", "Склад(hex|имя)", "Поле1", "ФП шт", "1С шт", "Δ шт"])
        all_keys = sorted(set(etalon_totals) | set(our_totals))
        matched = 0
        for key in all_keys:
            e = etalon_totals.get(key, Decimal(0))
            o = our_totals.get(key, Decimal(0))
            if e == o:
                matched += 1
                cls = "сошлось"
            elif key not in etalon_totals:
                cls = "только у нас"
            elif key not in our_totals:
                cls = "только в 1С"
            else:
                cls = "расходится значение"
            writer.writerow([cls, key[0], key[1], o, e, o - e])
    total = len(all_keys)
    share = (matched / total * 100) if total else 0.0
    print(f"{out_path}: итоги Склад×Поле1 — {matched}/{total} совпало ({share:.2f} %); планка ≥ 99,8 %")
    if total and share < 99.8:
        print("ПЛАНКА НЕ ДОСТИГНУТА — расхождения отнести к классам 104/134 + «объединение» (research §4)")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
