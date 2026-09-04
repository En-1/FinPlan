"""Приёмочный случай Ш10: публикуемое B3 `ЗаяУтв` не превышает документ-источник.

## Почему именно это утверждение

Дефект Ш10 — размножение строки населения по документам резервирования. Спорить о нём с эталоном
1С не нужно и не полезно: публикуемое число **превышало весь документ-источник**, а это
арифметическая невозможность, которая держится без всякой модели механизма. Замер 2026-09-03:
заявка ЗС00377286 — состав документа 70 шт / 152,490 г, отчёт давал 79 шт / 171,760 г.

## Почему на живом BI, а не на фикстуре

То же решение, что у фичи 005 (`tests/integration/test_reserve_acceptance.py`): снимок в
golden-master не морозится, предмет проверки — поведение на реальных данных.

## Случай живой, а значит смертный

Заявка закроется, состав изменится, второй документ резервирования исчезнет — и случай выродится,
как выродилась ЗС00376627 у фичи 005 (за три дня). Поэтому недоступность или вырождение обязаны
давать **громкий `SKIP`** с инструкцией по поиску замены. Тихий зелёный запрещён (принцип V):
он неотличим от работающей проверки.

**Постоянную защиту от регресса несут мутации** `tests/unit/test_b3_granularity.py`, а не этот
случай. Здесь проверяется, что правка работает на реальных данных, — один раз, пока представитель
жив.

## Как найти замену выродившемуся представителю

Запрос ниже даёт всех кандидатов — заявки ветки `Авторезервирование = 0x00`, у которых на одну
номенклатуру приходится больше одного ПРОВЕДЁННОГО документа резервирования. Его же текст печатается
в сообщении `SKIP`, чтобы искать не приходилось в истории чатов.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from src.config.resolved_params import (
    STATUS_APPROVED,
    SUPPLIER_KOSTROMA_CHAIN_FACTORY,
    SUPPLIER_TOPAZ_KOYUZ,
)
from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.db.cutoff import as_of_clause
from src.db.freshness import decide_as_of, snapshot
from src.extract.sources.requests_src import fetch_zaya_utv
from src.models.run_metadata import PeriodParams

pytestmark = pytest.mark.data_dependent

#: Приёмочная заявка. Отобрана планирующим чатом на сверке 03.09 и подтверждена независимо:
#: `Авторезервирование = 0x00`, номенклатура `943F0025904C71D711E6C6938A6A716F` (9 шт / 19,270 г)
#: имеет ДВА проведённых документа резервирования, соседняя (19 шт) — один.
CASE = "ЗС00377286"

#: Параметры периода сверки 03.09 — при них заявка входит в население блока
#: (`ДатаУтверждения = 2026-08-28`).
PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 6, 1), date2=date(2026, 7, 1), date3=date(2026, 8, 1),
    today=date(2026, 9, 3), shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
)

def _hex(value: bytes) -> str:
    """Байты GUID/ссылки → SQL-литерал `0x...`, чтобы запрос был исполним без связывания `?`."""
    return "0x" + value.hex()


#: Запрос поиска замены — печатается в `SKIP`, чтобы инструкция была под рукой, а не в переписке.
#: Население `rez`/`z` дословно повторяет фильтры производственного B3 (`requests_src._REZ`,
#: `requests_src._B3` CTE `zaya`) — иначе кандидат может не воспроизводить случай Ш10 (например,
#: попасть из непроведённой шапки резерва или номенклатуры чужого поставщика). `AdmDeleted` у ШАПОК
#: документов (`rh`, `z`) НЕ ставится: колонки у них нет по факту схемы (`src/db/freshness.py`,
#: «Фильтра `AdmDeleted IS NULL` здесь нет по факту схемы») — она есть только у `.Товары` (`rt`).
REPLACEMENT_QUERY = f"""
WITH rez AS (
    SELECT rt.Заявка req, rt.Номенклатура nom, COUNT(DISTINCT rt.Ссылка) docs
    FROM bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада.Товары] rt
    JOIN bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада] rh
         ON rh.Ссылка = rt.Ссылка AND rh.Проведен = 0x01
    WHERE rt.AdmDeleted IS NULL
    GROUP BY rt.Заявка, rt.Номенклатура
)
SELECT z.Номер, rez.nom, rez.docs
FROM rez
JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = rez.req
JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n ON n.Ссылка = rez.nom
     AND n.ОсновнойПоставщик IN ({_hex(SUPPLIER_TOPAZ_KOYUZ)}, {_hex(SUPPLIER_KOSTROMA_CHAIN_FACTORY)})
WHERE rez.docs > 1 AND z.Авторезервирование = 0x00 AND z.Проведен = 0x01
  AND z.Статус = {_hex(STATUS_APPROVED)}
  AND z.ДатаУтверждения >= '{PERIOD.date1.isoformat()}'
ORDER BY rez.docs DESC
"""


@pytest.fixture(scope="module")
def conn():  # type: ignore[no-untyped-def]
    with get_connection(load_mssql_settings(), load_retry_settings()) as c:
        yield c


@pytest.fixture(scope="module")
def as_of(conn) -> datetime:  # type: ignore[no-untyped-def]
    from src.config.settings import load_as_of_thresholds

    decision = decide_as_of(snapshot(conn), "strict", load_as_of_thresholds())
    assert decision.as_of is not None
    return decision.as_of


@pytest.fixture(scope="module")
def case(conn, as_of) -> dict[str, object]:  # type: ignore[no-untyped-def]
    """Всё о приёмочной заявке В ОДНОМ прогоне на ОДНОМ `as_of`.

    Один `as_of` обязателен: BI переписывает значения фактовых строк на месте, не меняя `Adm*`,
    поэтому состав документа и публикуемые числа, снятые в разные моменты, сравнивали бы дрейф.
    """
    # `Документы.Заявка` — шапка; `AdmDeleted` у шапок документов в BI НЕТ по факту схемы
    # (`src/db/freshness.py`, «Фильтра `AdmDeleted IS NULL` здесь нет по факту схемы» — колонка есть
    # только у `.Товары` и таблиц регистров). Риск «взять произвольную строку» здесь — не мягкое
    # удаление, а сам факт, что `Номер` не гарантированно уникален; страховка — `assert len == 1`.
    header = fetch_all(
        conn,
        "SELECT Ссылка AS ref, Авторезервирование AS auto FROM "
        "bigsoft5_bi_storage.dbo.[Документы.Заявка] WHERE Номер = ?",
        (CASE,),
    )
    if not header:
        return {"ref": None}
    assert len(header) == 1, (
        f"{CASE}: найдено {len(header)} строк шапки с этим номером — ожидалась ровно одна, "
        "иначе ref/auto берутся из произвольной строки"
    )
    ref = header[0].ref

    # Состав документа-источника — по тем же правилам, что и население блока.
    doc = fetch_all(
        conn,
        "SELECT zt.Номенклатура AS nom, SUM(zt.КоличествоШт) AS qty, SUM(zt.Количество) AS mass "
        "FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары] zt "
        "JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = zt.Ссылка "
        "JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n ON n.Ссылка = zt.Номенклатура "
        "     AND n.ОсновнойПоставщик IN (?, ?) "
        "WHERE zt.Ссылка = ? AND zt.AdmDeleted IS NULL" + as_of_clause(as_of, "zt", "z") + " "
        "GROUP BY zt.Номенклатура",
        (SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY, ref),
    )

    # Сколько документов резервирования на номенклатуру — этим проверяется, ЖИВ ли представитель.
    docs = fetch_all(
        conn,
        "SELECT rt.Номенклатура AS nom, COUNT(DISTINCT rt.Ссылка) AS docs "
        "FROM bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада.Товары] rt "
        "JOIN bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада] rh "
        "     ON rh.Ссылка = rt.Ссылка AND rh.Проведен = 0x01 AND rh.Дата > ? "
        "WHERE rt.Заявка = ? AND rt.AdmDeleted IS NULL" + as_of_clause(as_of, "rt", "rh") + " "
        "GROUP BY rt.Номенклатура",
        (PERIOD.date0, ref),
    )

    # Сколько РАЗНЫХ КонтрагентСклад резервирования на номенклатуру — этим утверждение REQ-2
    # проверяет именно «одна строка на КС», а не сумму (см. докстринг теста ниже).
    cw_counts = fetch_all(
        conn,
        "SELECT rt.Номенклатура AS nom, COUNT(DISTINCT rh.КонтрагентСклад) AS cw_count "
        "FROM bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада.Товары] rt "
        "JOIN bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада] rh "
        "     ON rh.Ссылка = rt.Ссылка AND rh.Проведен = 0x01 AND rh.Дата > ? "
        "WHERE rt.Заявка = ? AND rt.AdmDeleted IS NULL" + as_of_clause(as_of, "rt", "rh") + " "
        "GROUP BY rt.Номенклатура",
        (PERIOD.date0, ref),
    )

    published = [r for r in fetch_zaya_utv(conn, PERIOD, as_of) if r.request_ref == ref]
    return {
        "ref": ref,
        "auto": header[0].auto,
        "doc": {bytes(r.nom): (Decimal(r.qty), Decimal(r.mass)) for r in doc},
        "reserve_docs": {bytes(r.nom): int(r.docs) for r in docs},
        "cw_counts": {bytes(r.nom): int(r.cw_count) for r in cw_counts},
        "published": published,
    }


def _require_live_case(case: dict[str, object]) -> None:
    """Громкий skip, если представитель мёртв или выродился. Тихий зелёный запрещён."""
    hint = (
        "Это НЕ успех: проверка ничего не утверждает. Найдите нового представителя запросом "
        f"REPLACEMENT_QUERY этого модуля и замените константу CASE:\n{REPLACEMENT_QUERY}"
    )
    if case["ref"] is None:
        pytest.skip(f"ПРИЁМОЧНЫЙ СЛУЧАЙ НЕ ПРОВЕРЕН: заявка {CASE} не найдена в BI. {hint}")
    if case["auto"] != b"\x00":
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ ВЫРОДИЛСЯ: у заявки {CASE} Авторезервирование = "
            f"{case['auto']!r}, а дефект Ш10 живёт в ветке 0x00. {hint}"
        )
    if not case["published"]:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ НЕ ПРОВЕРЕН: заявка {CASE} вышла из населения блока B3 "
            f"(ни одной публикуемой строки при периоде {PERIOD.date1}…). {hint}"
        )
    multi = {nom: n for nom, n in case["reserve_docs"].items() if n > 1}  # type: ignore[union-attr]
    if not multi:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ ВЫРОДИЛСЯ: у заявки {CASE} больше нет номенклатуры с двумя "
            "проведёнными документами резервирования, то есть размножению взяться неоткуда и "
            f"проверка проходит тривиально. {hint}"
        )


def test_published_does_not_exceed_the_source_document(case: dict[str, object]) -> None:
    """REQ-1: по каждой номенклатуре и в сумме публикуемое ≤ состава документа.

    До правки Ш10 номенклатура с двумя документами резервирования публиковалась удвоенной
    (9 → 18 шт, 19,270 → 38,540 г), и заявка целиком давала 79 шт / 171,760 г при документе в
    70 шт / 152,490 г. Проверяется неравенство, а не прибитое число: нетто равно «заявка − коррект»,
    и корректировка законно уменьшает публикуемое, а её величина от прогона к прогону меняется.
    Фактические числа печатаются, чтобы дрейф был виден на глаз.
    """
    _require_live_case(case)
    doc: dict[bytes, tuple[Decimal, Decimal]] = case["doc"]  # type: ignore[assignment]
    published = case["published"]  # type: ignore[assignment]

    per_nom: dict[bytes, tuple[Decimal, Decimal]] = {}
    for row in published:  # type: ignore[union-attr]
        key = bytes(row.nomenclature_ref)
        acc = per_nom.get(key, (Decimal(0), Decimal(0)))
        per_nom[key] = (acc[0] + row.qty_pcs, acc[1] + row.qty)

    for nom, (qty, mass) in per_nom.items():
        doc_qty, doc_mass = doc.get(nom, (Decimal(0), Decimal(0)))
        docs = case["reserve_docs"].get(nom, 0)  # type: ignore[union-attr]
        assert qty <= doc_qty, (
            f"{CASE} / номенклатура {nom.hex()}: публикуется {qty} шт при {doc_qty} шт в документе "
            f"(документов резервирования {docs}) — строка размножена"
        )
        assert mass <= doc_mass, (
            f"{CASE} / номенклатура {nom.hex()}: публикуется {mass} г при {doc_mass} г в документе "
            f"(документов резервирования {docs}) — строка размножена"
        )

    total_qty = sum((q for q, _ in per_nom.values()), Decimal(0))
    total_mass = sum((m for _, m in per_nom.values()), Decimal(0))
    doc_total_qty = sum((q for q, _ in doc.values()), Decimal(0))
    doc_total_mass = sum((m for _, m in doc.values()), Decimal(0))
    assert total_qty <= doc_total_qty and total_mass <= doc_total_mass, (
        f"{CASE}: публикуется {total_qty} шт / {total_mass} г при {doc_total_qty} шт / "
        f"{doc_total_mass} г в документе — заявка целиком превышает документ-источник"
    )


def test_the_multi_document_line_is_not_multiplied(case: dict[str, object]) -> None:
    """REQ-2 на живых данных: строка с ДВУМЯ документами резерва публикуется один раз на КС.

    Отдельно от суммарной проверки REQ-1: та сравнивает суммы и могла бы сойтись случайно
    (корректировка съела избыток), не поймав размножение как таковое. Здесь адресно утверждается
    ЧИСЛО публикуемых строк по номенклатуре.

    ## Почему число строк по КонтрагентСклад, а не равенство нетто

    В ветке `Авторезервирование = 0x00` нетто (`заявка − коррект`) не читает `rez.rqty` вовсе —
    от документов резервирования не зависит НИЧЕГО, кроме числа строк во внешнем `GROUP BY`, куда
    входит `rez.cw` (после правки Ш10 CTE `rez` сворачивается по `(Заявка, Номенклатура,
    КонтрагентСклад)`). Значит правильное утверждение REQ-2 — «одна строка на один КонтрагентСклад
    резерва», а не сходимость сумм: до правки `rt.Ссылка` был в ключе свёртки `rez`, и одна и та же
    пара (заявка, номенклатура, КС) давала по строке `rez` НА КАЖДЫЙ документ — вот что здесь ловится.
    У сегодняшнего представителя оба документа резервирования номенклатуры делят один КС, поэтому
    ожидаемое число строк — 1. Остаточная форма «строка на каждый РАЗНЫЙ КС» — не дефект Ш10, а
    известное принятое ограничение (`docs/backlog.md`, сегодня 0 из 41 782 ключей); эта проверка его
    не адресует.
    """
    _require_live_case(case)
    doc: dict[bytes, tuple[Decimal, Decimal]] = case["doc"]  # type: ignore[assignment]
    multi = [nom for nom, n in case["reserve_docs"].items() if n > 1]  # type: ignore[union-attr]
    targets = [nom for nom in multi if nom in doc]

    if not targets:
        hint = (
            "Это НЕ успех: проверка ничего не утверждает. Найдите нового представителя запросом "
            f"REPLACEMENT_QUERY этого модуля и замените константу CASE:\n{REPLACEMENT_QUERY}"
        )
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ ВЫРОДИЛСЯ: у заявки {CASE} многодокументная номенклатура резерва "
            f"вышла из состава документа-источника ({[n.hex() for n in multi]} не в doc). {hint}"
        )

    for nom in targets:
        rows = [r for r in case["published"] if bytes(r.nomenclature_ref) == nom]  # type: ignore[union-attr]
        distinct_cw = {bytes(r.cw_field3_ref) for r in rows}
        cw_count = case["cw_counts"].get(nom, 0)  # type: ignore[union-attr]
        docs = case["reserve_docs"][nom]  # type: ignore[index]
        assert len(rows) == cw_count, (
            f"{CASE} / {nom.hex()}: публикуется {len(rows)} строк(и) при {cw_count} различных "
            f"КонтрагентСклад резерва ({docs} документов резервирования) — размножение по документу"
        )
        assert len(distinct_cw) == len(rows), (
            f"{CASE} / {nom.hex()}: среди {len(rows)} публикуемых строк есть повтор КонтрагентСклад"
        )
