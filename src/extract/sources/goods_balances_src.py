"""Товарные остатки — T-SQL перевод товарных секций единого 1С-запроса (фича 007, этап 4 домен 1).

Источник — `docs/drafts/ЗапросОстатки_ЕДИНЫЙ.txt` (подтверждён владельцем 09.11): переводятся
ТОЛЬКО товарные секции — ДопРозн, ОбластьСкладов, ОстТранз, ПутиТранз, ОстДляПроверки, товарные
ветки Таб (Ост/Пути/Резерв/транзиты), ПутиКЗХ, таб10, таб2. Секция ЗЗ и ветви «Планы»/«ПланыКлейм»/
«Заявки» НЕ переводятся: остатки заявок/планов уже в существующем слепке B6/B9, дубль вторым
расчётом запрещён ТЗ (research `specs/007-balances-capture/research.md` §1). Вырез — уровень
`таб2` (серия/номенклатура/склад-измерения ещё присутствуют, классификация уже посчитана);
финальная свёртка единого запроса в захват не входит — она агрегация потребителя.

Семантика мер (замер 2026-11-09, точное совпадение с ТЗ: 430 285 строк / 387 107 серий /
16 958 810,72 шт по `.Итоги` без фильтра типа):
* «КоличествоОстаток» исходника = колонка `КоличествоШт` снимков `.Итоги` (ШТ);
* масса = `СерияНоменклатуры.Вес × шт` (решение владельца 09.11 №3) — для шт-блоков (`kind='pcs'`);
* «Резерв» (SUM(Вес серии)), «ПутиКЗХ» (Вес серии) и «ПутиТранз» (Вес серии) по букве исходника
  несут в колонке количества ВЕС — `kind='mass'`: масса = значению исходника, шт-меры у этих
  блоков нет. Зафиксировано в реестре допущений; вопрос владельцу — в приёмке.

ДОПУЩЕНИЕ (источник недоступен, принцип I — не угадано): реквизит `ГруппировкаСклада`
(справочник «ГруппировкиСкладов») в BI-реплике НЕ синхронизирован (замер 2026-11-09: таблицы
нет, «Магазины ОСП%» не резолвится). Ветвь «ОСП ТТ» классификации ТипСклад/ТипСкладОст и
анти-фильтр «НЕ Магазины ОСП%» в ДопРозн НЕ применяются до синхронизации: кандидаты
классифицируются дальнейшими ветками дерева, сверка покажет расхождение по измерению ТипСклад —
ожидаемое, отнесение «источник недоступен». Вопрос владельцу BI зафиксирован.

Свежесть/классы таблиц — `src/config/source_registry.py` (фича 007). `…РезервированиеТоваров-
СоСклада.Итоги` ЗАПРЕЩЕНА правилом 2 data-freshness — резерв считается из живых движений
(знак по ВидДвижения: 0 = приход, 1 = расход; `Активность = 0x01`). AdmDeleted-гигиена — в WHERE
каждого источника; счётчики отфильтрованных — `adm_deleted_counts` (симметрия 133).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

import pyodbc

from src.config.onec_conventions import SENTINEL_PERIOD_SQL
from src.config.resolved_params import (
    CONTRACTOR_JEROOM,
    CONTRACT_TYPE_WITH_TOLLER,
    NOMENCLATURE_TYPE_ITEM,
    WAREHOUSE_SHOP_IN_SHOP,
    WHOLESALE_ROOT,
)
from src.db.connection import fetch_all

logger = logging.getLogger("finplan")

# --- Значения НаправлениеБизнеса (nvarchar, НЕ GUID — params.md «Этап 4», DISTINCT 2026-11-09) -----
# Источник: out/ПараметрыОстатки_09.11.26.xlsx; фактические значения Склады.НаправлениеБизнеса
# сверены DISTINCT-запросом (ровно эти три строки в реплике, прочие НБ вне области запроса).
NB_OPT = "Оптовое подразделение"        # &Опт
NB_RETAIL = "Розничное подразделение"   # &Розница
NB_ECOM = "Интернет площадка (МП)"      # &Еком

#: Техническая метка «чем является колонка количества исходника» — не измерение захвата:
#: 'pcs' — штуки (масса = Вес серии × шт); 'mass' — вес по букве исходника (масса = qty).
MeasureKind = Literal["pcs", "mass"]

_T2I = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.ТоварыНаСкладах2.Итоги]"
_TPI = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.ТоварыВПути.Итоги]"
_REZ = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада]"
#: Мёртвый источник (правило 2 data-freshness: данные 2023-09-24) — упомянут, чтобы не вернуть
#: при правках: живой источник резерва — `_REZ` (движения) и ТОЛЬКО он.
_REZ_FORBIDDEN = "РегистрыНакопления.РезервированиеТоваровСоСклада.Итоги"
_SKL = "bigsoft5_bi_storage.dbo.[Справочники.Склады]"
_POD = "bigsoft5_bi_storage.dbo.[Справочники.Подразделения]"
_KON = "bigsoft5_bi_storage.dbo.[Справочники.Контрагенты]"
_NOM = "bigsoft5_bi_storage.dbo.[Справочники.Номенклатура]"
_SER = "bigsoft5_bi_storage.dbo.[Справочники.СерииНоменклатуры]"
_ZAV = "bigsoft5_bi_storage.dbo.[Документы.Заявка]"
_DOG = "bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов]"
_REAL = "bigsoft5_bi_storage.dbo.[Документы.РеализацияТоваровУслуг]"
_REALT = "bigsoft5_bi_storage.dbo.[Документы.РеализацияТоваровУслуг.Товары]"
_UST = "bigsoft5_bi_storage.dbo.[Документы.УстановкаМестаХраненияСерийНоменклатуры]"
_USTT = "bigsoft5_bi_storage.dbo.[Документы.УстановкаМестаХраненияСерийНоменклатуры.Товары]"
_PRODAZH = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.Продажи]"
_KURS = "bigsoft5_bi_storage.dbo.[РегистрыСведений.КурсыВалютОбновляемый]"

# Параметры передаются ОДИН раз в DECLARE-блоке (паттерн Выборка.sql): далее SQL ссылается на
# @-переменные — порядок `?` = порядок кортежа `goods_balances_params`, без повторов.
_SQL = f"""
DECLARE @nb_opt nvarchar(100) = ?, @nb_ret nvarchar(100) = ?, @nb_ecom nvarchar(100) = ?,
        @tnom binary(16) = ?, @shish binary(16) = ?, @wholesale binary(16) = ?,
        @podrad binary(16) = ?, @jerum binary(16) = ?, @sentinel datetime2 = ?;

WITH tek AS (
    SELECT MAX(Период) AS d FROM {_KURS}
),
skl AS (
    SELECT s.Ссылка, s.Родитель, s.Наименование, s.НаправлениеБизнеса AS nb,
           s.Подразделение, p.Наименование AS pod_name
    FROM {_SKL} s
    LEFT JOIN {_POD} p ON p.Ссылка = s.Подразделение
),
dop AS (
    -- ДопРозн, РОЗН дословно (решение владельца №1; задвоенное условие « ТТ%» ветки секций
    -- сохранено намеренно). ДОПУЩЕНИЕ: анти-фильтр «НЕ ГруппировкаСклада ПОДОБНО "Магазины
    -- ОСП%" ИЛИ NULL» ОПУЩЕН — справочник ГруппировкиСкладов не синхронизирован в BI.
    SELECT DISTINCT podn.Ссылка, @nb_ret AS nb
    FROM (
        SELECT s.Ссылка
        FROM {_SKL} s
        LEFT JOIN {_POD} p  ON p.Ссылка = s.Подразделение
        LEFT JOIN {_POD} pp ON pp.Ссылка = p.Родитель
        WHERE (s.Наименование LIKE N'%розн%'
                OR p.Наименование LIKE N'%розн%'
                OR pp.Наименование LIKE N' ТТ%')
          AND s.НаправлениеБизнеса <> @nb_ret
          AND s.НаправлениеБизнеса <> @nb_ecom
        UNION ALL
        SELECT DISTINCT s.Родитель
        FROM {_SKL} s
        LEFT JOIN {_POD} p  ON p.Ссылка = s.Подразделение
        LEFT JOIN {_POD} pp ON pp.Ссылка = p.Родитель
        WHERE (s.Наименование LIKE N'%розн%'
                OR p.Наименование LIKE N'%розн%'
                OR pp.Наименование LIKE N' ТТ%'
                OR pp.Наименование LIKE N' ТТ%')
          AND s.Наименование LIKE N'%секц%'
    ) podn
    WHERE podn.Ссылка IS NOT NULL
),
obl AS (
    SELECT Ссылка, nb FROM skl WHERE nb IN (@nb_opt, @nb_ret, @nb_ecom)
    UNION
    SELECT Ссылка, @nb_ret FROM dop
),
shish AS (
    -- «Склад В ИЕРАРХИИ(&ШиШ)»: глубина под ШиШ = 1 (замер 2026-11-09: 72 узла, уровней 2)
    SELECT Ссылка FROM skl WHERE Ссылка = @shish OR Родитель = @shish
),
opt_h AS (
    -- «В ИЕРАРХИИ(&ОптоваяТорговля)»: корень + все потомки (гейт опт-классификации таб2)
    SELECT Ссылка FROM {_KON} WHERE Ссылка = @wholesale
    UNION ALL
    SELECT k.Ссылка FROM {_KON} k JOIN opt_h h ON k.Родитель = h.Ссылка
),
t2i AS (
    -- ТоварыНаСкладах2.Остатки := снимок .Итоги@сентинель; «КоличествоОстаток» = КоличествоШт
    SELECT i.Склад, i.Номенклатура, i.СерияНоменклатуры, SUM(i.КоличествоШт) AS qty
    FROM {_T2I} i
    JOIN {_NOM} n ON n.Ссылка = i.Номенклатура
    WHERE i.Период = @sentinel AND i.AdmDeleted IS NULL AND n.ТипНоменклатуры = @tnom
    GROUP BY i.Склад, i.Номенклатура, i.СерияНоменклатуры
),
tpi AS (
    SELECT i.СкладПолучатель, i.Номенклатура, i.СерияНоменклатуры, SUM(i.КоличествоШт) AS qty
    FROM {_TPI} i
    JOIN {_NOM} n ON n.Ссылка = i.Номенклатура
    WHERE i.Период = @sentinel AND i.AdmDeleted IS NULL AND n.ТипНоменклатуры = @tnom
    GROUP BY i.СкладПолучатель, i.Номенклатура, i.СерияНоменклатуры
),
rez AS (
    -- Резерв...Остатки := живые движения (.Итоги резерва ЗАПРЕЩЕНА); остаток по всем измерениям
    -- регистра <> 0 — как виртуальная .Остатки 1С (включая отрицательные — их видит анти-условие)
    SELECT r.Склад, r.Заявка, r.Номенклатура, r.СерияНоменклатуры, r.КонтрагентСклад,
           r.ДокументРезервирования,
           SUM(CASE WHEN r.ВидДвижения = 0 THEN r.КоличествоШт ELSE -r.КоличествоШт END) AS ost
    FROM {_REZ} r
    WHERE r.Активность = 0x01 AND r.AdmDeleted IS NULL
    GROUP BY r.Склад, r.Заявка, r.Номенклатура, r.СерияНоменклатуры, r.КонтрагентСклад,
             r.ДокументРезервирования
    HAVING SUM(CASE WHEN r.ВидДвижения = 0 THEN r.КоличествоШт ELSE -r.КоличествоШт END) <> 0
),
zvd AS (
    -- Заявка → Договор → ВидДоговора (колонка Таб «ЗаявкаДоговорКонтрагентаВидДоговора»)
    SELECT DISTINCT r.Заявка AS req, dv.ВидДоговора AS vid
    FROM rez r
    LEFT JOIN {_ZAV} zv ON zv.Ссылка = r.Заявка
    LEFT JOIN {_DOG} dv ON dv.Ссылка = zv.ДоговорКонтрагента
),
ust AS (
    -- УстановкаМестаХранения (проведённые): транзитные выходы (дата + КонтрагентСклад + вид
    -- договора документа-основания — основание установки это заявка)
    SELECT t.СерияНоменклатуры AS ser, u.Дата AS d, u.КонтрагентСклад AS ks, dv.ВидДоговора AS vid
    FROM {_USTT} t
    JOIN {_UST} u ON u.Ссылка = t.Ссылка AND u.Проведен = 0x01
    LEFT JOIN {_ZAV} zv ON zv.Ссылка = u.ДокументОснование
    LEFT JOIN {_DOG} dv ON dv.Ссылка = zv.ДоговорКонтрагента
    WHERE t.AdmDeleted IS NULL  -- AdmDeleted у шапок документов в BI нет (замер 09.11) — только у ТЧ
),
tab AS (
    -- «Ост» ОПТ: область опта, свободные от резерва (анти-соединение по Подразделение склада +
    -- Серия), не «%транз%», не «%клейм%»
    SELECT o.Склад AS sklad, o.Склад AS skladost, N'Ост' AS pole1, o.СерияНоменклатуры AS ser,
           o.Номенклатура AS nom, CAST(NULL AS binary(16)) AS vid,
           CAST(NULL AS binary(16)) AS dokrez, 'pcs' AS kind, SUM(o.qty) AS qty
    FROM t2i o
    JOIN skl s ON s.Ссылка = o.Склад
    WHERE o.Склад IN (SELECT Ссылка FROM obl WHERE nb = @nb_opt)
      AND s.Наименование NOT LIKE N'%транз%'
      AND s.Наименование NOT LIKE N'%клейм%'
      AND NOT EXISTS (
          SELECT 1 FROM rez rr
          JOIN skl rs ON rs.Ссылка = rr.Склад
          WHERE rs.Подразделение = s.Подразделение
            AND rr.СерияНоменклатуры = o.СерияНоменклатуры)
    GROUP BY o.Склад, o.СерияНоменклатуры, o.Номенклатура
    UNION ALL
    -- «Ост» РОЗН (не «%ответ%»)
    SELECT o.Склад, o.Склад, N'Ост', o.СерияНоменклатуры, o.Номенклатура,
           CAST(NULL AS binary(16)), CAST(NULL AS binary(16)), 'pcs', SUM(o.qty)
    FROM t2i o
    JOIN skl s ON s.Ссылка = o.Склад
    WHERE o.Склад IN (SELECT Ссылка FROM obl WHERE nb IN (@nb_ret, @nb_ecom))
      AND s.Наименование NOT LIKE N'%ответ%'
      AND NOT EXISTS (
          SELECT 1 FROM rez rr
          JOIN skl rs ON rs.Ссылка = rr.Склад
          WHERE rs.Подразделение = s.Подразделение
            AND rr.СерияНоменклатуры = o.СерияНоменклатуры)
    GROUP BY o.Склад, o.СерияНоменклатуры, o.Номенклатура
    UNION ALL
    -- «Ост» РОЗН на «%ответ%» с дедупликацией серий через ОстДляПроверки (дословно)
    SELECT o.Склад, o.Склад, N'Ост', o.СерияНоменклатуры, o.Номенклатура,
           CAST(NULL AS binary(16)), CAST(NULL AS binary(16)), 'pcs', SUM(o.qty)
    FROM t2i o
    JOIN skl s ON s.Ссылка = o.Склад
    WHERE o.Склад IN (SELECT Ссылка FROM obl WHERE nb IN (@nb_ret, @nb_ecom))
      AND s.Наименование LIKE N'%ответ%'
      AND NOT EXISTS (
          SELECT 1 FROM rez rr
          JOIN skl rs ON rs.Ссылка = rr.Склад
          WHERE rs.Подразделение = s.Подразделение
            AND rr.СерияНоменклатуры = o.СерияНоменклатуры)
      AND NOT EXISTS (
          SELECT 1 FROM t2i o2
          JOIN skl s2 ON s2.Ссылка = o2.Склад
          WHERE o2.СерияНоменклатуры = o.СерияНоменклатуры
            AND o2.Склад IN (SELECT Ссылка FROM obl WHERE nb IN (@nb_ret, @nb_ecom))
            AND s2.Наименование NOT LIKE N'%ответ%'
            AND NOT EXISTS (
                SELECT 1 FROM rez rr2
                JOIN skl rs2 ON rs2.Ссылка = rr2.Склад
                WHERE rs2.Подразделение = s2.Подразделение
                  AND rr2.СерияНоменклатуры = o2.СерияНоменклатуры))
    GROUP BY o.Склад, o.СерияНоменклатуры, o.Номенклатура
    UNION ALL
    -- «Пути» ОПТ: не «%Возвр%», не «%ГП%», не «%транз%», не «%пробир%»
    SELECT i.СкладПолучатель, CAST(NULL AS binary(16)), N'Пути', i.СерияНоменклатуры,
           i.Номенклатура, CAST(NULL AS binary(16)), CAST(NULL AS binary(16)), 'pcs', SUM(i.qty)
    FROM tpi i
    JOIN skl s ON s.Ссылка = i.СкладПолучатель
    WHERE i.СкладПолучатель IN (SELECT Ссылка FROM obl WHERE nb = @nb_opt)
      AND s.Наименование NOT LIKE N'%Возвр%'
      AND s.Наименование NOT LIKE N'%ГП%'
      AND s.Наименование NOT LIKE N'%транз%'
      AND s.Наименование NOT LIKE N'%пробир%'
    GROUP BY i.СкладПолучатель, i.СерияНоменклатуры, i.Номенклатура
    UNION ALL
    -- «Пути» РОЗН (дословно, без фильтров наименований)
    SELECT i.СкладПолучатель, CAST(NULL AS binary(16)), N'Пути', i.СерияНоменклатуры,
           i.Номенклатура, CAST(NULL AS binary(16)), CAST(NULL AS binary(16)), 'pcs', SUM(i.qty)
    FROM tpi i
    WHERE i.СкладПолучатель IN (SELECT Ссылка FROM obl WHERE nb IN (@nb_ret, @nb_ecom))
    GROUP BY i.СкладПолучатель, i.СерияНоменклатуры, i.Номенклатура
    UNION ALL
    -- «Резерв» главная ветка: (склад опта, контрагент любой) ИЛИ (розничный контрагент-склад);
    -- соединение INNER по Подразделение+Серия; мера исходника — SUM(Вес серии) → kind='mass'
    SELECT rr.КонтрагентСклад, o.Склад, N'Резерв', rr.СерияНоменклатуры, rr.Номенклатура,
           zvd.vid, rr.ДокументРезервирования, 'mass', SUM(ISNULL(ser.Вес, 0))
    FROM t2i o
    JOIN skl s ON s.Ссылка = o.Склад
    JOIN rez rr ON rr.СерияНоменклатуры = o.СерияНоменклатуры
    JOIN skl rs ON rs.Ссылка = rr.Склад AND rs.Подразделение = s.Подразделение
    LEFT JOIN {_SER} ser ON ser.Ссылка = rr.СерияНоменклатуры
    LEFT JOIN zvd ON zvd.req = rr.Заявка
    WHERE (o.Склад IN (SELECT Ссылка FROM obl WHERE nb = @nb_opt)
           OR rr.КонтрагентСклад IN (SELECT Ссылка FROM obl WHERE nb IN (@nb_ret, @nb_ecom)))
      AND rr.ost > 0
    GROUP BY rr.КонтрагентСклад, o.Склад, rr.СерияНоменклатуры, rr.Номенклатура, zvd.vid,
             rr.ДокументРезервирования
    UNION ALL
    -- «Резерв» дополнительная ветка ОПТ дословно: Склад.НБ <> &Опт И КонтрагентСклад.НБ = &Опт
    -- (контрагент-склад с НБ=Опт — это склад: НБ в реплике есть только у складов)
    SELECT rr.КонтрагентСклад, o.Склад, N'Резерв', rr.СерияНоменклатуры, rr.Номенклатура,
           zvd.vid, rr.ДокументРезервирования, 'mass', SUM(ISNULL(ser.Вес, 0))
    FROM t2i o
    JOIN skl s ON s.Ссылка = o.Склад
    JOIN rez rr ON rr.СерияНоменклатуры = o.СерияНоменклатуры
    JOIN skl rs ON rs.Ссылка = rr.Склад AND rs.Подразделение = s.Подразделение
    LEFT JOIN {_SER} ser ON ser.Ссылка = rr.СерияНоменклатуры
    LEFT JOIN zvd ON zvd.req = rr.Заявка
    WHERE s.nb <> @nb_opt
      AND rr.КонтрагентСклад IN (SELECT Ссылка FROM skl WHERE nb = @nb_opt)
      AND rr.ost > 0
    GROUP BY rr.КонтрагентСклад, o.Склад, rr.СерияНоменклатуры, rr.Номенклатура, zvd.vid,
             rr.ДокументРезервирования
    UNION ALL
    -- Транзит «Ост» (выход ОстТранз): дата установки < ТекДата−2мес → Склад, иначе КонтрагентСклад
    -- установки; СкладОст = Склад остатка; мера — шт (kind='pcs')
    SELECT CASE WHEN u.d < DATEADD(month, -2, tek.d) THEN t.Склад ELSE u.ks END,
           t.Склад, N'Ост', t.СерияНоменклатуры, t.nom, u.vid,
           CAST(NULL AS binary(16)), 'pcs', t.qty
    FROM (
        SELECT o.Склад, SUM(o.qty) AS qty, o.СерияНоменклатуры, ser2.Владелец AS nom, MAX(u.d) AS d
        FROM t2i o
        JOIN skl s ON s.Ссылка = o.Склад
        LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.СерииНоменклатуры] ser2
             ON ser2.Ссылка = o.СерияНоменклатуры
        LEFT JOIN ust u ON u.ser = o.СерияНоменклатуры
        WHERE o.Склад IN (SELECT Ссылка FROM obl WHERE nb = @nb_opt)
          AND s.Наименование LIKE N'%транз%'
          AND NOT EXISTS (  -- анти-резерв канона (ОстТранз, ЕДИНЫЙ 77-126): свободные серии
              SELECT 1 FROM rez rr
              JOIN skl rs ON rs.Ссылка = rr.Склад
              WHERE rs.Подразделение = s.Подразделение
                AND rr.СерияНоменклатуры = o.СерияНоменклатуры)
        GROUP BY o.Склад, o.СерияНоменклатуры, ser2.Владелец
    ) t
    LEFT JOIN ust u ON u.ser = t.СерияНоменклатуры AND u.d = t.d
    CROSS JOIN tek
    UNION ALL
    -- Транзит «Пути» (выход ПутиТранз): Склад = КонтрагентСклад установки, СкладОст =
    -- СкладПолучатель, мера исходника — Вес серии (kind='mass'); серия — не пустая ссылка
    SELECT u.ks, i.СкладПолучатель, N'Пути', i.СерияНоменклатуры, ser.Владелец, u.vid,
           CAST(NULL AS binary(16)), 'mass', ISNULL(ser.Вес, 0)
    FROM (
        SELECT i2.СерияНоменклатуры, MAX(u.d) AS d, i2.СкладПолучатель, SUM(i2.qty) AS qty,
               i2.Номенклатура
        FROM tpi i2
        JOIN skl s ON s.Ссылка = i2.СкладПолучатель
        LEFT JOIN ust u ON u.ser = i2.СерияНоменклатуры
        WHERE i2.СкладПолучатель IN (SELECT Ссылка FROM obl WHERE nb = @nb_opt)
          AND s.Наименование LIKE N'%транз%'
          AND i2.СерияНоменклатуры <> 0x00000000000000000000000000000000
        GROUP BY i2.СерияНоменклатуры, i2.СкладПолучатель, i2.Номенклатура
    ) i
    LEFT JOIN ust u ON u.ser = i.СерияНоменклатуры AND u.d = i.d
    LEFT JOIN {_SER} ser ON ser.Ссылка = i.СерияНоменклатуры
),
kzh AS (
    -- ПутиКЗХ: реализации ДжеРум (дата > ТекДата−1мес, проведены), серии НЕ в объединённом Таб
    -- (сшивка п. 7.2 анализа), без продаж в оптовой иерархии за месяц; мера — Вес серии
    SELECT p.ks, p.ser, ser.Владелец AS nom, ISNULL(ser.Вес, 0) AS qty
    FROM (
        SELECT rt.СерияНоменклатуры AS ser, zv.КонтрагентСклад AS ks
        FROM {_REALT} rt
        JOIN {_REAL} rl ON rl.Ссылка = rt.Ссылка
        LEFT JOIN {_ZAV} zv ON zv.Ссылка = rl.ДокументОснование
        WHERE rl.Дата > DATEADD(month, -1, (SELECT d FROM tek))
          AND rl.Контрагент = @jerum
          AND rl.Проведен = 0x01
          AND rt.AdmDeleted IS NULL  -- у шапки Реализации AdmDeleted нет — только у ТЧ
          AND NOT EXISTS (SELECT 1 FROM tab tt WHERE tt.ser = rt.СерияНоменклатуры)
        GROUP BY rt.СерияНоменклатуры, zv.КонтрагентСклад
    ) p
    LEFT JOIN {_SER} ser ON ser.Ссылка = p.ser
    LEFT JOIN {_PRODAZH} pr ON pr.СерияНоменклатуры = p.ser
        AND pr.Период > DATEADD(month, -1, (SELECT d FROM tek))
        AND pr.Контрагент IN (SELECT Ссылка FROM opt_h)
    GROUP BY p.ks, p.ser, ser.Владелец, ser.Вес
    HAVING SUM(pr.КоличествоШт) IS NULL
),
tab10 AS (
    SELECT sklad, skladost, pole1, ser, nom, vid, dokrez, kind, qty FROM tab
    UNION ALL
    SELECT ks, CAST(NULL AS binary(16)), N'Пути', ser, nom, CAST(NULL AS binary(16)),
           CAST(NULL AS binary(16)), 'mass', qty FROM kzh
)
SELECT
    t.sklad       AS warehouse_ref,
    t.skladost    AS warehouse_rest_ref,
    t.pole1       AS source_code,
    t.ser         AS series_ref,
    t.nom         AS nomenclature_ref,
    t.qty         AS qty,
    CASE WHEN t.kind = 'pcs' THEN ISNULL(ser.Вес, 0) * t.qty ELSE t.qty END AS mass,
    CASE WHEN t.vid = @podrad THEN 1 ELSE 0 END AS contract_type_d,
    -- таб2, ТипСклад: гейт (Склад В ИЕРАРХИИ(&ОптоваяТорговля) ИЛИ Склад.НБ = &Опт) → опт-дерево,
    -- иначе направление ЕСТЬNULL(ДопРозн.НБ, Склад.НБ) — решение владельца №2.
    -- ДОПУЩЕНИЕ: ветвь «ОСП ТТ» (ГруппировкаСклада «Магазины ОСП%») недоступна в BI — пропущена.
    CASE
        WHEN t.sklad IN (SELECT Ссылка FROM opt_h) OR s1.nb = @nb_opt THEN
            CASE
                WHEN t.sklad IN (SELECT Ссылка FROM shish) THEN N'Концепт'
                WHEN s1.pod_name LIKE N'%Казах%' OR s1.pod_name LIKE N'%ДжеРум%' THEN N'КЗХ'
                WHEN s1.pod_name LIKE N'%Переплав%' THEN N'Переплавка'
                WHEN s1.nb = @nb_opt THEN N'Опт'
                ELSE N'ОптКлиенты'
            END
        ELSE COALESCE(d.nb, s1.nb)
    END AS wh_type,
    -- таб2, ТипСкладОст: опт-ветка без Переплавки, ИНАЧЕ NULL; розничная — НБ СкладОст
    CASE
        WHEN s2.nb = @nb_opt THEN
            CASE
                WHEN t.skladost IN (SELECT Ссылка FROM shish) THEN N'Концепт'
                WHEN s2.pod_name LIKE N'%Казах%' OR s2.pod_name LIKE N'%ДжеРум%' THEN N'КЗХ'
                WHEN s2.nb = @nb_opt THEN N'Опт'
                ELSE NULL
            END
        ELSE s2.nb
    END AS wh_type_rest,
    t.kind AS measure_kind
FROM tab10 t
LEFT JOIN skl s1 ON s1.Ссылка = t.sklad
LEFT JOIN skl s2 ON s2.Ссылка = t.skladost
LEFT JOIN dop d  ON d.Ссылка = t.sklad
LEFT JOIN {_SER} ser ON ser.Ссылка = t.ser
"""

#: Счётчики AdmDeleted-гигиены (симметрия 133): отфильтрованные строки по каждой таблице-источнику.
_ADM_COUNTS_SQL = f"""
SELECT N'{_T2I.split('.')[-1][1:-1]}' AS tbl, COUNT(*) AS cnt FROM {_T2I}
WHERE Период = ? AND AdmDeleted IS NOT NULL
UNION ALL SELECT N'РегистрыНакопления.ТоварыВПути.Итоги', COUNT(*) FROM {_TPI}
WHERE Период = ? AND AdmDeleted IS NOT NULL
UNION ALL SELECT N'РегистрыНакопления.РезервированиеТоваровСоСклада', COUNT(*) FROM {_REZ}
WHERE Активность = 0x01 AND AdmDeleted IS NOT NULL
UNION ALL SELECT N'Документы.УстановкаМестаХраненияСерийНоменклатуры', COUNT(*) FROM {_USTT} t
JOIN {_UST} u ON u.Ссылка = t.Ссылка AND u.Проведен = 0x01
WHERE t.AdmDeleted IS NOT NULL
UNION ALL SELECT N'Документы.РеализацияТоваровУслуг.Товары', COUNT(*) FROM {_REALT} rt
JOIN {_REAL} rl ON rl.Ссылка = rt.Ссылка
WHERE rl.Контрагент = ? AND rt.AdmDeleted IS NOT NULL
"""


@dataclass(frozen=True)
class GoodsBalanceRow:
    """Строка товарного домена уровня `таб2` (зерно захвата — data-model.md §1–2)."""

    source: str                        # Поле1: Ост | Пути | Резерв
    qty: Decimal                       # «КоличествоОстаток» исходника (шт у 'pcs', вес у 'mass')
    mass: Decimal                      # Вес серии × шт ('pcs') либо вес ('mass'); NULL-вес → 0
    series_ref: bytes                  # СерияНоменклатуры
    nomenclature_ref: bytes            # Номенклатура: колонка регистра (Ост/Пути/Резерв); Владелец серии (транзит/КЗХ — по канону)
    warehouse_ref: bytes               # Склад (у Резерва — КонтрагентСклад составного типа)
    warehouse_rest_ref: bytes | None   # СкладОст (нет у «Пути»/КЗХ — NULL)
    wh_type: str | None                # ТипСклад (таб2)
    wh_type_rest: str | None           # ТипСкладОст (NULL по построению для не-складов)
    contract_type_d: bool              # Подряд (ВидДоговора = &Подряд; ЕСТЬNULL(…, ЛОЖЬ))
    measure_kind: MeasureKind          # служебная метка меры исходника (не измерение захвата)


def goods_balances_params() -> tuple[object, ...]:
    """Параметры DECLARE-блока, строго в порядке `?` (9 позиций — см. `_SQL`)."""
    return (
        NB_OPT,                       # @nb_opt
        NB_RETAIL,                    # @nb_ret
        NB_ECOM,                      # @nb_ecom
        NOMENCLATURE_TYPE_ITEM,       # @tnom
        WAREHOUSE_SHOP_IN_SHOP,       # @shish
        WHOLESALE_ROOT,               # @wholesale
        CONTRACT_TYPE_WITH_TOLLER,    # @podrad
        CONTRACTOR_JEROOM,            # @jerum
        SENTINEL_PERIOD_SQL,          # @sentinel
    )


def adm_deleted_counts(conn: pyodbc.Connection) -> dict[str, int]:
    """Счётчики AdmDeleted-гигиены источников домена (наблюдаемость, симметрия 133)."""
    rows = fetch_all(conn, _ADM_COUNTS_SQL, (SENTINEL_PERIOD_SQL, SENTINEL_PERIOD_SQL, CONTRACTOR_JEROOM))
    return {str(r.tbl): int(r.cnt) for r in rows}


def fetch_goods_balances(conn: pyodbc.Connection) -> list[GoodsBalanceRow]:
    """Прочитать товарные остатки: товарные секции единого запроса, уровень таб2."""
    rows = fetch_all(conn, _SQL, goods_balances_params())
    result: list[GoodsBalanceRow] = []
    by_source: dict[str, int] = {}
    for r in rows:
        row = GoodsBalanceRow(
            source=str(r.source_code),
            qty=Decimal(r.qty) if r.qty is not None else Decimal(0),
            mass=Decimal(r.mass) if r.mass is not None else Decimal(0),
            series_ref=bytes(r.series_ref) if r.series_ref else b"\x00" * 16,
            nomenclature_ref=bytes(r.nomenclature_ref) if r.nomenclature_ref else b"\x00" * 16,
            warehouse_ref=bytes(r.warehouse_ref) if r.warehouse_ref else b"\x00" * 16,
            warehouse_rest_ref=bytes(r.warehouse_rest_ref) if r.warehouse_rest_ref else None,
            wh_type=str(r.wh_type) if r.wh_type is not None else None,
            wh_type_rest=str(r.wh_type_rest) if r.wh_type_rest is not None else None,
            contract_type_d=bool(r.contract_type_d),
            measure_kind=str(r.measure_kind),  # type: ignore[arg-type]
        )
        result.append(row)
        by_source[row.source] = by_source.get(row.source, 0) + 1
    logger.info(
        "Товарные остатки: строк=%d по блокам (%s); примечание: ветвь «ОСП ТТ» классификации "
        "недоступна (справочник ГруппировкиСкладов не синхронизирован в BI) — допущение фичи 007",
        len(result),
        ", ".join(f"{k}={v}" for k, v in sorted(by_source.items())) or "пусто",
    )
    return result
