"""Отнесение расхождений сверки: дрейф окна проверяется по факту, а не по подозрению (окно 104).

Читает CSV, который отдал `scripts/rowdiff_sverka.py`, и для каждой расходящейся строки поднимает в BI
`AdmUpdated` её заявки (или корректировки заявки) и её плана.

**Дрейфом окна считается только попадание в интервал `(as_of; конец выполнения эталона]`.** Верхняя
граница обязательна: правка документа уже ПОСЛЕ выгрузки эталона объяснить расхождение с ним не может,
а без границы доля «дрейфа» растёт сама собой — `AdmUpdated` в живой BI продолжает двигаться, и
расхождение, вызванное правкой после отсечки, приписывалось бы известному дефекту лишь потому, что
источник «на подозрении».

Документ ищется не по разобранному номеру, а сборкой того же представления, что печатает отчёт
(`src/transform/context.py`), и сравнением строк — так исключено расхождение из-за формата номера
(разрядка пробелами у плана) и часа без ведущего нуля у даты.

Запуск:

    .venv/Scripts/python.exe -X utf8 scripts/rowdiff_drift.py \
        --rowdiff out/rowdiff_20260907.csv \
        --as-of "2026-09-07 09:03:34" --etalon-end "2026-09-07 09:55:00" \
        --out out/rowdiff_20260907_drift.csv --summary out/rowdiff_20260907_drift.txt
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config.settings import load_mssql_settings, load_retry_settings  # noqa: E402
from src.db.connection import fetch_all, get_connection  # noqa: E402
from src.transform.context import _fmt_date, _group_num  # noqa: E402

#: Таблица BI → как из (Номер, Дата) собирается представление, которое печатает отчёт.
DOC_TABLES = (
    ("Документы.Заявка", lambda num, d: "Заявка {0} от {1}".format(str(num).strip(), _fmt_date(d))),
    ("Документы.КорректировкаЗаявки",
     lambda num, d: "Корректировка заявки {0} от {1}".format(str(num).strip(), _fmt_date(d))),
    ("Документы.План",
     lambda num, d: "План по заявкам {0} от {1}".format(_group_num(num), _fmt_date(d))),
)

BATCH = 200


def _parse_moment(text: str) -> dt.datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError("не разобран момент: " + repr(text))


def _doc_date(presentation: str) -> dt.datetime | None:
    """Дата документа из его представления — она же ключ выборки по BI."""
    marker = " от "
    if marker not in presentation:
        return None
    tail = presentation.rsplit(marker, 1)[1].strip()
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(tail, fmt)
        except ValueError:
            continue
    return None


def _load_adm_updated(conn, presentations: set[str]) -> dict[str, dt.datetime]:
    """Представление документа → его `AdmUpdated` в BI.

    Отбор идёт по `Дата` (её видно прямо в представлении), а сопоставление — по собранной строке:
    дат в выборке немного, а совпадение строк исключает ошибку разбора номера.
    """
    dates = sorted({d for d in (_doc_date(p) for p in presentations) if d is not None})
    found: dict[str, dt.datetime] = {}
    for table, builder in DOC_TABLES:
        for start in range(0, len(dates), BATCH):
            chunk = dates[start:start + BATCH]
            if not chunk:
                continue
            placeholders = ", ".join("?" for _ in chunk)
            query = (
                "SELECT Номер, Дата, AdmUpdated, AdmInserted "
                "FROM bigsoft5_bi_storage.dbo.[{0}] WHERE Дата IN ({1})".format(table, placeholders)
            )
            for num, d, adm_updated, adm_inserted in fetch_all(conn, query, tuple(chunk)):
                moment = adm_updated or adm_inserted
                if moment is None:
                    continue
                key = builder(num, d)
                if key in presentations:
                    prev = found.get(key)
                    if prev is None or moment > prev:
                        found[key] = moment
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rowdiff", required=True, type=Path)
    ap.add_argument("--as-of", required=True, help="as_of прогона, 'ГГГГ-ММ-ДД ЧЧ:ММ:СС'")
    ap.add_argument("--etalon-end", required=True,
                    help="конец ВЫПОЛНЕНИЯ запроса эталона — верхняя граница дрейфа")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--summary", required=True, type=Path)
    args = ap.parse_args()

    as_of = _parse_moment(args.as_of)
    etalon_end = _parse_moment(args.etalon_end)

    with args.rowdiff.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))

    presentations = set()
    for row in rows:
        for col in ("Заявка", "План"):
            value = (row.get(col) or "").strip()
            if value:
                presentations.add(value)

    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        adm = _load_adm_updated(conn, presentations)

    counts: dict[str, int] = defaultdict(int)
    deltas: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    out_rows = []
    for row in rows:
        req = (row.get("Заявка") or "").strip()
        plan = (row.get("План") or "").strip()
        req_upd, plan_upd = adm.get(req), adm.get(plan)
        moments = [m for m in (req_upd, plan_upd) if m is not None]
        latest = max(moments) if moments else None
        if latest is None:
            verdict = "документ не найден в BI"
        elif as_of < latest <= etalon_end:
            verdict = "дрейф окна"
        elif latest > etalon_end:
            verdict = "правка после эталона"
        else:
            verdict = "не дрейф — отнести вручную"
        counts[verdict] += 1
        try:
            dq = float((row.get("Δ шт") or "0").replace(",", "."))
        except ValueError:
            dq = 0.0
        try:
            dm = float((row.get("Δ масса") or "0").replace(",", "."))
        except ValueError:
            dm = 0.0
        acc = deltas[verdict]
        acc[0] += dq
        acc[1] += dm
        out_rows.append((row, verdict, req_upd, plan_upd))

    fields = list(rows[0].keys()) if rows else []
    with args.out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(fields + ["отнесение (дрейф)", "AdmUpdated заявки", "AdmUpdated плана"])
        for row, verdict, req_upd, plan_upd in out_rows:
            writer.writerow(
                [row[f] for f in fields]
                + [verdict,
                   "" if req_upd is None else req_upd.strftime("%Y-%m-%d %H:%M:%S"),
                   "" if plan_upd is None else plan_upd.strftime("%Y-%m-%d %H:%M:%S")]
            )

    lines = ["=== Проверка дрейфа по факту ===",
             "rowdiff        : " + str(args.rowdiff),
             "as_of          : " + as_of.strftime("%Y-%m-%d %H:%M:%S"),
             "конец эталона  : " + etalon_end.strftime("%Y-%m-%d %H:%M:%S"),
             "интервал дрейфа: (as_of; конец эталона]",
             "строк в rowdiff: {0}".format(len(rows)),
             "документов поднято в BI: {0} из {1}".format(len(adm), len(presentations)),
             "",
             "{0:<32}{1:>8}{2:>12}{3:>15}".format("отнесение", "ключей", "Δ шт", "Δ масса")]
    for verdict in sorted(counts):
        lines.append("{0:<32}{1:>8}{2:>+12.0f}{3:>+15.3f}".format(
            verdict, counts[verdict], deltas[verdict][0], deltas[verdict][1]))
    args.summary.write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
