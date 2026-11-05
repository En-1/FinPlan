"""B9a/B9b ОстатокПланов (ВыборкаЭталон.sel, стр. 793-872).

B9a: остаток размещений = размещение − собрано, масса = qty × Номенклатура.СредняяМасса.
     Период = #ФаактДатаПлан.Поле1 (LEFT JOIN, без COALESCE).
B9b: по `ОстаткиПланов.Итоги@3999` — qty = КоличествоШтКПоступлению; снимок сворачивается по
     (План, Номенклатура), как в эталоне (окно 102).

## Что изменила фича 003

1. **Удалён gate `opn`.** До фичи оба варианта B9a содержали
   `JOIN (SELECT DISTINCT План, Номенклатура FROM ОстаткиПланов.Итоги WHERE Период = @3999) opn`.
   Такого соединения **нет ни в одном авторитетном источнике**: в `ВыборкаЭталон.sel` блок B9a
   (стр. 793–838) читает `РегистрНакопления.РазмещениеВПланы` и содержит единственное
   `ЛЕВОЕ СОЕДИНЕНИЕ` — с `#ФаактДатаПлан`; в `Выборка.sql` (стр. 487–505) — то же.
   `ОстаткиПланов` встречается только в B9b. Gate был изобретением реализации этапа 2 и работал как
   механизм «планы, появившиеся после утреннего батча, молча выпадают» → занижение
   (docs/data-freshness.md, «Находка»). Удалён (FR-013, research §5).

2. **Единый срез (FR-012).** В `strict` размещение берётся из **регистра** `РазмещениеВПланы.Обороты`
   — как в эталоне. Вариант «из план-документов» (`PLAN_BALANCES_FROM_DOCS`) смешивал моменты:
   `plc` (документы, «сейчас») − `sob` (регистр, «утро»), и ошибка росла вместе со свежестью `plc`.
   Он остаётся доступным только в политике `latest` (диагностика).

## Что изменила задача Ш9

**B9a свёрнут до ключа ПОТРЕБЛЕНИЯ (`Заявка`, `Номенклатура`, `План`) ДО вычитания собранного.**
`Период` — измерение регистра `РазмещениеВПланы.Обороты`, поэтому у одного ключа лежит несколько
исторических строк. Построчное нетто их не гасило: `transform/aggregate.py` фильтрует
`КоличествоШт > 0` ДО агрегации `#таб3`, то есть строка «собрали» (отрицательная) выбрасывалась, а
«разместили» публиковалась целиком. Эталон (`Выборка.sql`, стр. 487–505) сворачивает своим
`GROUP BY` внутри блока и лишь затем попадает под тот же фильтр — у него пара гасится.
Замер A/B в одном прогоне (`as_of` 2026-09-04 09:01:43): 93 851 → **80 355 шт**,
140 139,970 → **123 502,590 г**; строк `#таб` 15 164 → 8 107. Тем же ключом свёрнут и путь
план-документов (−21 шт: `КлючиАналитики` наружу не проецируются).

Остальные блоки остаются line-level (агрегация — #таб3). Все таблицы — `AdmDeleted IS NULL`; отсечка `AdmInserted <= as_of`
применяется ко всем инкрементальным фактовым таблицам, но НЕ к снимку `ОстаткиПланов.Итоги`
(обнулила бы его целиком — см. `src/config/source_registry.py::SourceTable.cutoff`).
Источник 'ОстатокПланов' → Биром=1 всегда → сверяется напрямую.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import pyodbc

from src.config import onec_conventions
from src.config.source_registry import TABLE_PLACEMENT_TURNOVERS
from src.config.resolved_params import (
    ANALYTIC_GROUP_CHAINS,
    ANALYTIC_GROUP_SILVER_CHAINS,
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_STATE_CLOSED,
    PLAN_TYPE_WAREHOUSE_14,
    PROP_PLAN_DATE_MARK,
)
from src.config.onec_conventions import min_real_date_sql
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause, cutoff_as_of
from src.extract.sources.fact_plan import (
    FDP_DUP_GUARD_SELECT,
    assert_fdp_unique_per_plan,
)
from src.models.run_metadata import PeriodParams
from src.models.tab_row import TabRow

logger = logging.getLogger("finplan")


#: Блоки, которые этот модуль обязан переписать в КАЖДОМ прогоне — независимо от того, дали они
#: строки или нет. Список закрытый: перепись без блока молчит ровно так же, как отсутствующий блок.
DECLARED_BLOCKS: tuple[str, ...] = ("B9a", "B9b")


@dataclass(frozen=True)
class BlockCensus:
    """Перепись блока: сколько строк блок ДАЛ в этом прогоне.

    Существует затем, что «блок дал ноль» и «блока нет» снаружи неотличимы (окно 102): B9b
    возвращает пустой список, его строки просто не появляются в `#таб`, и молчание читается как
    отсутствие. Перепись делает ноль ЯВЛЕНИЕМ: блок назван, число названо, `empty` отвечает на
    вопрос прямо. Признак проверяется тестом (`tests/unit/test_b9b_granularity.py`), а не читается
    человеком в логе.

    `zero_mass_rows` (окно 133, А2, реестр B9a/П10): сколько строк блока получили массу 0 из-за
    NULL `qty_mass` (замена 121-А3 `zero_mass_rows` — значение не меняется, подстановка видна).
    """

    block: str
    rows: int
    zero_mass_rows: int = 0

    @property
    def empty(self) -> bool:
        """Блок отработал и вернул ноль строк."""
        return self.rows == 0


@dataclass(frozen=True)
class PlanBalances:
    """Строки блоков B9a/B9b вместе с переписью обоих блоков."""

    rows: list[TabRow]
    census: tuple[BlockCensus, ...]

    def __post_init__(self) -> None:
        named = tuple(c.block for c in self.census)
        if named != DECLARED_BLOCKS:
            raise ValueError(
                f"перепись назвала блоки {named}, объявлены {DECLARED_BLOCKS}. Пропущенный в "
                "переписи блок снаружи неотличим от блока, которого нет, — ради этого различия "
                "перепись и существует."
            )


# Общая CTE периода (#ФаактДатаПлан) — одинакова для обоих вариантов B9a.
#
# `CASE WHEN tp.ЗначениеОснования_T >= {min_real_date}` — граница «нулевой даты» 1С
# (`src/config/onec_conventions.py`), та же, что у правила `period` захвата. До задачи П1 в SQL её не
# было: заглушка `1753-01-01` давала формально валидный `period_field` (46 строк по свойству «дата
# плана», замер 2026-09-05), и до блоков они не доходили только из-за окна `pl0.Дата > @Дата1 − 2 мес`.
#
# Текст СОВПАДАЕТ с `fact_plan._CTE` дословно — это единица `period-plan-date-attribute` реестра
# копий (`tests/support/mutations.py`), и правка обязана ложиться в обе копии сразу.
_FDP = """fdp AS (
    SELECT dr.ДокументОснование AS plan_ref,
           CASE WHEN tp.ЗначениеОснования_T >= {min_real_date}
                THEN CAST(DATEADD(month, DATEDIFF(month, 0, tp.ЗначениеОснования_T), 0) AS date) END AS period_field
    FROM bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов_ДополнительныеРеквизиты] tp
    JOIN bigsoft5_bi_storage.dbo.[Справочники.ДополнительныеРеквизитыДокументов] dr ON dr.Ссылка = tp.Ссылка
    JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl0 ON pl0.Ссылка = dr.ДокументОснование
         AND pl0.Дата > DATEADD(month, -2, ?) AND pl0.Проведен = 0x01
    WHERE tp.СвойствоОснования = ? AND tp.AdmDeleted IS NULL{cut_fdp}
)"""

# Размещение из ПЛАН-ДОКУМЕНТОВ. Ключ свёртки — ключ ПОТРЕБЛЕНИЯ (Заявка, Номенклатура, План);
# `КлючиАналитики` наружу не проецируется и из ключа убран задачей Ш9 (см. `_RZM_NETTO`).
_B9A_PLC = """plc AS (
    SELECT pt.Заявка AS req, pt.Номенклатура AS nom, pt.Ссылка AS plan_ref,
           SUM(pt.КоличествоШт - pt.КоличествоШтБрак) AS kol
    FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt
    JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = pt.Ссылка
         AND pl.Проведен = 0x01 AND pl.Дата > ? AND pl.СостояниеПлана <> ?
         AND pl.ДатаОкончанияОтгрузки >= DATEADD(day, -1, ?) AND pl.Номер > 10000
         AND pl.Организация IN (?, ?) AND pl.ВидПлана <> ?
    WHERE pt.AdmDeleted IS NULL{cut_plc}
    GROUP BY pt.Заявка, pt.Номенклатура, pt.Ссылка
)"""

# Собрано из регистра — вычитаемый член пути план-документов. Тот же ключ потребления, что у `plc`.
_B9A_SOB = """sob AS (
    SELECT Заявка AS req, Номенклатура AS nom, План AS plan_ref,
           SUM(КоличествоШтСобрано) AS sob
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
    WHERE AdmDeleted IS NULL{cut_sob}
    GROUP BY Заявка, Номенклатура, План
)"""

# B9a — размещение из ПЛАН-ДОКУМЕНТОВ (КолШт − Брак), собрано из регистра. Только для latest.
_B9A_DOCS = """
WITH """ + _FDP + """,
""" + _B9A_PLC + """,
""" + _B9A_SOB + """
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(plc.kol - COALESCE(sob.sob, 0) AS numeric(38,3)) AS qty_pcs,
    CAST((plc.kol - COALESCE(sob.sob, 0)) * nom.СредняяМасса AS numeric(38,3)) AS qty_mass,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    plc.req AS request_ref,
    plc.plan_ref AS plan_ref,
    z.КонтрагентСклад AS cw_ref,
    z.ДатаАктуальности AS actuality_date,
    plc.nom AS nomenclature_ref,
    fdp.period_field AS period
FROM plc
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = plc.nom
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = plc.req{cut_z}
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
LEFT JOIN fdp ON fdp.plan_ref = plc.plan_ref
LEFT JOIN sob ON sob.req = plc.req AND sob.nom = plc.nom AND sob.plan_ref = plc.plan_ref
"""

# Свёртка регистра размещений в НЕТТО по ключу ПОТРЕБЛЕНИЯ — предмет задачи Ш9.
#
# `Период` — измерение регистра, поэтому у одного ключа потребления лежит несколько исторических
# строк: «разместили» в августе, «собрали» в сентябре. До Ш9 нетто считалось ПОСТРОЧНО, и пара друг
# друга не гасила: `transform/aggregate.py` фильтрует `КоличествоШт > 0` ДО агрегации `#таб3`, то
# есть отрицательная строка «собрали» выбрасывалась, а положительная «разместили» публиковалась
# целиком. Замер 2026-09-04 (`as_of` 09:01:43): 12 371 построчная строка давала 93 851 шт против
# 80 355 шт на 6 508 ключах после свёртки; на одном ключе — 978 против 4 (заявка СЛ00056207,
# план 436802). Эталон (`Выборка.sql`, B9a) сворачивает своим `GROUP BY` внутри блока и лишь затем
# попадает под фильтр `> 0` — у него пара гасится.
#
# Ключ — ровно ключ ПОТРЕБЛЕНИЯ: наружу проецируются `Заявка`, `Номенклатура`, `План`, а все прочие
# колонки вывода функционально от них зависят (атрибуты заявки, номенклатуры, периода плана).
# `КлючиАналитики` в ключ НЕ входит: наружу она не проецируется, а свёртка по ней оставила бы
# остаточные отрицательные строки в том же фильтре `> 0` (замер: +21 шт, 10 775 строк против 6 508).
# `Период` регистра не входит по той же причине — гашение пары и есть предмет правки.
#
# Отсечка к регистру не применяется (upsert-агрегат, решает реестр источников) — плейсхолдер оставлен
# затем, чтобы решение реестра было видно в тексте, а не додумывалось.
_RZM_NETTO = """rzm AS (
    SELECT Заявка AS req, Номенклатура AS nom, План AS plan_ref,
           SUM(КоличествоШт - КоличествоШтСобрано) AS kol
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
    WHERE AdmDeleted IS NULL{cut_rzm}
    GROUP BY Заявка, Номенклатура, План
)"""

# B9a — размещение из регистра РазмещениеВПланы.Обороты (ЭТАЛОННОЕ поведение, strict).
#
# `LEFT JOIN fdp` оставлен ВНЕ свёртки: размножения он не даёт — замер 2026-09-04 даёт 6 899 строк
# `fdp` на 6 899 планов, планов с более чем одной строкой 0, с более чем одним различным
# `period_field` 0. Однозначность зафиксирована утверждением приёмочного теста, а не предположением.
_B9A_REG = """
WITH """ + _FDP + """,
""" + _RZM_NETTO + """
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(ob.kol AS numeric(38,3)) AS qty_pcs,
    CAST(ob.kol * nom.СредняяМасса AS numeric(38,3)) AS qty_mass,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    ob.req AS request_ref,
    ob.plan_ref AS plan_ref,
    z.КонтрагентСклад AS cw_ref,
    z.ДатаАктуальности AS actuality_date,
    ob.nom AS nomenclature_ref,
    fdp.period_field AS period
FROM rzm ob
JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = ob.plan_ref
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = ob.nom
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
LEFT JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = ob.req{cut_z}
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
LEFT JOIN fdp ON fdp.plan_ref = ob.plan_ref
WHERE pl.ДатаОкончанияОтгрузки >= DATEADD(day, -1, ?)
  AND pl.Номер > 10000 AND pl.Организация IN (?, ?) AND pl.ВидПлана <> ?{cut_pl}
"""

# Свёртка снимка по ключу (План, Номенклатура) — форма эталона (`Выборка.sql`, стр. 512-516:
# `SELECT План, Номенклатура, SUM(КоличествоШтКПоступлению) … GROUP BY План, Номенклатура`).
#
# **Почему это правка, а не косметика (окно 102).** У снимка `.Итоги` ключом единственности является
# не `(План, Номенклатура)`, а более широкий ключ измерений регистра: замер 2026-09-05 даёт 373 845
# ключей `(План, Номенклатура)` при `Период = @ЕДата`, из них 40 881 (10,9 %) лежат более чем одной
# строкой, максимум — 105 строк на ключе `План 0x83EE00155D04191011EC6259C8F9B81B` /
# `Номенклатура 0x83EE00155D04191011EC62586552F032` (сумма ресурса по нему = 0). Без свёртки блок
# публиковал бы 105 строк там, где эталон публикует одну, и знакопеременные строки не гасили бы друг
# друга: `transform/aggregate.py` фильтрует `КоличествоШт > 0` ДО агрегации `#таб3` — тот же
# механизм, что и в B9a (задача Ш9). Сегодня Δ = 0 по построению: население блока пусто (см. шапку
# `_B9B`), — то есть мина не стреляет только потому, что стрелять не по чему.
#
# `AdmDeleted IS NULL` переехал ВНУТРЬ свёртки: после агрегации этой колонки не существует, а
# фильтровать мягко удалённые строки надо ДО суммирования. Эталон фильтра не содержит — он читает
# сторону 1С, где мягко удалённых строк нет; это BI-специфика, а не расхождение порта.
#
# Отсечка к снимку НЕ применяется (обнулила бы его) — решает реестр источников.
_B9B_SNAPSHOT = """opn AS (
    SELECT План, Номенклатура, SUM(КоличествоШтКПоступлению) AS КоличествоШтКПоступлению
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиПланов.Итоги]
    WHERE Период = ? AND AdmDeleted IS NULL
    GROUP BY План, Номенклатура
)"""

# B9b — снимок ОстаткиПланов.Итоги@3999 по планам вида «на склад 14».
#
# **Население блока пусто, и это свойство ДАННЫХ, а не порта (диагноз окна 102, гипотеза «б» —
# мёртвая ветка эталона).** Замеры 2026-09-05: в `РегистрыНакопления.ОстаткиПланов.Итоги` нет НИ
# ОДНОЙ строки по планам вида «на склад 14» — ни в одном периоде, без фильтров по дате, организации
# и `AdmDeleted` (0 строк, 0 планов, `MIN/MAX(Период) = NULL`); то же и у соседнего вида
# «на склад 14 СЛ». При этом GUID вида разрешён так же, как в эталоне (`Выборка.sql:66-67`
# резолвит `Справочники.КлассификаторВидовПланов` по точному наименованию `на склад 14` →
# `0x94150025904C71D711E42E75214C6B1D`), планов такого вида 3 134 и они живые
# (`MAX(pl.Дата) = 2026-09-07`). Таблицы движений регистра в BI нет вовсе — реплицируется только `.Итоги`, то есть
# эталонный запрос на этих данных дал бы ровно тот же ноль.
_B9B = """
WITH """ + _B9B_SNAPSHOT + """
SELECT
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(op.КоличествоШтКПоступлению AS numeric(38,3)) AS qty_pcs,
    CAST(op.КоличествоШтКПоступлению * nom.СредняяМасса AS numeric(38,3)) AS qty_mass,
    op.Номенклатура AS nomenclature_ref,
    -- Период B9b целиком из плана — это тот же третий уровень правила `period`, что и в
    -- `fact_plan._B1_SELECT` и в `grains.resolve_period`. Граница «нулевой даты» у всех одна.
    CASE WHEN pl.ДатаОкончанияОтгрузки >= {min_real_date}
         THEN CAST(DATEADD(month, DATEDIFF(month, 0, pl.ДатаОкончанияОтгрузки), 0) AS date) END AS period
FROM opn op
JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = op.План
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] nom ON nom.Ссылка = op.Номенклатура
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = nom.НоменклатурнаяГруппа
WHERE pl.ДатаОкончанияОтгрузки >= ? AND pl.Номер > 10000
  AND pl.ВидПлана = ? AND ng.АналитическаяГруппа = ?
  AND ( pl.Организация = ? OR (pl.Организация = ? AND ng.АналитическаяГруппа = ?) ){cut_b9b}
"""


def build_b9a_sql(as_of: datetime | None, *, from_docs: bool) -> str:
    """Собрать SQL блока B9a под выбранный источник размещения и отсечку (вынесено для тестов)."""
    # `РазмещениеВПланы.Обороты` — upsert-агрегат, отсечка к нему не применяется (решает реестр).
    # Шапка плана (`pl`) — обычный документ, её отсечка остаётся.
    placement_cut = cutoff_as_of(TABLE_PLACEMENT_TURNOVERS, as_of)
    if from_docs:
        return _B9A_DOCS.format(
            min_real_date=min_real_date_sql(),
            cut_fdp=as_of_clause(as_of, "tp", "dr", "pl0"),
            cut_plc=as_of_clause(as_of, "pt", "pl"),
            cut_sob=as_of_clause(placement_cut, ""),
            cut_z=as_of_clause(as_of, "z"),
        )
    return _B9A_REG.format(
        min_real_date=min_real_date_sql(),
        cut_fdp=as_of_clause(as_of, "tp", "dr", "pl0"),
        # Отсечка регистра — ВНУТРИ свёртки, отсечка шапки плана — во внешнем `WHERE`: одна строка
        # `cut_reg` на оба места сложила бы условия двух разных таблиц в один плейсхолдер.
        cut_rzm=as_of_clause(placement_cut, ""),
        cut_pl=as_of_clause(as_of, "pl"),
        cut_z=as_of_clause(as_of, "z"),
    )


def build_b9b_sql(as_of: datetime | None) -> str:
    """Собрать SQL блока B9b под отсечку.

    Вынесено задачей П1 по той же причине, что и `build_b9a_sql`: текст обязан быть доступен тесту
    отдельно от исполнения запроса. Иначе выражение периода — вторая запись правила `period` — было
    бы проверяемо только прогоном к живой БД, то есть не проверяемо в наборе кода вовсе.
    """
    return _B9B.format(
        min_real_date=min_real_date_sql(),
        cut_b9b=as_of_clause(as_of, "pl"),
    )


def b9a_params(period: PeriodParams, *, from_docs: bool) -> tuple[object, ...]:
    """Значения, связываемые с `?` блока B9a, — РОВНО в порядке появления в тексте.

    Вынесено задачей Ш9: структурный гейт сверяет ЗНАЧЕНИЯ объявленных параметров, но порядок
    связывания не читает (объявленный предел, принцип V). Значит порядок обязан проверяться тестом,
    а для этого он должен быть доступен отдельно от исполнения запроса
    (`tests/unit/test_b9a_granularity.py::test_binding_of_the_run_parameters`).
    """
    if from_docs:
        return (
            period.date1, PROP_PLAN_DATE_MARK,                 # fdp
            period.shipping_end1, PLAN_STATE_CLOSED,           # plc: Дата>@ДОО1, СостояниеПлана<>Закрыт
            period.today,                                      # plc: ДатаОкончанияОтгрузки>=ТД-1
            ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT, PLAN_TYPE_WAREHOUSE_14,  # plc: Организация, ВидПлана<>14
        )
    return (
        period.date1, PROP_PLAN_DATE_MARK,                 # fdp
        period.today, ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT, PLAN_TYPE_WAREHOUSE_14,  # WHERE
    )


def b9b_params(period: PeriodParams) -> tuple[object, ...]:
    """Значения, связываемые с `?` блока B9b, — РОВНО в порядке появления в тексте.

    Вынесено окном 102 по той же причине, что и `b9a_params`: структурный гейт сверяет ЗНАЧЕНИЯ
    объявленных параметров, но порядок связывания не читает (объявленный предел, принцип V). Первым
    идёт `?` свёртки (`Период = ?` внутри CTE `opn`), затем шесть `?` внешнего запроса.
    """
    return (
        onec_conventions.SENTINEL_PERIOD_SQL,        # opn: Период = ? (сентинель текущих итогов)
        period.today,                                # pl.ДатаОкончанияОтгрузки >= ?
        PLAN_TYPE_WAREHOUSE_14,                      # pl.ВидПлана = ?
        ANALYTIC_GROUP_CHAINS,                       # ng.АналитическаяГруппа = ?
        ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT,          # pl.Организация = ? OR (pl.Организация = ?
        ANALYTIC_GROUP_SILVER_CHAINS,                #   AND ng.АналитическаяГруппа = ?)
    )


def _fdp_guard_sql(as_of: datetime | None) -> str:
    """Guard-запрос уникальности `fdp` для веток B9a (В1, окно 131).

    Собирается из СВОЕЙ копии CTE (`_FDP`), а не из `fact_plan._CTE`: guard обязан проверять ту
    строку населения, к которой присоединяются ветки B9a. Хвост — общая единственная копия
    `FDP_DUP_GUARD_SELECT` (владелец текста — `fact_plan`).
    """
    return "WITH " + _FDP.format(
        cut_fdp=as_of_clause(as_of, "tp", "dr", "pl0"),
        min_real_date=min_real_date_sql(),
    ) + FDP_DUP_GUARD_SELECT


def fetch_plan_balances(
    conn: pyodbc.Connection,
    period: PeriodParams,
    as_of: datetime | None = None,
    *,
    placement_from_docs: bool = False,
) -> PlanBalances:
    """Строки блоков B9a/B9b и перепись обоих: пустой блок обязан быть отличим от блока, которого нет."""
    # В1 (окно 131): guard ДО запроса B9a — обе ветки (регистр и план-документы) присоединяют `fdp`,
    # размножение обязано отказать прогон, а не молча завысить суммы. B9b `fdp` не использует.
    assert_fdp_unique_per_plan(conn, _fdp_guard_sql(as_of), period)
    result: list[TabRow] = []

    b9a_sql = build_b9a_sql(as_of, from_docs=placement_from_docs)
    b9a = fetch_all(conn, b9a_sql, b9a_params(period, from_docs=placement_from_docs))
    for r in b9a:
        result.append(TabRow(
            source="ОстатокПланов",
            qty_pcs=Decimal(r.qty_pcs), qty=Decimal(r.qty_mass) if r.qty_mass is not None else Decimal(0),
            reserve=None, contract_type_ref=r.contract_type_ref, analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref, period=r.period, request_ref=r.request_ref, plan_ref=r.plan_ref,
            warehouse_sender_ref=None, auto_placement=r.auto_placement, auto_reservation=r.auto_reservation,
            cw_channel_ref=r.cw_ref, cw_field3_ref=r.cw_ref, actuality_date=r.actuality_date,
        ))

    b9b = fetch_all(conn, build_b9b_sql(as_of), b9b_params(period))
    for r in b9b:
        result.append(TabRow(
            source="ОстатокПланов",
            qty_pcs=Decimal(r.qty_pcs), qty=Decimal(r.qty_mass) if r.qty_mass is not None else Decimal(0),
            reserve=None, contract_type_ref=None, analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref, period=r.period, request_ref=None, plan_ref=None,
            warehouse_sender_ref=None, auto_placement=None, auto_reservation=None,
            cw_channel_ref=None, cw_field3_ref=None, actuality_date=None,
        ))

    # А2 (окно 133, B9a/П10): NULL-масса → 0 остаётся (значение мер не меняется, замер 116: 0 таких
    # строк на моменте), но получает счётчик в переписи блоков (прецедент 121-А3 `zero_mass_rows`).
    census = (
        BlockCensus("B9a", len(b9a), sum(1 for r in b9a if r.qty_mass is None)),
        BlockCensus("B9b", len(b9b), sum(1 for r in b9b if r.qty_mass is None)),
    )
    logger.info("B9a/B9b ОстатокПланов: строк #таб=%d (B9a=%d, B9b=%d, размещение из %s), "
                "zero_mass_rows: B9a=%d, B9b=%d",
                len(result), len(b9a), len(b9b),
                "план-документов" if placement_from_docs else "регистра",
                census[0].zero_mass_rows, census[1].zero_mass_rows)
    return PlanBalances(rows=result, census=census)
