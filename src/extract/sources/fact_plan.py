"""B1 ФактПлан / B2 ФактБрак — строки `#таб` из Документы.План.Товары (ВыборкаЭталон.sel, раздел 3).

Строки эмитятся на уровне позиции плана (line-level): агрегирование в `#таб3` делает Python
(суммы сохраняются). Масса штучного типа (`@ТипНом`) = КоличествоШт × средняя масса по РазмерыИзделия
(pre-agg CTE `ri`, `AdmDeleted IS NULL`, СредняяМасса>0), иначе — по `Номенклатура.СредняяМасса`.

Период B1: COALESCE(#ФаактДатаПлан.Поле1, НачалоМесяца(ДатаОкончанияОтгрузки)); B2: #ФаактДатаПлан.Поле1.
#ФаактДатаПлан заполняется из доп.реквизита `@СвойствоДМ` (данные в BI есть — research §8/§9).

Фильтры блока — дословно из `.sel` (стр. 153-164 / 260-272), включая `pt.AdmDeleted IS NULL`
(память: finplan-bi-admdeleted) и исключение `%ТОпаз%`/`%клейм%`.
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal

import pyodbc

from src.config.resolved_params import (
    NOMENCLATURE_TYPE_ITEM,
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_TYPE_EXCLUDED_RECUT,
    PROP_PLAN_DATE_MARK,
)
from src.config.onec_conventions import min_real_date_sql
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause
from src.models.run_metadata import PeriodParams
from src.models.tab_row import SourceKind, TabRow

logger = logging.getLogger("finplan")

# Общие CTE: #ФаактДатаПлан (fdp) и средняя масса по размеру (ri). Параметры: @Дата1, @СвойствоДМ.
#
# `CASE WHEN tp.ЗначениеОснования_T >= {min_real_date}` — та же граница «нулевой даты» 1С, что и в
# правиле `period` захвата (`src/config/onec_conventions.py`). До задачи П1 её в SQL не было вовсе:
# заглушка `1753-01-01` давала формально валидный `period_field`, и `COALESCE` блока B1 брал ЕГО,
# то есть третий уровень правила (период из плана) не срабатывал никогда — не потому что не нужен, а
# потому что мусор занимал его место. Сегодня таких строк 46, и до блоков они не доходят: их
# отсекает окно `pl0.Дата > @Дата1 − 2 мес` (все такие планы старше 2023-08-01). Защита была
# случайной — окно, а не проверка даты; сдвиг окна вернул бы дефект молча.
#
# ЭТОТ ЖЕ текст живёт второй копией в `plan_balances_src._FDP` (единица `period-plan-date-attribute`
# реестра `tests/support/mutations.py`) — правка обязана ложиться в обе.
_CTE = """
WITH fdp AS (
    SELECT dr.ДокументОснование AS plan_ref,
           CASE WHEN tp.ЗначениеОснования_T >= {min_real_date}
                THEN CAST(DATEADD(month, DATEDIFF(month, 0, tp.ЗначениеОснования_T), 0) AS date) END AS period_field
    FROM bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов_ДополнительныеРеквизиты] tp
    JOIN bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов] dr ON dr.Ссылка = tp.Ссылка
    JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl0 ON pl0.Ссылка = dr.ДокументОснование
         AND pl0.Дата > DATEADD(month, -2, ?) AND pl0.Проведен = 0x01
    WHERE tp.СвойствоОснования = ? AND tp.AdmDeleted IS NULL{cut_fdp}
),
ri AS (
    SELECT Ссылка AS nom, Размер AS sz, AVG(СредняяМасса) AS avgmass
    FROM bigsoft5_bi_storage.dbo.[Справочники.Номенклатура_РазмерыИзделия]
    WHERE СредняяМасса > 0 AND AdmDeleted IS NULL
    GROUP BY Ссылка, Размер
)
"""

# Общий хвост FROM/JOIN/WHERE для B1 и B2 (различие — SELECT-выражения и pt.КоличествоШт>0 у B2).
_FROM_WHERE = """
FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt
JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = pt.Ссылка
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = pt.Номенклатура
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = pt.Заявка{cut_z}
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Склады] ws ON ws.Ссылка = z.КонтрагентСклад
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] kc ON kc.Ссылка = z.КонтрагентСклад
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.КлассификаторВидовПланов] vp ON vp.Ссылка = pl.ВидПлана
LEFT JOIN fdp ON fdp.plan_ref = pt.Ссылка
LEFT JOIN ri ON ri.nom = pt.Номенклатура AND ri.sz = pt.Размер
WHERE pl.Дата > ?
  AND pl.ДатаОкончанияОтгрузки BETWEEN ? AND ?
  AND pl.Проведен = 0x01 AND pl.ВидПлана <> ? AND pl.Возврат <> 0x01 AND pl.Номер > 10000
  AND pl.Организация IN (?, ?)
  AND COALESCE(ws.Наименование, kc.Наименование) NOT LIKE N'%ТОпаз%'
  AND NOT (vp.Наименование LIKE N'%клейм%' AND vp.Наименование NOT LIKE N'%повтор%')
  AND pt.AdmDeleted IS NULL{cut_main}
"""

_B1_SELECT = """
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(pt.КоличествоШт AS numeric(38,3)) AS qty_pcs,
    CAST(CASE WHEN nom.ТипНоменклатуры = ?
              THEN pt.КоличествоШт * COALESCE(ri.avgmass, nom.СредняяМасса)
              ELSE pt.Количество END AS numeric(38,3)) AS qty_mass,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    pt.Заявка AS request_ref,
    pt.Номенклатура AS nomenclature_ref,
    -- Третий уровень правила `period` (контракт §4.1): период из плана, когда своего нет.
    -- Вторая запись того же правила — `src/capture/grains.py::resolve_period`; граница
    -- «нулевой даты» у обеих одна (`src/config/onec_conventions.py`).
    COALESCE(fdp.period_field,
             CASE WHEN pl.ДатаОкончанияОтгрузки >= {min_real_date}
                  THEN CAST(DATEADD(month, DATEDIFF(month, 0, pl.ДатаОкончанияОтгрузки), 0) AS date) END) AS period,
    pt.Ссылка AS plan_ref,
    z.КонтрагентСклад AS cw_ref,
    z.ДатаАктуальности AS actuality_date
"""

_B2_SELECT = """
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(pt.КоличествоШтБрак AS numeric(38,3)) AS qty_pcs,
    CAST(CASE WHEN nom.ТипНоменклатуры = ?
              THEN pt.КоличествоШтБрак * COALESCE(ri.avgmass, nom.СредняяМасса)
              ELSE pt.КоличествоШтБрак / NULLIF(pt.КоличествоШт, 0) * pt.Количество END AS numeric(38,3)) AS qty_mass,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    pt.Заявка AS request_ref,
    pt.Номенклатура AS nomenclature_ref,
    fdp.period_field AS period,
    pt.Ссылка AS plan_ref,
    z.КонтрагентСклад AS cw_ref,
    z.ДатаАктуальности AS actuality_date
"""


class FdpAttributeDuplication(RuntimeError):
    """В1 (окно 131, замер 116 п.5): >1 строки реквизита «МаркировкаПлан» у плана — отказ прогона.

    `LEFT JOIN fdp` размножает строки блока пропорционально числу строк реквизита у плана: суммы мер
    растут молча, и размножение неотличимо от корректного прогона. Вид защиты — инвариант-отказ
    fail-fast (стиль INV-N, как у инвариантов `src/capture/validate.py`): guard выполняется ДО
    основного запроса каждого блока, использующего `fdp` (B1/B2 здесь, обе ветки B9a в
    `plan_balances_src`). Альтернатива (детерминированный MIN со счётчиком) отклонена: у сумм нет
    способа отличить удвоение от роста, «тихо выбрать минимум» оправдать нечем. Замер 116 п.5:
    8 544 строки `fdp` на 8 544 плана, дублей 0 — защита закрывает латентный случай, числа сегодня
    не меняет.
    """


#: Хвост guard-запроса уникальности `fdp` (В1, окно 131). Пристраивается к СОБРАННОМУ тексту CTE —
#: `_CTE` здесь и `_FDP` в `plan_balances_src`: условие населения НЕ копируется, guard проверяет
#: ровно ту строку, к которой присоединяется блок. Копия хвоста одна, живёт здесь; B9a импортирует.
FDP_DUP_GUARD_SELECT = (
    "\nSELECT fdp.plan_ref AS plan_ref, COUNT(*) AS attr_rows\n"
    "FROM fdp\nGROUP BY fdp.plan_ref\nHAVING COUNT(*) > 1\n"
)


def assert_fdp_unique_per_plan(
    conn: pyodbc.Connection, guard_sql: str, period: PeriodParams
) -> None:
    """Выполнить guard уникальности `fdp` и отказаться при дублях (В1, окно 131).

    `guard_sql` собирает вызывающий модуль из СВОЕЙ копии CTE: guard обязан проверять ту же строку
    населения, к которой присоединяется блок. Параметры — ровно пара `?` внутри `fdp`
    (`@Дата1`, `@СвойствоДМ`), тот же порядок, что у продуктивных запросов.
    """
    duplicates = fetch_all(conn, guard_sql, (period.date1, PROP_PLAN_DATE_MARK))
    if duplicates:
        sample = ", ".join(bytes(r.plan_ref).hex() for r in duplicates[:5])
        more = f" (и ещё {len(duplicates) - 5})" if len(duplicates) > 5 else ""
        raise FdpAttributeDuplication(
            f"реквизит «МаркировкаПлан» встречается более одного раза у планов: {sample}{more}. "
            "LEFT JOIN fdp умножил бы строки блока и молча завысил суммы мер — это отказ, "
            "а не выбор одного из значений."
        )


def _fdp_guard_sql(as_of: datetime | None) -> str:
    """Guard-запрос для блоков B1/B2: тот же `_CTE`, что у продуктивного запроса (В1, окно 131).

    Неиспользуемый CTE `ri` оптимизатор не исполняет; текст берётся целиком, чтобы guard не мог
    разойтись с населением блока даже правкой константы.
    """
    return _CTE.format(
        cut_fdp=as_of_clause(as_of, "tp", "dr", "pl0"),
        min_real_date=min_real_date_sql(),
    ) + FDP_DUP_GUARD_SELECT


def _params(period: PeriodParams) -> tuple[object, ...]:
    # порядок: fdp(@Дата1,@СвойствоДМ) -> SELECT CASE(@ТипНом) -> WHERE(@Дата0,@ДОО1,@ДОО2,@ВидПлана,@орг,@орг2)
    return (
        period.date1, PROP_PLAN_DATE_MARK,
        NOMENCLATURE_TYPE_ITEM,
        period.date0, period.shipping_end1, period.shipping_end2,
        PLAN_TYPE_EXCLUDED_RECUT, ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT,
    )


def _to_tab(row: pyodbc.Row, source: SourceKind) -> TabRow:
    return TabRow(
        source=source,
        qty_pcs=Decimal(row.qty_pcs),
        qty=Decimal(row.qty_mass) if row.qty_mass is not None else Decimal(0),
        reserve=None,
        contract_type_ref=row.contract_type_ref,
        analytic_group_ref=row.analytic_group_ref,
        nomenclature_ref=row.nomenclature_ref,
        period=row.period,
        request_ref=row.request_ref,
        plan_ref=row.plan_ref,
        warehouse_sender_ref=None,
        auto_placement=row.auto_placement,
        auto_reservation=row.auto_reservation,
        cw_channel_ref=row.cw_ref,
        cw_field3_ref=row.cw_ref,
        actuality_date=row.actuality_date,
    )


def _sql(select: str, as_of: datetime | None, tail: str = "") -> str:
    """Собрать запрос блока с отсечкой согласованности (as_of=None → без отсечки, политика latest)."""
    return (
        _CTE.format(
            cut_fdp=as_of_clause(as_of, "tp", "dr", "pl0"),
            min_real_date=min_real_date_sql(),
        )
        + select.format(min_real_date=min_real_date_sql())
        + _FROM_WHERE.format(
            cut_main=as_of_clause(as_of, "pt", "pl"), cut_z=as_of_clause(as_of, "z")
        )
        + tail
    )


def fetch_fact_plan(
    conn: pyodbc.Connection, period: PeriodParams, as_of: datetime | None = None
) -> list[TabRow]:
    """B1 ФактПлан — строки #таб."""
    # В1 (окно 131): guard ДО запроса — размножение через `fdp` обязано отказать прогон, а не
    # молча завысить суммы. Дублей в населении сегодня нет (замер 116 п.5), проверка дешёвая.
    assert_fdp_unique_per_plan(conn, _fdp_guard_sql(as_of), period)
    rows = fetch_all(conn, _sql(_B1_SELECT, as_of), _params(period))
    result = [_to_tab(r, "ФактПлан") for r in rows]
    logger.info("B1 ФактПлан: строк #таб=%d", len(result))
    return result


def fetch_fact_brak(
    conn: pyodbc.Connection, period: PeriodParams, as_of: datetime | None = None
) -> list[TabRow]:
    """B2 ФактБрак — строки #таб (только pt.КоличествоШт>0)."""
    # В1 (окно 131): тот же guard, что у B1 — у fetch-функций нет общего вызывающего внутри границы
    # окна, каждая точка входа защищена сама.
    assert_fdp_unique_per_plan(conn, _fdp_guard_sql(as_of), period)
    rows = fetch_all(conn, _sql(_B2_SELECT, as_of, " AND pt.КоличествоШт > 0"), _params(period))
    result = [_to_tab(r, "ФактБрак") for r in rows]
    logger.info("B2 ФактБрак: строк #таб=%d", len(result))
    return result
