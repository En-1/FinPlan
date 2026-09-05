"""Приёмочный случай Ш9: публикуемое B9a равно НЕТТО регистра, а не сумме исторических строк.

## Почему именно это утверждение

Дефект Ш9 — построчное нетто по регистру, у которого `Период` является измерением. Спорить о нём с
эталоном 1С не нужно: публикуемое число равнялось **всему составу плана**, как будто не собрано
ничего, хотя регистр той же строкой сообщает, что собрано почти всё. Замер 2026-09-04
(`as_of` 09:01:43): заявка `СЛ00056207`, план `436802`, номенклатура `A2D2…8E64` — две строки
регистра (`2026-08-01`: размещено 978, `2026-09-01`: собрано 974), состав плана 978 шт, мы
публиковали **978** при нетто **4**.

## Почему на живом BI, а не на фикстуре

То же решение, что у фичи 005 (`test_reserve_acceptance.py`) и Ш10 (`test_zaya_utv_fanout.py`):
снимок в golden-master не морозится, предмет проверки — поведение на реальных данных.

## Случай живой, а значит смертный

План уйдёт из населения (`ДатаОкончанияОтгрузки` уедет в прошлое), остаток соберётся до нуля,
исторические строки схлопнутся — и случай выродится. Поэтому недоступность или вырождение обязаны
давать **громкий `SKIP`** с инструкцией по поиску замены. Тихий зелёный запрещён (принцип V): он
неотличим от работающей проверки.

**Постоянную защиту от регресса несут мутации** `tests/unit/test_b9a_granularity.py`, а не этот
случай. Здесь проверяется, что правка работает на реальных данных, — один раз, пока представитель
жив.

## Модуль помечен `data_dependent`

Исход зависит от КАЧЕСТВА живых данных (жив ли представитель), а не от кода: правило разметки
закрыто задачей Ш15. Набор кода, гейтящий MR, от этого модуля не зависит.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from src.config.resolved_params import (
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_TYPE_WAREHOUSE_14,
    PROP_PLAN_DATE_MARK,
)
from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.db.cutoff import as_of_clause
from src.db.freshness import decide_as_of, snapshot
from src.extract.sources.plan_balances_src import fetch_plan_balances
from src.models.run_metadata import PeriodParams

pytestmark = pytest.mark.data_dependent

#: Приёмочный ключ. Отобран из 203 расходящихся ключей сверки как самый громкий из воспроизводимых:
#: построчно 978 шт, нетто 4 шт, состав плана 978 шт (замер 2026-09-04).
CASE_REQUEST = "СЛ00056207"
CASE_PLAN = "436802"
CASE_NOM = bytes.fromhex("A2D20CC47A4D832911E92F9ACA088E64")

#: Параметры периода сверки 04.09 — при них план входит в население блока.
PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 6, 1), date2=date(2026, 7, 1), date3=date(2026, 8, 1),
    today=date(2026, 9, 4), shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
)


def _hex(value: bytes) -> str:
    """Байты ссылки → SQL-литерал `0x...`, чтобы запрос в подсказке был исполним без связывания."""
    return "0x" + value.hex()


#: Запрос поиска замены — печатается в `SKIP`, чтобы инструкция была под рукой, а не в переписке.
#: Население дословно повторяет фильтры производственного B9a (`plan_balances_src._B9A_REG`):
#: иначе кандидат может не воспроизводить случай Ш9 — например, попасть из плана вне населения.
REPLACEMENT_QUERY = f"""
WITH r AS (
    SELECT ob.Заявка req, ob.Номенклатура nom, ob.План pl,
           ob.КоличествоШт - ob.КоличествоШтСобрано AS netto
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты] ob
    JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = ob.План
    WHERE pl.ДатаОкончанияОтгрузки >= DATEADD(day, -1, '{PERIOD.today.isoformat()}')
      AND pl.Номер > 10000
      AND pl.Организация IN ({_hex(ORG_ZOLOTO_I_STIL)}, {_hex(ORG_SILVERLIGHT)})
      AND pl.ВидПлана <> {_hex(PLAN_TYPE_WAREHOUSE_14)}
      AND ob.AdmDeleted IS NULL
), k AS (
    SELECT req, nom, pl, COUNT(*) rows_n,
           SUM(CASE WHEN netto > 0 THEN netto ELSE 0 END) AS rowwise,
           SUM(netto) AS collapsed
    FROM r GROUP BY req, nom, pl
)
SELECT TOP 20 z.Номер AS Заявка, p.Номер AS План, k.nom, k.rows_n, k.rowwise, k.collapsed
FROM k
JOIN bigsoft5_bi_storage.dbo.[Документы.План] p ON p.Ссылка = k.pl
LEFT JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = k.req
WHERE k.collapsed > 0 AND k.rowwise > k.collapsed
ORDER BY k.rowwise - k.collapsed DESC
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
    """Всё о приёмочном ключе В ОДНОМ прогоне на ОДНОМ `as_of`.

    Один `as_of` обязателен: BI перезаписывает значения фактовых строк на месте, не меняя `Adm*`,
    поэтому состав плана и публикуемые числа, снятые в разные моменты, сравнивали бы дрейф.
    """
    # `Документы.План`/`Документы.Заявка` — шапки; колонки `AdmDeleted` у шапок в BI нет по факту
    # схемы (`src/db/freshness.py`), поэтому страховка от произвольной строки — `assert len == 1`.
    head = fetch_all(
        conn,
        "SELECT p.Ссылка AS plan_ref, z.Ссылка AS req_ref "
        "FROM bigsoft5_bi_storage.dbo.[Документы.План] p "
        "CROSS JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z "
        "WHERE p.Номер = ? AND z.Номер = ?",
        (CASE_PLAN, CASE_REQUEST),
    )
    if not head:
        return {"plan_ref": None}
    assert len(head) == 1, (
        f"{CASE_REQUEST}/{CASE_PLAN}: найдено {len(head)} пар шапок — ожидалась ровно одна, "
        "иначе ссылки берутся из произвольной строки"
    )
    plan_ref, req_ref = head[0].plan_ref, head[0].req_ref

    reg = fetch_all(
        conn,
        "SELECT ob.Период AS per, ob.КоличествоШт AS kol, ob.КоличествоШтСобрано AS sob "
        "FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты] ob "
        "WHERE ob.План = ? AND ob.Заявка = ? AND ob.Номенклатура = ? AND ob.AdmDeleted IS NULL "
        "ORDER BY ob.Период",
        (plan_ref, req_ref, CASE_NOM),
    )

    comp = fetch_all(
        conn,
        "SELECT SUM(pt.КоличествоШт - pt.КоличествоШтБрак) AS kol "
        "FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt "
        "JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = pt.Ссылка "
        "WHERE pt.Ссылка = ? AND pt.Заявка = ? AND pt.Номенклатура = ? "
        "  AND pt.AdmDeleted IS NULL" + as_of_clause(as_of, "pt", "pl"),
        (plan_ref, req_ref, CASE_NOM),
    )

    # Однозначность `fdp` (REQ-3): размножения по периоду плана быть не должно.
    fdp = fetch_all(
        conn,
        "SELECT COUNT(*) AS n FROM "
        "bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов_ДополнительныеРеквизиты] tp "
        "JOIN bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов] dr "
        "     ON dr.Ссылка = tp.Ссылка "
        # Фильтр по свойству ОБЯЗАТЕЛЕН: у плана есть и другие доп.реквизиты, а `fdp`
        # производственного запроса читает только реквизит-дату факт-плана.
        "WHERE dr.ДокументОснование = ? AND tp.СвойствоОснования = ? AND tp.AdmDeleted IS NULL",
        (plan_ref, PROP_PLAN_DATE_MARK),
    )

    published = [
        r for r in fetch_plan_balances(conn, PERIOD, as_of, placement_from_docs=False).rows
        if r.plan_ref is not None and bytes(r.plan_ref) == bytes(plan_ref)
        and r.request_ref is not None and bytes(r.request_ref) == bytes(req_ref)
        and r.nomenclature_ref is not None and bytes(r.nomenclature_ref) == CASE_NOM
    ]
    return {
        "plan_ref": plan_ref,
        "req_ref": req_ref,
        "register": [(r.per, Decimal(r.kol), Decimal(r.sob)) for r in reg],
        "composition": Decimal(comp[0].kol) if comp and comp[0].kol is not None else None,
        "fdp_rows": int(fdp[0].n) if fdp else 0,
        "published": published,
    }


def _require_live_case(case: dict[str, object]) -> None:
    """Громкий skip, если представитель мёртв или выродился. Тихий зелёный запрещён."""
    hint = (
        "Это НЕ успех: проверка ничего не утверждает. Найдите нового представителя запросом "
        f"REPLACEMENT_QUERY этого модуля и замените константы CASE_*:\n{REPLACEMENT_QUERY}"
    )
    if case["plan_ref"] is None:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ НЕ ПРОВЕРЕН: план {CASE_PLAN} или заявка {CASE_REQUEST} "
            f"не найдены в BI. {hint}"
        )
    reg = case["register"]
    if len(reg) < 2:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ ВЫРОДИЛСЯ: у ключа осталось {len(reg)} строк(а) регистра, а дефект "
            f"Ш9 живёт на паре «разместили»/«собрали». {hint}"
        )
    rowwise = sum(k - s for _, k, s in reg if k - s > 0)
    collapsed = sum(k - s for _, k, s in reg)
    if collapsed <= 0:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ ВЫРОДИЛСЯ: нетто ключа {collapsed} — строка не публикуется вовсе "
            f"(фильтр `КоличествоШт > 0`), и утверждать о ней нечего. {hint}"
        )
    if rowwise <= collapsed:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ ВЫРОДИЛСЯ: построчная сумма {rowwise} уже не превышает нетто "
            f"{collapsed} — гасящей пары в регистре больше нет. {hint}"
        )
    if not case["published"]:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ НЕ ПРОВЕРЕН: ключ не публикуется блоком B9a при PERIOD этого "
            f"модуля (план мог уйти из населения). {hint}"
        )


def test_published_equals_the_register_netto(case: dict[str, object]) -> None:
    """REQ-1/REQ-2: публикуется НЕТТО ключа, а не сумма положительных исторических строк."""
    _require_live_case(case)
    reg = case["register"]
    collapsed = sum(k - s for _, k, s in reg)
    rowwise = sum(k - s for _, k, s in reg if k - s > 0)
    published = sum(r.qty_pcs for r in case["published"])
    assert published == collapsed, (
        f"публикуется {published} шт при нетто регистра {collapsed} шт "
        f"(построчная сумма положительных строк — {rowwise} шт). Именно эта разница и есть дефект Ш9"
    )


def test_published_does_not_exceed_the_plan_composition(case: dict[str, object]) -> None:
    """Публикуемое не превышает СОСТАВ ПЛАНА минус собранное — арифметическая невозможность.

    Утверждение не зависит от модели механизма: остаток размещения физически не может быть больше
    того, что план вообще содержит за вычетом уже собранного.
    """
    _require_live_case(case)
    if case["composition"] is None:
        pytest.skip(
            "ПРИЁМОЧНЫЙ СЛУЧАЙ НЕ ПРОВЕРЕН: состав плана по этой номенклатуре пуст (строка "
            "`План.Товары` могла быть удалена мягко или отсечена `as_of`) — сравнивать не с чем"
        )
    collected = sum(s for _, _, s in case["register"])
    published = sum(r.qty_pcs for r in case["published"])
    assert published <= case["composition"] - collected, (
        f"публикуется {published} шт при составе плана {case['composition']} шт и собранных "
        f"{collected} шт — больше, чем в документе-источнике осталось"
    )


def test_the_key_is_published_once(case: dict[str, object]) -> None:
    """REQ-3: `LEFT JOIN fdp` не размножает — у ключа ровно одна строка `#таб`.

    Однозначность `fdp` — свойство ДАННЫХ, структурный гейт её видеть не может (объявленный предел,
    см. шапку `tests/unit/test_b9a_granularity.py`). Поэтому она утверждается здесь и вместе с
    числом строк доп.реквизитов плана: если у плана появится второй реквизит-дата, тест назовёт
    причину, а не просто упадёт.
    """
    _require_live_case(case)
    assert case["fdp_rows"] <= 1, (
        f"у плана {CASE_PLAN} строк доп.реквизитов {case['fdp_rows']} — `LEFT JOIN fdp` начнёт "
        "размножать строку размещения; это отдельный дефект того же класса"
    )
    assert len(case["published"]) == 1, (
        f"ключ публикуется {len(case['published'])} строками — при свёрнутом регистре и однозначном "
        "`fdp` строка обязана быть одна"
    )
