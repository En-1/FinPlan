"""B6 Остатки заявок — строки #таб (ВыборкаЭталон.sel, стр. 599-732).

Нетто (Поле1) на грануляции Заявка+Номенклатура+КлючиАналитики:
  Поле1 = Заказ − Корректировка − Собрано − Отправлено − резерв − (размещение − собрано_размещения)

## Резерв (фича 003, FR-006/FR-007)

Источник — **движения** `РегистрыНакопления.РезервированиеТоваровСоСклада`:
`SUM(±КоличествоШт)` со знаком по `ВидДвижения` (0 приход, 1 расход), `Активность = 0x01`,
`СерияНоменклатуры = @СерияНом`, отсечка по `AdmInserted <= as_of`, ключ
**Заявка+Номенклатура+КлючиАналитики**, `HAVING SUM(...) > 0` на том же ключе.

### Ключ сопоставления резерва (фича 005)

Прежде резерв присоединялся через мост `kamap`: `КлючиАналитики → MIN(ИДХарактеристики),
MIN(ПартияГарнитурНомер)`. Это **«нарушение гранулярности», форма (а)** (конституция 1.6.0,
принцип X): соединение по ключу, не являющемуся ключом единственности источника.

Замер (specs/005-*/research.md, `as_of = 2026-08-26T09:02:17`) показал, в какую сторону сломано:
прямая проекция `(Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер) → КлючиАналитики`
неоднозначна в 0,013 % ключей, **обратная — в 7,35 %**. Мост брал `MIN` именно в обратной,
неопределённой стороне, и группировал только по `КлючиАналитики` — то есть выбирал представителя
глобально по таблице, вне заявки. Следствие: у одной строки вычитался чужой резерв, у другой не
вычитался свой (190 ключей из 36 200; на публикуемом населении сдвиг ±1 шт при нулевом итоге —
ошибки взаимно гасятся в агрегате, но не по отдельной заявке).

Регистр резервирования **содержит** `КлючиАналитики` (`binary(16) NOT NULL`), а его семантика
подтверждена пообъектно: 9 039 совпадений из 9 055 сопоставленных ключей, все 16 расхождений —
одна объяснённая категория «резерв на аналитику, которой в позициях заявки уже нет». Поэтому
посредник не нужен, и путь по умолчанию соединяет напрямую.

Мост сохранён **только** как диагностический режим `reserve_match="bridge"` — см. `_REZ_BRIDGE`.

Прежний источник `РезервированиеТоваровСоСклада.Итоги` **удалён навсегда**: он содержит данные
2023-09-24 (три независимых замера), ключи заявок 2026 в нём отсутствуют, поэтому резерв вычитался
фактически как ноль. Замер вклада (specs/003-*/research.md §3): резерв затрагивает 935 из 4 323 заявок
и уменьшает нетто примерно на 12 % (28 390 из 232 789 шт) — то есть дефект реальный, но расхождение
B6 ≈ 2× с 1С-golden он **не объясняет** (прежняя гипотеза docs/data-freshness.md по величине не
подтвердилась).

Вывод резерва «из документов-регистраторов» **не реализуется**: 41 % расхода приходится на
`Регистратор_TRef = 0x00002F31` — тип документа, не синхронизированный в BI (research §2), поэтому
обязательная сверка REQ-2 не сошлась бы by design.

## Источник остатков заявок (`REQUEST_BALANCES_SOURCE`, FR-010/FR-011)

- `itogi` (по умолчанию) — снимок `ОстаткиЗаявок.Итоги@3999`. Выбран по результату **обязательной**
  сверки REQ-3, а не по инерции: по общим ключам движения совпадают со снимком в 98,53 % случаев, но
  содержат +43 762 ключа исторического хвоста, из-за чего нетто по движениям 483 225 против 233 425
  (2,07 ×). Правило REQ-3 «не совпало → не внедрять» → переход заблокирован (research §4).
- `moves` — только диагностика (воспроизводит замер).
- `itogi_plus_delta` — снимок + движения, загруженные ПОСЛЕ снимка (аналог виртуальной `.Остатки`
  в 1С). Задел: в `strict` выигрыша не даёт, т.к. `as_of` и так опущен до утреннего батча.

## Размещение (FR-012)

В `strict` источник — **регистр** `РазмещениеВПланы.Обороты` (как в эталоне: `.sel` стр. 681,
`Выборка.sql` стр. 494). Вариант «из план-документов» (`PLAN_BALANCES_FROM_DOCS`) остаётся только для
`latest`/диагностики: он смешивает срезы (`plc` «сейчас» − `sob` «утро»), и ошибка растёт вместе со
свежестью `plc` (docs/data-freshness.md, правило 7).

СрМ = ЕСЛИ Σ(Заявка.Товары.КоличествоШт)>0 ТО Σ(Количество)/Σ(КоличествоШт) ИНАЧЕ Номенклатура.СредняяМасса.
WHERE Поле1>0 И (ДатаАктуальности > ТД+7дн ИЛИ КС.Наим ПОДОБНО %передел%/%упак%).
Тип строки: ОстаткиНепр если НеПроизводится/¬Освоено/ВДоработке, иначе Остатки.

Все таблицы — `AdmDeleted IS NULL`.

## Отсечка (конституция 1.4.0)

Ось отсечки — **создание строки**: `AdmInserted <= as_of`. Строка, созданная до `as_of` и изменённая
после, включается с текущими значениями; прежняя ось `COALESCE(AdmUpdated, …)` отменена (она резала по
факту касания и теряла факты). Единая точка — `src/db/cutoff.py`.

Отсечка применяется только к **инкрементальным** таблицам. НЕ применяется:
* к снимку `ОстаткиЗаявок.Итоги` — обнулила бы его целиком;
* к **upsert-агрегату** `РазмещениеВПланы.Обороты` — прошлых значений его бакетов в BI нет, и отсечка не
  откатывает состояние, а урезает вычитаемое строже уменьшаемого (замерено: +1 371 шт роста B6).

Решение принимает РЕЕСТР: `cutoff_as_of(<таблица>, as_of)`; вручную по месту отсечка не навешивается —
см. `src/config/source_registry.py::SourceTable.cutoff`.
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import cast

import pyodbc

from src.config import onec_conventions
from src.config.source_registry import TABLE_PLACEMENT_TURNOVERS, TABLE_RESERVE_MOVES
from src.config.resolved_params import (
    PLAN_STATE_CLOSED,
    RESERVE_MATCH_MODES,
    STATUS_APPROVED,
    SUPPLIER_KOSTROMA_CHAIN_FACTORY,
    SUPPLIER_TOPAZ_KOYUZ,
)
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause, cutoff_as_of
from src.models.run_metadata import PeriodParams
from src.models.tab_row import SourceKind, TabRow

logger = logging.getLogger("finplan")

_EMPTY_SERIES = b"\x00" * 16


_ITOGI = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок.Итоги]"
_MOVES = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок]"

# --- Резерв: движения регистра со знаком по ВидДвижения (FR-007) -----------------------------------
#
# Ключ свёртки == ключ соединения == ключ строки блока (фича 005, FR-001/FR-002). Регистр
# резервирования СОДЕРЖИТ `КлючиАналитики`, поэтому посредник не нужен: соединяем по естественному
# ключу строки, как это делает эталон `.sel` против `.Итоги`.
#
# `HAVING > 0` стоит на ТОМ ЖЕ ключе, что и `GROUP BY` (D2). Прежняя редакция отсекала знак на
# «узком» ключе — ДО сведения к `КлючиАналитики`, из-за чего компенсирующие пары между
# характеристиками внутри одного ключа не схлопывались перед проверкой.
_REZ = """rez AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) AS kolost
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада]
    WHERE Активность = 0x01 AND СерияНоменклатуры = ? AND AdmDeleted IS NULL{cut}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0
)"""

_REZ_JOIN = "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka"

# --- Диагностический режим `bridge`: воспроизведение ИЗВЕСТНОГО ДЕФЕКТА (FR-013) --------------------
#
# Это НЕ альтернативная семантика и не «второй источник» — это буквальное воспроизведение дефекта
# сопоставления, существующее ради одного: снять «до/после» на ОДНОМ `as_of` в одном прогоне (FR-010).
# Сравнение с числами прошлых дней измерило бы дрейф BI, а не эффект правки.
#
# Почему это дефект (замер specs/005-*/research.md §1, на 2026-08-26):
#   (Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер) → КлючиАналитики
#       неоднозначно в     0,013 % ключей (25 516 417 всего) — практически функция;
#   (Заявка, Номенклатура, КлючиАналитики) → (ИДХарактеристики, ПартияГарнитурНомер)
#       неоднозначно в      7,35 % ключей (21 630 349 всего) — функцией НЕ является.
# Мост берёт `MIN` именно во второй, неопределённой стороне, причём группирует ТОЛЬКО по
# `КлючиАналитики` — представитель выбирается глобально по всей таблице, вне заявки.
# Класс — «нарушение гранулярности», форма (а) (конституция 1.6.0, принцип X).
#
# Ограждения: не по умолчанию, публиковать отчёт в этом режиме запрещено (`src/cli.py`), блок выходит
# за область определения инварианта (`invariant_is_defined`).
_REZ_BRIDGE = """rez AS (
    SELECT Заявка AS req, Номенклатура AS nom, ИДХарактеристики AS idh, ПартияГарнитурНомер AS pgn,
           SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) AS kolost
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада]
    WHERE Активность = 0x01 AND СерияНоменклатуры = ? AND AdmDeleted IS NULL{cut}
    GROUP BY Заявка, Номенклатура, ИДХарактеристики, ПартияГарнитурНомер
    HAVING SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END) > 0
)"""

_KAMAP_BRIDGE = """kamap AS (
    SELECT КлючиАналитики AS ka, MIN(ИДХарактеристики) AS idh, MIN(ПартияГарнитурНомер) AS pgn
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары]
    WHERE AdmDeleted IS NULL{cut_kamap}
    GROUP BY КлючиАналитики
),
"""

_REZ_JOIN_BRIDGE = (
    "LEFT JOIN kamap km ON km.ka = o.ka\n"
    "    LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom "
    "AND rez.idh = km.idh AND rez.pgn = km.pgn"
)


# --- Остатки заявок: три источника (FR-010/FR-011) -------------------------------------------------
_OST_ITOGI = f"""ost AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШтЗаказ) AS zakaz, SUM(КоличествоШтКорректировка) AS korr,
           SUM(КоличествоШтСобрано) AS sobr, SUM(КоличествоШтОтправлено) AS otpr
    FROM {_ITOGI}
    WHERE Период = ? AND AdmDeleted IS NULL
    GROUP BY Заявка, Номенклатура, КлючиАналитики
)"""

_OST_MOVES = f"""ost AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШтЗаказ) AS zakaz, SUM(КоличествоШтКорректировка) AS korr,
           SUM(КоличествоШтСобрано) AS sobr, SUM(КоличествоШтОтправлено) AS otpr
    FROM {_MOVES}
    WHERE Активность = 0x01 AND AdmDeleted IS NULL{{cut}}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
)"""

# Снимок + накат движений, загруженных ПОСЛЕ снимка (аналог виртуальной .Остатки в 1С).
_OST_ITOGI_PLUS_DELTA = f"""ost AS (
    SELECT req, nom, ka, SUM(zakaz) AS zakaz, SUM(korr) AS korr, SUM(sobr) AS sobr, SUM(otpr) AS otpr
    FROM (
        SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
               КоличествоШтЗаказ AS zakaz, КоличествоШтКорректировка AS korr,
               КоличествоШтСобрано AS sobr, КоличествоШтОтправлено AS otpr
        FROM {_ITOGI}
        WHERE Период = ? AND AdmDeleted IS NULL
        UNION ALL
        SELECT Заявка, Номенклатура, КлючиАналитики,
               КоличествоШтЗаказ, КоличествоШтКорректировка,
               КоличествоШтСобрано, КоличествоШтОтправлено
        FROM {_MOVES}
        WHERE Активность = 0x01 AND AdmDeleted IS NULL
          AND AdmInserted > (SELECT MAX(AdmInserted) FROM {_ITOGI}){{cut}}
    ) u
    GROUP BY req, nom, ka
)"""

# --- Размещение: из план-документов (только latest/диагностика) ------------------------------------
_RZM_DOCS = """rzm AS (
    SELECT p.req AS req, p.nom AS nom, p.ka AS ka, p.kol AS kol, COALESCE(s.sob, 0) AS sob
    FROM (
        SELECT pt.Заявка AS req, pt.Номенклатура AS nom, pt.КлючиАналитики AS ka,
               SUM(pt.КоличествоШт - pt.КоличествоШтБрак) AS kol
        FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt
        JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = pt.Ссылка
             AND pl.Проведен = 0x01 AND pl.Дата > ? AND pl.СостояниеПлана <> ?
        WHERE pt.AdmDeleted IS NULL{cut_docs}
        GROUP BY pt.Заявка, pt.Номенклатура, pt.КлючиАналитики
    ) p
    LEFT JOIN (
        SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka, SUM(КоличествоШтСобрано) AS sob
        FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
        WHERE AdmDeleted IS NULL{cut_reg}
        GROUP BY Заявка, Номенклатура, КлючиАналитики
    ) s ON s.req = p.req AND s.nom = p.nom AND s.ka = p.ka
)"""

# --- Размещение: из регистра (эталонное поведение, используется в strict) --------------------------
_RZM_REG = """rzm AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШт) AS kol, SUM(КоличествоШтСобрано) AS sob
    FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РазмещениеВПланы.Обороты]
    WHERE AdmDeleted IS NULL{cut_reg}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
)"""

_SQL_TEMPLATE = """
WITH {rez_cte},
{kamap_cte}{rzm_cte},
{ost_cte},
zt AS (
    SELECT Ссылка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШт) AS zqty, SUM(Количество) AS zmass
    FROM bigsoft5_bi_storage.dbo.[Документы.Заявка.Товары]
    WHERE AdmDeleted IS NULL{cut_zt}
    GROUP BY Ссылка, Номенклатура, КлючиАналитики
),
netto AS (
    SELECT
        o.req AS req, o.nom AS nom, o.ka AS ka,
        o.zakaz - o.korr - o.sobr - o.otpr
          - COALESCE(rez.kolost, 0) - (COALESCE(rzm.kol, 0) - COALESCE(rzm.sob, 0)) AS pole1,
        CASE WHEN COALESCE(zt.zqty, 0) > 0
             THEN CAST(zt.zmass / zt.zqty AS numeric(10,3))
             ELSE n.СредняяМасса END AS srm,
        n.НеПроизводится AS not_produced, n.Освоено AS mastered, n.ВДоработке AS in_refine,
        n.НоменклатурнаяГруппа AS nom_group
    FROM ost o
    JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z0 ON z0.Ссылка = o.req AND z0.Статус = ?{cut_z0}
    JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n ON n.Ссылка = o.nom
         AND n.ОсновнойПоставщик IN (?, ?)
    {rez_join}
    LEFT JOIN rzm ON rzm.req = o.req AND rzm.nom = o.nom AND rzm.ka = o.ka
    LEFT JOIN zt ON zt.req = o.req AND zt.nom = o.nom AND zt.ka = o.ka
),
pub AS (
SELECT
    dc.ВидДоговора AS contract_type_ref,
    ng.АналитическаяГруппа AS analytic_group_ref,
    CAST(netto.pole1 AS numeric(38,3)) AS qty_pcs,
    CAST(netto.pole1 * netto.srm AS numeric(38,3)) AS qty_mass,
    CASE WHEN netto.not_produced = 0x01 OR netto.mastered = 0x00 OR netto.in_refine = 0x01
         THEN N'ОстаткиНепр' ELSE N'Остатки' END AS source,
    z.Авторазмещение AS auto_placement,
    z.Авторезервирование AS auto_reservation,
    netto.req AS request_ref,
    z.СкладОтправитель AS warehouse_sender_ref,
    netto.nom AS nomenclature_ref,
    z.КонтрагентСклад AS cw_ref,
    z.ДатаАктуальности AS actuality_date
FROM netto
JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = netto.req{cut_z}
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng ON ng.Ссылка = netto.nom_group
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов] dc ON dc.Ссылка = z.ДоговорКонтрагента
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Склады] ws ON ws.Ссылка = z.КонтрагентСклад
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] kc ON kc.Ссылка = z.КонтрагентСклад
{publication_filter}
)
{final_select}
"""

# Фильтр публикации (`Поле1 > 0` + ДатаАктуальности/передел/упак) вынесен в отдельный блок, чтобы
# инвариант мог считать ОДИН И ТОТ ЖЕ запрос на двух населениях: базе блока (без фильтра) и на
# публикуемом (с фильтром) — FR-037. Собирать инвариант из другого текста запроса означало бы
# проверять не то, что публикуется.
_PUBLICATION_FILTER = """WHERE netto.pole1 > 0
  AND ( z.ДатаАктуальности > DATEADD(day, 7, ?)
        OR COALESCE(ws.Наименование, kc.Наименование) LIKE N'%передел%'
        OR COALESCE(ws.Наименование, kc.Наименование) LIKE N'%упак%' )"""

# Итоговая выборка: строки блока (продуктивный путь) либо их агрегат по виду строк (член `netto`
# инварианта). Вынесена в параметр, потому что T-SQL не позволяет обернуть `WITH ...` в подзапрос —
# а собрать инвариант из ДРУГОГО текста запроса нельзя (тогда он проверял бы не то, что публикуется).
_FINAL_ROWS = "SELECT * FROM pub"
_FINAL_TOTALS = (
    "SELECT source, CAST(SUM(qty_pcs) AS numeric(38,3)) AS netto, COUNT(*) AS rows_cnt\n"
    "FROM pub\nGROUP BY source"
)


def build_balances_sql(
    as_of: datetime | None,
    *,
    placement_from_docs: bool,
    request_source: str,
    published: bool = True,
    totals_only: bool = False,
    reserve_match: str = "ka",
) -> str:
    """Собрать SQL блока B6 под выбранные источники и отсечку (вынесено для тестируемости).

    `published=False` — та же формула на базе блока (без фильтра публикации). Нужна инварианту
    (FR-037): тождество проверяется и на базе, и на публикуемом населении, но обязательно по тому же
    тексту запроса, который даёт числа отчёта.

    `reserve_match="bridge"` — ДИАГНОСТИЧЕСКИЙ режим: воспроизводит известный дефект сопоставления
    резерва ради замера «до/после» на одном `as_of` (фича 005, FR-013). Публиковать отчёт в нём
    нельзя, и блок выходит за область определения инварианта.
    """
    if reserve_match not in RESERVE_MATCH_MODES:  # pragma: no cover — валидируется в settings
        raise ValueError(
            f"Неизвестный режим сопоставления резерва: {reserve_match!r} "
            f"(ожидалось {'|'.join(RESERVE_MATCH_MODES)})"
        )
    if request_source == "itogi":
        ost_cte = _OST_ITOGI
    elif request_source == "moves":
        ost_cte = _OST_MOVES.format(cut=as_of_clause(as_of, ""))
    elif request_source == "itogi_plus_delta":
        ost_cte = _OST_ITOGI_PLUS_DELTA.format(cut=as_of_clause(as_of, ""))
    else:  # pragma: no cover — значение валидируется в settings.load_request_balances_source
        raise ValueError(f"Неизвестный источник остатков заявок: {request_source!r}")

    # `РазмещениеВПланы.Обороты` — upsert-агрегат: отсечка к нему НЕ применяется (решает реестр через
    # `cutoff_as_of`). Отсечка резала бы бакеты текущего батча, то есть вычитаемое строже уменьшаемого.
    cut_placement = as_of_clause(cutoff_as_of(TABLE_PLACEMENT_TURNOVERS, as_of), "")
    rzm_cte = (
        _RZM_DOCS.format(cut_docs=as_of_clause(as_of, "pt", "pl"), cut_reg=cut_placement)
        if placement_from_docs
        else _RZM_REG.format(cut_reg=cut_placement)
    )
    # И резерв спрашивает реестр: иначе при смене его класса продуктивный член остался бы отсечён,
    # а независимый — нет, и тождество упало бы с неверной причиной (гейт formula-verifier).
    cut_rez = as_of_clause(cutoff_as_of(TABLE_RESERVE_MOVES, as_of), "")
    if reserve_match == "bridge":
        rez_cte = _REZ_BRIDGE.format(cut=cut_rez)
        kamap_cte = _KAMAP_BRIDGE.format(cut_kamap=as_of_clause(as_of, ""))
        rez_join = _REZ_JOIN_BRIDGE
    else:
        rez_cte = _REZ.format(cut=cut_rez)
        kamap_cte = ""
        rez_join = _REZ_JOIN

    return _SQL_TEMPLATE.format(
        rez_cte=rez_cte,
        kamap_cte=kamap_cte,
        rez_join=rez_join,
        rzm_cte=rzm_cte,
        ost_cte=ost_cte,
        cut_zt=as_of_clause(as_of, ""),
        cut_z0=as_of_clause(as_of, "z0"),
        cut_z=as_of_clause(as_of, "z"),
        publication_filter=_PUBLICATION_FILTER if published else "",
        final_select=_FINAL_TOTALS if totals_only else _FINAL_ROWS,
    )


def build_balances_netto_sql(
    as_of: datetime | None,
    *,
    placement_from_docs: bool,
    request_source: str,
    published: bool,
    reserve_match: str = "ka",
) -> str:
    """Сумма `Поле1` ПРОДУКТИВНОГО пути расчёта B6 — член `netto` инварианта (FR-037.1).

    Оборачивает ровно тот запрос, который публикует строки блока, поэтому мутация в его CTE (`rez`,
    `rzm`) меняет этот член, но не меняет независимые члены тождества — тождество расходится. Прежняя
    редакция считала `netto` отдельным запросом «по той же формуле», из-за чего одинаковая ошибка
    сокращалась в обеих частях и Δ оставалась нулевой (доказано подстановкой ошибок на гейте).
    """
    return build_balances_sql(
        as_of,
        placement_from_docs=placement_from_docs,
        request_source=request_source,
        published=published,
        totals_only=True,
        reserve_match=reserve_match,
    )


def balances_params(
    period: PeriodParams,
    *,
    placement_from_docs: bool,
    request_source: str,
    published: bool = True,
) -> tuple[object, ...]:
    """Параметры запроса B6 в порядке `?` (общие для продуктивного пути и для инварианта)."""
    params: list[object] = [_EMPTY_SERIES]                       # rez CTE (СерияНоменклатуры)
    if placement_from_docs:
        params += [period.shipping_end1, PLAN_STATE_CLOSED]      # rzm-docs (Дата > @ДОО1, <> Закрыт)
    if request_source in ("itogi", "itogi_plus_delta"):
        params += [onec_conventions.SENTINEL_PERIOD_SQL]         # ost CTE (Период снимка)
    params += [STATUS_APPROVED, SUPPLIER_TOPAZ_KOYUZ, SUPPLIER_KOSTROMA_CHAIN_FACTORY]
    if published:
        params += [period.today]                                 # ДатаАктуальности > ТД+7
    return tuple(params)


def fetch_balances(
    conn: pyodbc.Connection,
    period: PeriodParams,
    as_of: datetime | None = None,
    *,
    placement_from_docs: bool = False,
    request_source: str = "itogi",
    reserve_match: str = "ka",
) -> list[TabRow]:
    sql = build_balances_sql(
        as_of, placement_from_docs=placement_from_docs, request_source=request_source,
        reserve_match=reserve_match,
    )
    params = balances_params(
        period, placement_from_docs=placement_from_docs, request_source=request_source
    )
    rows = fetch_all(conn, sql, tuple(params))
    # А2 (окно 133, реестр B6/П21): NULL-масса заменяется на 0 — замена остаётся (значение мер не
    # меняется, замер 116: 0 таких строк на моменте), но получает счётчик (прецедент 121-А3
    # `zero_mass_rows`): тихая подстановка нуля наблюдаема, а не «отсутствует в данных».
    zero_mass_rows = sum(1 for r in rows if r.qty_mass is None)
    result = [
        TabRow(
            source=cast(SourceKind, r.source),
            qty_pcs=Decimal(r.qty_pcs), qty=Decimal(r.qty_mass) if r.qty_mass is not None else Decimal(0),
            reserve=None, contract_type_ref=r.contract_type_ref, analytic_group_ref=r.analytic_group_ref,
            nomenclature_ref=r.nomenclature_ref, period=None, request_ref=r.request_ref, plan_ref=None,
            warehouse_sender_ref=r.warehouse_sender_ref, auto_placement=r.auto_placement,
            auto_reservation=r.auto_reservation, cw_channel_ref=r.cw_ref, cw_field3_ref=r.cw_ref,
            actuality_date=r.actuality_date,
        )
        for r in rows
    ]
    logger.info(
        "B6 Остатки: строк #таб=%d (остатки из %s, размещение из %s, резерв по %s), zero_mass_rows=%d",
        len(result), request_source, "план-документов" if placement_from_docs else "регистра",
        "КлючиАналитики" if reserve_match == "ka" else "мосту MIN (ДИАГНОСТИКА)",
        zero_mass_rows,
    )
    return result
