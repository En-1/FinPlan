"""Члены тождества баланса: независимые запросы + `netto` из продуктивного пути (FR-023, FR-024a, FR-037).

## Что изменила поправка 2026-08-06

Прежняя редакция считала **все** члены, включая `netto`, «независимыми» запросами. Это оказалось
тавтологией: `netto` алгебраически равен `left − резерв − размещение` на том же населении, поэтому
ошибка, внесённая в формулу, сокращалась в обеих частях — Δ оставалась нулевой даже при перевёрнутом
знаке `ВидДвижения` (доказано подстановкой ошибок на гейте `formula-verifier`).

Теперь:

* **левая часть, резерв, размещение** — независимые запросы этого модуля (свои копии CTE);
* **`netto`** — из ПРОДУКТИВНОГО SQL блока B6 (`balances_src.build_balances_netto_sql`), то есть из того
  же текста запроса, который публикует числа. Мутация в продуктивных CTE меняет `netto` и не меняет
  независимые члены → тождество расходится;
* дополнительно тождество проверяется на **публикуемом** населении (`Поле1 > 0` + фильтр
  `ДатаАктуальности`): тождество на базе блока не валидирует опубликованные числа (замер 2026-08-06:
  база 179 073 шт против публикуемых 83 094 / 2 774; серия чисел — `docs/data-freshness.md`).

Дублирование CTE с `balances_src.py` — **намеренное** (независимость запросов); «почистить» его нельзя,
иначе проверка снова станет тавтологией.

Параметр `as_of_override` существует ровно для проверки FR-024/FR-037.3: подать одному члену другой
момент — инвариант обязан упасть. В прогоне все члены получают один и тот же `as_of`.

## Область определения (важно, найдено на code-review)

Независимые члены реализованы для **эталонной** конфигурации блока B6: остатки заявок — снимок
`ОстаткиЗаявок.Итоги`, размещение — регистр `РазмещениеВПланы.Обороты`. Диагностические источники
(`REQUEST_BALANCES_SOURCE = moves | itogi_plus_delta`, `--placement-source docs`) меняют **население и
формулу** продуктивного пути (по движениям нетто 483 225 против 233 425 — 2,07 ×), поэтому сравнение с
этими членами дало бы гарантированное падение с неверной причиной («ошибка формулы») там, где причина —
другой источник. Функция `invariant_is_defined()` отвечает на этот вопрос явно, а вызывающий обязан
**сказать вслух**, что проверка не выполнялась, — молча пропускать блокирующий гейт нельзя.
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal

import pyodbc

from src.config import onec_conventions
from src.config.resolved_params import (
    STATUS_APPROVED,
    SUPPLIER_KOSTROMA_CHAIN_FACTORY,
    SUPPLIER_TOPAZ_KOYUZ,
)
from src.config.source_registry import TABLE_PLACEMENT_TURNOVERS, TABLE_RESERVE_MOVES
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause, cutoff_as_of
from src.extract.sources.balances_src import balances_params, build_balances_netto_sql
from src.models.run_metadata import PeriodParams
from src.reconcile.invariants import BalanceTerms, PublishedTerms

logger = logging.getLogger("finplan")

_EMPTY_SERIES = b"\x00" * 16


# Население блока B6: ключи снимка остатков, прошедшие фильтры заявки и номенклатуры.
# GROUP BY — обязателен: грануляция ДОЛЖНА совпадать с продуктивным CTE `ost` (Заявка × Номенклатура ×
# КлючиАналитики), иначе резерв и размещение присоединились бы к разному числу строк и тождество
# расходилось бы по причине, не имеющей отношения к корректности формул.
_POP = """pop AS (
    SELECT o.Заявка AS req, o.Номенклатура AS nom, o.КлючиАналитики AS ka,
           SUM(o.КоличествоШтЗаказ) AS zakaz, SUM(o.КоличествоШтКорректировка) AS korr,
           SUM(o.КоличествоШтСобрано) AS sobr, SUM(o.КоличествоШтОтправлено) AS otpr
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок.Итоги] o
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z0 ON z0.Ссылка = o.Заявка AND z0.Статус = ?{cut_z0}
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n ON n.Ссылка = o.Номенклатура
         AND n.ОсновнойПоставщик IN (?, ?)
    WHERE o.Период = ? AND o.AdmDeleted IS NULL
    GROUP BY o.Заявка, o.Номенклатура, o.КлючиАналитики
)"""

# Резерв независимого пересчёта. Ключ свёртки == ключ соединения == ключ населения (фича 005).
# Дублирование с `balances_src._REZ` — намеренное (независимость запросов инварианта); правка
# внесена в ОБЕ копии, потому что оставить одну на старом ключе означало бы уронить тождество по
# причине, не имеющей отношения к корректности формулы (FR-005).
#
# Мост `kamap` здесь **удалён вместе с продуктивным**. Диагностического режима у независимого члена
# нет и быть не должно: инвариант для режима `bridge` не определён (`invariant_is_defined`), поэтому
# вторая копия моста только вернула бы слепое пятно, ради устранения которого делалась фича.
_REZ = """rez AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) AS kolost
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада]
    WHERE Активность = 0x01 AND СерияНоменклатуры = ? AND AdmDeleted IS NULL{cut_rez}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0
)"""

#: Соединение резерва с населением — по естественному ключу строки.
_REZ_JOIN = "rez.req = pop.req AND rez.nom = pop.nom AND rez.ka = pop.ka"

_RZM = """rzm AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШт) AS kol, SUM(КоличествоШтСобрано) AS sob
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
    WHERE AdmDeleted IS NULL{cut_rzm}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
)"""

_OST_SUM = """
WITH {pop}
SELECT CAST(SUM(zakaz) AS numeric(38,3)) AS zakaz, CAST(SUM(korr) AS numeric(38,3)) AS korr,
       CAST(SUM(sobr) AS numeric(38,3)) AS sobr, CAST(SUM(otpr) AS numeric(38,3)) AS otpr
FROM pop
"""

_REZ_SUM = """
WITH {pop},
{rez}
SELECT CAST(COALESCE(SUM(rez.kolost), 0) AS numeric(38,3)) AS reserve
FROM pop
JOIN rez ON {rez_join}
"""

_RZM_SUM = """
WITH {pop},
{rzm}
SELECT CAST(COALESCE(SUM(COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0)), 0) AS numeric(38,3)) AS placement
FROM pop
JOIN rzm ON rzm.req = pop.req AND rzm.nom = pop.nom AND rzm.ka = pop.ka
"""

# Независимый пересчёт ПУБЛИКУЕМОГО населения (FR-037.2): те же фильтры отчёта (`Поле1 > 0`,
# ДатаАктуальности/передел/упак) и та же классификация Остатки/ОстаткиНепр, но своя реализация.
# Сравнивается с фактически опубликованными строками `#таб` — «экран == независимый пересчёт».
_PUBLISHED_SUM = """
WITH {pop},
{rez},
{rzm},
net AS (
    SELECT pop.req AS req,
           pop.zakaz - pop.korr - pop.sobr - pop.otpr
             - COALESCE(rez.kolost, 0) - (COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0)) AS pole1,
           n2.НеПроизводится AS np, n2.Освоено AS osv, n2.ВДоработке AS vd
    FROM pop
    LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n2 ON n2.Ссылка = pop.nom
    LEFT JOIN rez ON {rez_join}
    LEFT JOIN rzm ON rzm.req = pop.req AND rzm.nom = pop.nom AND rzm.ka = pop.ka
)
SELECT CASE WHEN net.np = 0x01 OR net.osv = 0x00 OR net.vd = 0x01
            THEN N'ОстаткиНепр' ELSE N'Остатки' END AS source,
       CAST(SUM(net.pole1) AS numeric(38,3)) AS qty_pcs, COUNT(*) AS rows_cnt
FROM net
JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = net.req{cut_z}
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Склады] ws ON ws.Ссылка = z.КонтрагентСклад
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] kc ON kc.Ссылка = z.КонтрагентСклад
WHERE net.pole1 > 0
  AND ( z.ДатаАктуальности > DATEADD(day, 7, ?)
        OR COALESCE(ws.Наименование, kc.Наименование) LIKE N'%передел%'
        OR COALESCE(ws.Наименование, kc.Наименование) LIKE N'%упак%' )
GROUP BY CASE WHEN net.np = 0x01 OR net.osv = 0x00 OR net.vd = 0x01
              THEN N'ОстаткиНепр' ELSE N'Остатки' END
"""

# Построчные члены тождества на ключе Заявка × Номенклатура × КлючиАналитики (FR-024a).
# Нужны потому, что блокирующий assert работает на агрегате: взаимно компенсирующиеся построчные
# ошибки на нём не видны, а молча терять эту информацию нельзя (принцип V).
# ВАЖНО: здесь `netto` выводится из тех же членов — построчная диагностика по построению не может
# ловить ошибку формулы (для этого есть агрегат с продуктивным `netto` и публикуемое население). Её
# задача — показать, ГДЕ расходится, когда агрегат уже сказал, ЧТО расходится.
_ROW_TERMS = """
WITH {pop},
{rez},
{rzm}
SELECT
    CONVERT(varchar(34), pop.req, 1) + '/' + CONVERT(varchar(34), pop.nom, 1) AS rowkey,
    CAST(pop.zakaz AS numeric(38,3)) AS zakaz, CAST(pop.korr AS numeric(38,3)) AS korr,
    CAST(pop.sobr AS numeric(38,3)) AS sobr, CAST(pop.otpr AS numeric(38,3)) AS otpr,
    CAST(COALESCE(rez.kolost, 0) AS numeric(38,3)) AS reserve,
    CAST(COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0) AS numeric(38,3)) AS placement,
    CAST(pop.zakaz - pop.korr - pop.sobr - pop.otpr
         - COALESCE(rez.kolost, 0)
         - (COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0)) AS numeric(38,3)) AS netto
FROM pop
LEFT JOIN rez ON {rez_join}
LEFT JOIN rzm ON rzm.req = pop.req AND rzm.nom = pop.nom AND rzm.ka = pop.ka
"""


def invariant_is_defined(
    *, placement_from_docs: bool, request_source: str, reserve_match: str = "ka"
) -> bool:
    """Определён ли инвариант для выбранных источников прогона (см. «Область определения»).

    `False` — независимые члены считаются по другой конфигурации, чем продуктивный путь, поэтому
    расхождение говорило бы о выборе источника, а не о дефекте формулы. Вызывающий MUST напечатать, что
    проверка не выполнялась (принцип V), а не тихо её пропустить.

    `reserve_match="bridge"` (диагностическое воспроизведение дефекта сопоставления, фича 005)
    выводит блок за область определения по той же причине: продуктивный путь намеренно считает
    заведомо неверный резерв, независимый — верный, и расхождение было бы **ожидаемым**, а не
    находкой. Ограждение обязательное: без него диагностический прогон ронял бы блокирующий assert
    и приучал бы гасить его глазами.
    """
    return request_source == "itogi" and not placement_from_docs and reserve_match == "ka"


def _pop_params() -> tuple[object, ...]:
    return (STATUS_APPROVED, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY, onec_conventions.SENTINEL_PERIOD_SQL)


def _cte(as_of_pop: datetime | None, as_of_rez: datetime | None, as_of_rzm: datetime | None) -> dict[str, str]:
    """Тексты CTE с отсечкой. Разные `as_of` у членов — только для проверки FR-024/FR-037.3.

    Отсечка таблиц, класс которых мог измениться (`rez`, `rzm`), спрашивается у реестра
    (`cutoff_as_of`) — так же, как в продуктивном пути: иначе независимый член был бы отсечён, а
    продуктивный нет, и тождество расходилось бы по причине, не имеющей отношения к корректности формул.
    Остальные (`z0`, `z`) — документы, то есть заведомо инкрементальные, и получают `as_of`
    напрямую. (`kamap` из перечня убран вместе с самим мостом — фича 005.)
    """
    return {
        "pop": _POP.format(cut_z0=as_of_clause(as_of_pop, "z0")),
        "rez": _REZ.format(cut_rez=as_of_clause(cutoff_as_of(TABLE_RESERVE_MOVES, as_of_rez), "")),
        "rzm": _RZM.format(cut_rzm=as_of_clause(cutoff_as_of(TABLE_PLACEMENT_TURNOVERS, as_of_rzm), "")),
        "rez_join": _REZ_JOIN,
    }


def fetch_row_terms(
    conn: pyodbc.Connection, as_of: datetime | None
) -> list[BalanceTerms]:
    """Построчные члены тождества для диагностики (FR-024a). Прогон не роняют."""
    rows = fetch_all(
        conn,
        _ROW_TERMS.format(**_cte(as_of, as_of, as_of)),
        (*_pop_params(), _EMPTY_SERIES),
    )
    return [
        BalanceTerms(
            block="B6",
            ordered=Decimal(r.zakaz or 0), corrected=Decimal(r.korr or 0),
            assembled=Decimal(r.sobr or 0), shipped=Decimal(r.otpr or 0),
            reserve=Decimal(r.reserve or 0), placement=Decimal(r.placement or 0),
            netto=Decimal(r.netto or 0), key=r.rowkey,
        )
        for r in rows
    ]


def fetch_balance_terms(
    conn: pyodbc.Connection,
    period: PeriodParams,
    as_of: datetime | None,
    *,
    placement_from_docs: bool = False,
    request_source: str = "itogi",
    as_of_override: dict[str, datetime | None] | None = None,
) -> BalanceTerms:
    """Члены тождества B6: независимые запросы + `netto` из продуктивного SQL (FR-037.1).

    `period` нужен, потому что продуктивный запрос параметризован периодом; население инварианта —
    **база** блока (без фильтра публикации), поэтому параметр `ДатаАктуальности` в него не входит.
    """
    over = as_of_override or {}
    as_of_ost = over.get("ost", as_of)
    as_of_rez = over.get("reserve", as_of)
    as_of_rzm = over.get("placement", as_of)
    as_of_netto = over.get("netto", as_of)

    ost = fetch_all(conn, _OST_SUM.format(**_cte(as_of_ost, as_of_ost, as_of_ost)), _pop_params())[0]
    rez = fetch_all(
        conn,
        _REZ_SUM.format(**_cte(as_of_ost, as_of_rez, as_of_rzm)),
        (*_pop_params(), _EMPTY_SERIES),
    )[0]
    rzm = fetch_all(
        conn, _RZM_SUM.format(**_cte(as_of_ost, as_of_rez, as_of_rzm)), _pop_params()
    )[0]

    netto_rows = fetch_all(
        conn,
        build_balances_netto_sql(
            as_of_netto,
            placement_from_docs=placement_from_docs,
            request_source=request_source,
            published=False,
        ),
        balances_params(
            period,
            placement_from_docs=placement_from_docs,
            request_source=request_source,
            published=False,
        ),
    )
    netto = sum((Decimal(r.netto or 0) for r in netto_rows), Decimal(0))

    terms = BalanceTerms(
        block="B6",
        ordered=Decimal(ost.zakaz or 0), corrected=Decimal(ost.korr or 0),
        assembled=Decimal(ost.sobr or 0), shipped=Decimal(ost.otpr or 0),
        netto=netto,
        reserve=Decimal(rez.reserve or 0), placement=Decimal(rzm.placement or 0),
    )
    logger.info(
        "Члены тождества B6 (база блока): заказ=%s корр=%s собрано=%s отправлено=%s резерв=%s "
        "размещение=%s нетто(продуктивный путь)=%s",
        terms.ordered, terms.corrected, terms.assembled, terms.shipped,
        terms.reserve, terms.placement, terms.netto,
    )
    return terms


def fetch_published_terms(
    conn: pyodbc.Connection,
    period: PeriodParams,
    as_of: datetime | None,
) -> tuple[PublishedTerms, ...]:
    """Независимый пересчёт ПУБЛИКУЕМОГО населения B6 по видам строк (FR-037.2).

    Сравнивается в `invariants.assert_published_identity` с суммами фактически опубликованных строк
    `#таб`. Здесь — своя реализация формулы и фильтров: только так сравнение остаётся проверкой, а не
    сверкой запроса с самим собой.
    """
    rows = fetch_all(
        conn,
        _PUBLISHED_SUM.format(**_cte(as_of, as_of, as_of), cut_z=as_of_clause(as_of, "z")),
        (*_pop_params(), _EMPTY_SERIES, period.today),
    )
    result = tuple(
        PublishedTerms(
            source=r.source, qty_pcs=Decimal(r.qty_pcs or 0), rows=int(r.rows_cnt or 0)
        )
        for r in rows
    )
    logger.info(
        "Публикуемое население B6 (независимый пересчёт): %s",
        ", ".join(f"{p.source}={p.qty_pcs} шт ({p.rows} строк)" for p in result) or "пусто",
    )
    return result
