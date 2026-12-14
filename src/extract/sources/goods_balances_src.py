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

АКТУАЛЬНОЕ СОСТОЯНИЕ РЕГИСТРОВ (окно 139, замер 12.11): виртуальная таблица 1С `.Остатки`
возвращает только НЕнулевой остаток на срезе, и обе ветки читают актуальный бакет `.Итоги`
одинаково — `Период = @sentinel AND AdmDeleted IS NULL`. Разница синхронизаций BI в другом:
у `ТоварыНаСкладах2.Итоги` ушедшее чистится `AdmDeleted` (живых на сентинеле ровно 430 285 —
число ТЗ), а у `ТоварыВПути.Итоги` обнулившиеся итоги остаются ЖИВЫМИ (замер 12.11: 15 265 594
строки, все на одном периоде-сентинеле `3999-11-01`, истории периодов в таблице нет; 14 188 043
комбинации зерна, из них ненулевых 19 446 = 0,14 %) — поэтому `#tpi` обязан добавлять
`HAVING SUM(КоличествоШт) <> 0`, а `#t2i` НЕ добавляет (его семантика подтверждена точным
совпадением с ТЗ).

ВЫЧИТКА ДВУХФАЗНАЯ (окно 139, У2/У3/У4; до этого единый UNION молчал в логе 5 ч 11 мин и
пересканировал 72-миллионную `ТоварыНаСкладах2.Итоги` шестью ветками):
* фаза 1 — агрегаты источников (`#t2i/#tpi/#rez/#ust`) материализуются в `#tmp` ОДНОЙ проходкой
  каждой большой таблицы (`SELECT … INTO`, узкий набор ключей — У4);
* фаза 2 — ветки читаются ГРУППАМИ с общим входом (У2; окно 160, до — по одной): один fetch
  на группу с логом «группа N: строк, время», входы групп (#t2i у «Ост»+транзита, #tpi у
  «Пути»+транзита, #t2i×#rez у «Резерва») читаются один раз; коррелированные анти-соединения
  `NOT EXISTS` переписаны в hash-join
  по дедуплицированным ключам (`LEFT JOIN … IS NULL`, У3) — семантика анти-полусоединения
  сохранена дословно;
* ПутиКЗХ — последним: его анти-соединение «серия не в Таб» работает по `#tabser` — фактическому
  множеству сырых серий веток 1–9 (NULL-серий в источниках нет — замер 12.11: t2i/tpi/rez/ust
  по нулю), что эквивалентно исходному `NOT EXISTS` по объединению `таб`.
* КЗХ-источники — тоже фазой 1: `#kzh_real` (реализации ДжеРум за месяц, один скан Реализаций)
  и `#kzh_sales` (продажи опт-иерархии за месяц, один скан Продаж), оба с кластерными индексами;
  ветка 10 соединяет только индексированные #tmp (run3: 3939,6 с на 4833 строки — LEFT JOIN живых
  Продаж вырождался в nested loops).

МАТЕРИАЛИЗАЦИЯ #ser/#opt_h, ИНДЕКСЫ #tpi/#rez, ГРУППЫ ВЕТОК (окно 160, М4-пачка §12 протокола
замера): рекурсивный CTE `opt_h` (Контрагенты) и живой `_SER` (СерииНоменклатуры, 34,4 млн
строк) пересобирались/джойнились каждым fetch веток (10×) — обе стороны материализуются фазой 1
(`#opt_h`/`#ser` + кластерные индексы, механика 143); ключи `#ser` — фактическое множество серий
агрегатов фазы 1 (#t2i/#tpi/#rez/#kzh_real), ровно те, к которым джойнятся ветки и хвост таб2.
`#tpi`/`#rez` получили кластерные индексы (до окна IX был только у #t2i; гипотеза деградации
ветки 6 поезда 3.12 — нестабильный план `#t2i`×`#rez`). Одноформенные ветки с общим входом
слиты дизъюнкцией непересекающихся предикатов (живой контроль байт-в-байт, заморозка 160);
время фазы 1 логируется одной строкой (§12/В).

ЗАКРЫТО СИНХРОНИЗАЦИЕЙ СПРАВОЧНИКА (окно 152; было допущением Б3, принцип I — не угадано):
реквизит `ГруппировкаСклада` (справочник «ГруппировкиСкладов») синхронизирован в BI-реплике
(замер 2026-11-23: группа «Магазины ОСП» = 60 секций 5 ТЦ, 5 052 склада с заполненным
реквизитом). Ветвь «ОСП ТТ» классификации ТипСклад/ТипСкладОст и анти-фильтр
«НЕ Магазины ОСП% ИЛИ NULL» в ДопРозн применены дословно по первоисточнику
(`out/Запрос_1с.txt`, строки 17–52 и ~744–770).

Свежесть/классы таблиц — `src/config/source_registry.py` (фича 007). `…РезервированиеТоваров-
СоСклада.Итоги` ЗАПРЕЩЕНА правилом 2 data-freshness — резерв считается из живых движений
(знак по ВидДвижения: 0 = приход, 1 = расход; `Активность = 0x01`). AdmDeleted-гигиена — в WHERE
каждого источника; счётчики отфильтрованных — `adm_deleted_counts` (симметрия 133).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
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

# --- Значения НаправлениеБизнеса: имена справочника, сравнения остаются именными -----------------
# Окно 153 (23.11): Склады.НаправлениеБизнеса стал binary-GUID — перевод реплики на ссылки при
# починке инцидента 19–23.11; имя резолвится LEFT JOIN-ом Справочники.НаправленияБизнеса (_NBB).
# Замер 23.11: Розничное 3 953 / Оптовое 1 937 / Интернет (МП) 61 складов-владельцев. До окна
# колонка несла эти же значения nvarchar-именами (params.md «Этап 4», DISTINCT 2026-11-09).
NB_OPT = "Оптовое подразделение"        # &Опт
NB_RETAIL = "Розничное подразделение"   # &Розница
NB_ECOM = "Интернет площадка (МП)"      # &Еком

#: Техническая метка «чем является колонка количества исходника» — не измерение захвата:
#: 'pcs' — штуки (масса = Вес серии × шт); 'mass' — вес по букве исходника (масса = qty).
MeasureKind = Literal["pcs", "mass"]

#: Окно 145: остатки читаются ИЗ ДВИЖЕНИЙ регистров (аналог виртуальной .Остатки 1С) —
#: «вечный» итог .Итоги@сентинел терял ~88 % резервных серий (сверка 135: покрытие
#: резервных серий 6 878 из 58 150; из движений 51 928 из 58 250 ключей) и молча резал
#: внутренние соединения веток «Резерв»/хвоста (Разбор: drafts/sverka-135-2026-11-16.md).
_T2M = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.ТоварыНаСкладах2]"
_TPM = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.ТоварыВПути]"
_REZ = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада]"
#: Мёртвый источник (правило 2 data-freshness: данные 2023-09-24) — упомянут, чтобы не вернуть
#: при правках: живой источник резерва — `_REZ` (движения) и ТОЛЬКО он.
_REZ_FORBIDDEN = "РегистрыНакопления.РезервированиеТоваровСоСклада.Итоги"
_SKL = "bigsoft5_bi_storage.dbo.[Справочники.Склады]"
_POD = "bigsoft5_bi_storage.dbo.[Справочники.Подразделения]"
#: Окно 152: справочник синхронизирован в BI (замер 2026-11-23) — наименование группировки
#: склада для анти-фильтра ДопРозн и веток «ОСП ТТ» классификации таб2.
_GRUP = "bigsoft5_bi_storage.dbo.[Справочники.ГруппировкиСкладов]"
#: Окно 153: справочник направлений бизнеса — резолв имени по binary-GUID ссылки
#: (Склады.НаправлениеБизнеса стал GUID при починке реплики 19–23.11; замер 23.11).
_NBB = "bigsoft5_bi_storage.dbo.[Справочники.НаправленияБизнеса]"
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
_SQL_DECLARE = """
DECLARE @nb_opt nvarchar(100) = ?, @nb_ret nvarchar(100) = ?, @nb_ecom nvarchar(100) = ?,
        @tnom binary(16) = ?, @shish binary(16) = ?, @wholesale binary(16) = ?,
        @podrad binary(16) = ?, @jerum binary(16) = ?, @sentinel datetime2 = ?;
"""

#: «В ИЕРАРХИИ(&ОптоваяТорговля)»: корень + все потомки. Один источник для двух потребителей —
#: материализованный фазой 1 `#opt_h` (окно 160) читают и `#kzh_sales` (анти-соединение «без
#: продаж»), и гейт опт-классификации таб2 (проходной CTE `opt_h` в `_CATALOG`): обе стороны
#: обязаны видеть одну и ту же иерархию. До окна рекурсия пересобиралась каждым fetch веток
#: (10×) и фазой 1 для #kzh_sales.
_OPT_H_RECURSIVE = f"""opt_h AS (
    -- «В ИЕРАРХИИ(&ОптоваяТорговля)»: корень + все потомки (гейт опт-классификации таб2)
    SELECT Ссылка FROM {_KON} WHERE Ссылка = @wholesale
    UNION ALL
    SELECT k.Ссылка FROM {_KON} k JOIN opt_h h ON k.Родитель = h.Ссылка
)"""

#: Каталоги классификации (таб2) — общие для всех веток; CTE, на которые конкретная ветка не
#: ссылается, сервером не материализуются (CTE — определения, а не материализации).
_CATALOG = f"""
WITH tek AS (
    SELECT MAX(Период) AS d FROM {_KURS}
),
shish AS (
    -- «Склад В ИЕРАРХИИ(&ШиШ)»: читает материализованный фазой 1 #skl (окно 143)
    SELECT Ссылка FROM #skl WHERE Ссылка = @shish OR Родитель = @shish
),
opt_h AS (
    -- Окно 160: проходной CTE — рекурсия материализована фазой 1 в #opt_h (механика 143)
    SELECT Ссылка FROM #opt_h
)
"""

#: Вспомогательные дедупликации над материализованными агрегатами фазы 1 — правые стороны
#: hash-анти-соединений (У3): одна строка на ключ вместо коррелированного NOT EXISTS по живым
#: строкам на каждую внешнюю строку.


#: Фаза 1 (У4): агрегаты источников — в #tmp одной проходкой каждой таблицы. SET NOCOUNT ON,
#: чтобы единственным результатом батча был итоговый SELECT счётчиков (fetch_all ждёт result set).
#: Батч выполняется БЕЗ параметров (см. `_phase1_sql_literal`): ODBC-подготовленный батч
#: (sp_prepexec через `?`) держит созданные им #tmp в области хэндла инструкции, и таблицы
#: исчезают при его освобождении — замер окна 139: после параметризованной фазы 1 ветки падали
#: «Invalid object name '#rez'» при живом соединении.
_PHASE1 = "SET NOCOUNT ON;\n" + _SQL_DECLARE + f"""
IF OBJECT_ID('tempdb..#t2i') IS NOT NULL DROP TABLE #t2i;
IF OBJECT_ID('tempdb..#tpi') IS NOT NULL DROP TABLE #tpi;
IF OBJECT_ID('tempdb..#rez') IS NOT NULL DROP TABLE #rez;
IF OBJECT_ID('tempdb..#ust') IS NOT NULL DROP TABLE #ust;
IF OBJECT_ID('tempdb..#tabser') IS NOT NULL DROP TABLE #tabser;
IF OBJECT_ID('tempdb..#kzh_real') IS NOT NULL DROP TABLE #kzh_real;
IF OBJECT_ID('tempdb..#kzh_sales') IS NOT NULL DROP TABLE #kzh_sales;
IF OBJECT_ID('tempdb..#opt_h') IS NOT NULL DROP TABLE #opt_h;
IF OBJECT_ID('tempdb..#ser') IS NOT NULL DROP TABLE #ser;
IF OBJECT_ID('tempdb..#skl') IS NOT NULL DROP TABLE #skl;
IF OBJECT_ID('tempdb..#dop') IS NOT NULL DROP TABLE #dop;
IF OBJECT_ID('tempdb..#obl') IS NOT NULL DROP TABLE #obl;
IF OBJECT_ID('tempdb..#rezpd') IS NOT NULL DROP TABLE #rezpd;
IF OBJECT_ID('tempdb..#rozzd') IS NOT NULL DROP TABLE #rozzd;
IF OBJECT_ID('tempdb..#zvd') IS NOT NULL DROP TABLE #zvd;

-- Окно 145: ТоварыНаСкладах2.Остатки := пересчёт ИЗ ДВИЖЕНИЙ (аналог виртуальной .Остатки
-- 1С; до окна читался «вечный» итог .Итоги@сентинел — тот терял ~88 % резервных серий,
-- сверка 135). HAVING <> 0 воспроизводит виртуальную таблицу (ненулевые остатки), как у
-- #tpi/#rez. Замер probe145 16.11: ненулевых 396 494 строк (вечный итог давал 374 121).
SELECT d.Склад, d.Номенклатура, d.СерияНоменклатуры,
       SUM(CASE WHEN d.ВидДвижения = 0 THEN d.КоличествоШт ELSE -d.КоличествоШт END) AS qty
INTO #t2i
FROM {_T2M} d
JOIN {_NOM} n ON n.Ссылка = d.Номенклатура
WHERE d.Активность = 0x01 AND d.AdmDeleted IS NULL AND n.ТипНоменклатуры = @tnom
GROUP BY d.Склад, d.Номенклатура, d.СерияНоменклатуры
HAVING SUM(CASE WHEN d.ВидДвижения = 0 THEN d.КоличествоШт ELSE -d.КоличествоШт END) <> 0;

-- Окно 145: ТоварыВПути.Остатки := пересчёт ИЗ ДВИЖЕНИЙ (та же причина, что у #t2i).
-- HAVING <> 0 — виртуальная таблица возвращает ненулевые балансы (аномалия поезда 11.11:
-- читаемый срез без отбора нулей раздувался до 9,47 млн строк).
SELECT d.СкладПолучатель, d.Номенклатура, d.СерияНоменклатуры,
       SUM(CASE WHEN d.ВидДвижения = 0 THEN d.КоличествоШт ELSE -d.КоличествоШт END) AS qty
INTO #tpi
FROM {_TPM} d
JOIN {_NOM} n ON n.Ссылка = d.Номенклатура
WHERE d.Активность = 0x01 AND d.AdmDeleted IS NULL AND n.ТипНоменклатуры = @tnom
GROUP BY d.СкладПолучатель, d.Номенклатура, d.СерияНоменклатуры
HAVING SUM(CASE WHEN d.ВидДвижения = 0 THEN d.КоличествоШт ELSE -d.КоличествоШт END) <> 0;

-- Окно 160: кластерный индекс #tpi (образец IX_t2i): до окна индекс был только у #t2i —
-- полу-соединения веток «Пути» по СкладПолучатель шли сканом без порядка.
CREATE CLUSTERED INDEX IX_tpi ON #tpi (СкладПолучатель, СерияНоменклатуры);

-- Резерв...Остатки := живые движения (.Итоги резерва ЗАПРЕЩЕНА); остаток по всем измерениям
-- регистра <> 0 — как виртуальная .Остатки 1С (включая отрицательные — их видит анти-условие)
SELECT r.Склад, r.Заявка, r.Номенклатура, r.СерияНоменклатуры, r.КонтрагентСклад,
       r.ДокументРезервирования,
       SUM(CASE WHEN r.ВидДвижения = 0 THEN r.КоличествоШт ELSE -r.КоличествоШт END) AS ost
INTO #rez
FROM {_REZ} r
WHERE r.Активность = 0x01 AND r.AdmDeleted IS NULL
GROUP BY r.Склад, r.Заявка, r.Номенклатура, r.СерияНоменклатуры, r.КонтрагентСклад,
         r.ДокументРезервирования
HAVING SUM(CASE WHEN r.ВидДвижения = 0 THEN r.КоличествоШт ELSE -r.КоличествоШт END) <> 0;

-- Окно 160: кластерный индекс #rez — соединение веток «Резерв» #t2i×#rez по
-- СерияНоменклатуры (+Склад через #skl rs) шло без ищущей структуры; гипотеза деградации
-- ветки 6 поезда 3.12 (553,6 с из 895,8, 92 % прироста — §12 протокола замера).
CREATE CLUSTERED INDEX IX_rez ON #rez (СерияНоменклатуры, Склад);

-- УстановкаМестаХранения (проведённые): транзитные выходы (дата + КонтрагентСклад + вид
-- договора документа-основания — основание установки это заявка). Окно 148 (сверка 135,
-- docs/drafts/sverka-135-2026-11-18.md): ТЧ установок содержит многократные (серия, дата)
-- (повторные строки одного документа, ссылки-дубли), а _B8/_B9 джойнят #ust по ser внутри
-- подзапроса и по (ser, d=MAX) снаружи — каждая лишняя строка #ust размножала строку
-- транзитного остатка (Казань-транзит: 578 строк «Ост» на 27 серий, повторы до 338; ×2-класс
-- сверки). У 1С внешний уровень ОстТранз/ПутиТранз свёрнут СГРУППИРОВАТЬ ПО без агрегатов
-- (неявный DISTINCT) — семантика «одна установка на серию»; фиксируем её здесь: одна строка
-- на серию — максимальная дата; при совпадении даты у разных документов тай-брейк — одна
-- строка по старшей ссылке (Ссылка DESC, детерминированный).
WITH ust AS (
    SELECT t.СерияНоменклатуры AS ser, u.Дата AS d, u.КонтрагентСклад AS ks, dv.ВидДоговора AS vid,
           ROW_NUMBER() OVER (PARTITION BY t.СерияНоменклатуры
                              ORDER BY u.Дата DESC, u.Ссылка DESC) AS rn
    FROM {_USTT} t
    JOIN {_UST} u ON u.Ссылка = t.Ссылка AND u.Проведен = 0x01
    LEFT JOIN {_ZAV} zv ON zv.Ссылка = u.ДокументОснование
    LEFT JOIN {_DOG} dv ON dv.Ссылка = zv.ДоговорКонтрагента
    WHERE t.AdmDeleted IS NULL  -- AdmDeleted у шапок документов в BI нет (замер 09.11) — только у ТЧ
)
SELECT ser, d, ks, vid
INTO #ust
FROM ust
WHERE rn = 1;

-- ПутиКЗХ (У4): кандидаты и продажи материализуются здесь по образцу #t2i/#tpi — один скан
-- Реализаций ДжеРум за месяц (узкий выход: серия × контрагент-склад) и один скан Продаж
-- опт-иерархии за месяц; в ветке 10 оставлены только соединения индексированных #tmp (run3:
-- 3939,6 с на 4833 строки — LEFT JOIN живых Продаж вырождался в nested loops). Анти-соединение
-- по #tabser остаётся в ветке 10: #tabser заполняется сериями веток 1–9 ПОСЛЕ фазы 1.
-- ТекДата = MAX(Период) курсов — то же значение, что CTE `tek` каталога веток.
DECLARE @kzh_from datetime2 = DATEADD(month, -1, (SELECT MAX(Период) FROM {_KURS}));
-- Окно 154: ДокументОснование реализаций Джерум — полиморфно (замер 24.11: 89/89 документов
-- вид 0x2F36 «УстановкаМестаХраненияСерийНоменклатуры», заявок нет) — адресат читается
-- COALESCE-ом из обоих видов, как в 1С («Ссылка.ДокументОснование.КонтрагентСклад»); GUID
-- 1С глобально уникален — двойного матча не бывает. ks_ust — служебный признак «ks взят из
-- установки» для счётчика фазы 1 (наблюдаемость, одна строка лога).
SELECT rt.СерияНоменклатуры AS ser,
       COALESCE(zv.КонтрагентСклад, ust2.КонтрагентСклад) AS ks,
       CASE WHEN ust2.КонтрагентСклад IS NOT NULL THEN 1 ELSE 0 END AS ks_ust
INTO #kzh_real
FROM {_REALT} rt
JOIN {_REAL} rl ON rl.Ссылка = rt.Ссылка
LEFT JOIN {_ZAV} zv ON zv.Ссылка = rl.ДокументОснование
LEFT JOIN {_UST} ust2 ON ust2.Ссылка = rl.ДокументОснование
WHERE rl.Дата > @kzh_from
  AND rl.Контрагент = @jerum
  AND rl.Проведен = 0x01
  AND rt.AdmDeleted IS NULL  -- у шапки Реализации AdmDeleted нет — только у ТЧ
GROUP BY rt.СерияНоменклатуры, zv.КонтрагентСклад, ust2.КонтрагентСклад;

-- Окно 160: опт-иерархия материализуется фазой 1 (механика 143): рекурсивный CTE opt_h
-- пересобирался каждым fetch веток (гейт опт-классификации таб2, 10×) и здесь же для
-- #kzh_sales — теперь оба потребителя читают один #opt_h.
WITH {_OPT_H_RECURSIVE}
SELECT Ссылка INTO #opt_h FROM opt_h;

CREATE CLUSTERED INDEX IX_opt_h ON #opt_h (Ссылка);

SELECT pr.СерияНоменклатуры AS ser, SUM(pr.КоличествоШт) AS q
INTO #kzh_sales
FROM {_PRODAZH} pr
WHERE pr.Период > @kzh_from
  AND pr.Контрагент IN (SELECT Ссылка FROM #opt_h)
GROUP BY pr.СерияНоменклатуры;

CREATE CLUSTERED INDEX IX_kzh_real ON #kzh_real (ser);
CREATE CLUSTERED INDEX IX_kzh_sales ON #kzh_sales (ser);

-- Окно 160: серии материализуются фазой 1 (механика 143): живой _SER (34,4 млн строк)
-- джойнился каждым fetch (ветки «Резерв»/транзиты/КЗХ и хвост таб2 — LEFT JOIN по Ссылке).
-- Ключи — фактическое множество серий агрегатов фазы 1 (#t2i/#tpi/#rez/#kzh_real): ровно
-- те серии, к которым джойнятся ветки и хвост; одна проходка _SER хэш-соединением.
SELECT s.Ссылка, s.Вес, s.Владелец
INTO #ser
FROM (
    SELECT СерияНоменклатуры AS ser FROM #t2i
    UNION
    SELECT СерияНоменклатуры FROM #tpi
    UNION
    SELECT СерияНоменклатуры FROM #rez
    UNION
    SELECT ser FROM #kzh_real
) k
JOIN {_SER} s ON s.Ссылка = k.ser;

CREATE CLUSTERED INDEX IX_ser ON #ser (Ссылка);

-- Окно 143 (механика 139/КЗХ): каталоги и анти-ключи домена — материализация фазы 1.
-- До окна они были инлайн-CTE и пересобирались КАЖДЫМ fetch веток (ветка 2 «Ост» РОЗН:
-- 559,5–995,8 с на 247 501 строку — nested loops по CTE); теперь один расчёт на домен
-- + кластерные индексы tempdb.
SELECT s.Ссылка, s.Родитель, s.Наименование, nbb.Наименование AS nb,
       s.Подразделение, p.Наименование AS pod_name, s.ГруппировкаСклада
INTO #skl
FROM {_SKL} s
LEFT JOIN {_POD} p ON p.Ссылка = s.Подразделение
LEFT JOIN {_NBB} nbb ON nbb.Ссылка = s.НаправлениеБизнеса;

CREATE CLUSTERED INDEX IX_skl ON #skl (Ссылка);

-- ДопРозн, РОЗН дословно (решение владельца №1; задвоенное условие « ТТ%» ветки секций
-- сохранено намеренно). Окно 152: анти-фильтр «НЕ ГруппировкаСклада ПОДОБНО "Магазины
-- ОСП%" ИЛИ NULL» дословно из ДопРозн (out/Запрос_1с.txt, строки 17–52) — справочник
-- ГруппировкиСкладов синхронизирован в BI (замер 2026-11-23).
-- Окно 153: НБ — binary-GUID, имя резолвится LEFT JOIN-ом Справочники.НаправленияБизнеса
-- (обе части UNION); условия НБ — только в первой части, дословно из 1С (строки 31–32).
-- Окно 154: пустая ссылка НБ выгружена репликатором нулевым GUID — строки с таким ключом в
-- справочнике нет → имя NULL → «<> &Розница» в SQL даёт UNKNOWN и роняет НБ-сироты (острова),
-- а 1С для пустой ссылки считает НЕ-Розница = ИСТИНА. NULL-политика: имя NULL ⇒ НЕ-Розница/
-- НЕ-Еком (сверка 135, корень 1: −10 542,45 г «Ост» + 96,10 г «Пути» только-эталон).
SELECT DISTINCT podn.Ссылка, @nb_ret AS nb
INTO #dop
FROM (
    SELECT s.Ссылка
    FROM {_SKL} s
    LEFT JOIN {_POD} p  ON p.Ссылка = s.Подразделение
    LEFT JOIN {_POD} pp ON pp.Ссылка = p.Родитель
    LEFT JOIN {_GRUP} gg ON gg.Ссылка = s.ГруппировкаСклада
    LEFT JOIN {_NBB} nbb ON nbb.Ссылка = s.НаправлениеБизнеса
    WHERE (s.Наименование LIKE N'%розн%'
            OR p.Наименование LIKE N'%розн%'
            OR pp.Наименование LIKE N' ТТ%')
      AND (nbb.Наименование IS NULL
           OR (nbb.Наименование <> @nb_ret AND nbb.Наименование <> @nb_ecom))
      AND (gg.Наименование NOT LIKE N'Магазины ОСП%' OR gg.Наименование IS NULL)
    UNION ALL
    SELECT DISTINCT s.Родитель
    FROM {_SKL} s
    LEFT JOIN {_POD} p  ON p.Ссылка = s.Подразделение
    LEFT JOIN {_POD} pp ON pp.Ссылка = p.Родитель
    LEFT JOIN {_GRUP} gg ON gg.Ссылка = s.ГруппировкаСклада
    LEFT JOIN {_NBB} nbb ON nbb.Ссылка = s.НаправлениеБизнеса
    WHERE (s.Наименование LIKE N'%розн%'
            OR p.Наименование LIKE N'%розн%'
            OR pp.Наименование LIKE N' ТТ%'
            OR pp.Наименование LIKE N' ТТ%')
      AND s.Наименование LIKE N'%секц%'
      AND (gg.Наименование NOT LIKE N'Магазины ОСП%' OR gg.Наименование IS NULL)
) podn
WHERE podn.Ссылка IS NOT NULL;

CREATE CLUSTERED INDEX IX_dop ON #dop (Ссылка);

-- Область веток (obl): по одному складу (Ссылка) на ключ — строки #skl приоритетны, #dop
-- добавляет только склады вне #skl-области (анти-соединение по Ссылка). Окно 147, сверка 135
-- класс А (docs/drafts/sverka-135-2026-11-17.md): оптовая « ТТ»-секция (НБ=Опт, родитель
-- ПОДРАЗДЕЛЕНИЯ « ТТ РАБОТАЮЩИЕ», имя «%секц%») попадала в #obl двумя строками — (склад,
-- opt) из #skl и (склад, ret) из #dop; ветки «Ост» ОПТ (_B1) и «Ост» РОЗН (_B2) брали её
-- обе → масса ×2 (Ростов «Золотой Вавилон»: эталон движений 2 780,92 г, захват был
-- 5 561,84 = ровно ×2).
-- Отличие от 1С: оптовые НЕ-«Магазины ОСП%» 'розн'-склады 1С держит в ОбластиСкладов двумя
-- строками (материально пусто); фиксируем семантику «одна ветка на склад по НБ справочника».
SELECT Ссылка, nb
INTO #obl
FROM (
    SELECT Ссылка, nb FROM #skl WHERE nb IN (@nb_opt, @nb_ret, @nb_ecom)
    UNION
    SELECT d.Ссылка, @nb_ret AS nb
    FROM #dop d
    WHERE NOT EXISTS (SELECT 1 FROM #skl k
                      WHERE k.Ссылка = d.Ссылка
                        AND k.nb IN (@nb_opt, @nb_ret, @nb_ecom))
) ob;

CREATE CLUSTERED INDEX IX_obl ON #obl (Ссылка, nb);

-- Анти-ключи резерва (rezpd), по одному на ключ: правые стороны hash-анти-соединений
-- «свободно от резерва» веток «Ост» (≡ исходный NOT EXISTS rez по Подразделение+Серия)
SELECT DISTINCT rs.Подразделение AS pod, rr.СерияНоменклатуры AS ser
INTO #rezpd
FROM #rez rr
JOIN #skl rs ON rs.Ссылка = rr.Склад;

CREATE CLUSTERED INDEX IX_rezpd ON #rezpd (pod, ser);

-- ОстДляПроверки (rozzd): серии с живым розничным остатком области на НЕ-«%ответ%» складе,
-- свободные от резерва (внутреннее анти-соединение исходной ветки — здесь по #rezpd)
SELECT DISTINCT o2.СерияНоменклатуры AS ser
INTO #rozzd
FROM #t2i o2
JOIN #skl s2 ON s2.Ссылка = o2.Склад
LEFT JOIN #rezpd z2 ON z2.pod = s2.Подразделение AND z2.ser = o2.СерияНоменклатуры
WHERE o2.Склад IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret, @nb_ecom))
  AND s2.Наименование NOT LIKE N'%ответ%'
  AND z2.ser IS NULL;

CREATE CLUSTERED INDEX IX_rozzd ON #rozzd (ser);

-- Заявка → Договор → ВидДоговора (zvd): дедуп по заявке (колонка Таб)
SELECT DISTINCT r.Заявка AS req, dv.ВидДоговора AS vid
INTO #zvd
FROM #rez r
LEFT JOIN {_ZAV} zv ON zv.Ссылка = r.Заявка
LEFT JOIN {_DOG} dv ON dv.Ссылка = zv.ДоговорКонтрагента;

CREATE CLUSTERED INDEX IX_zvd ON #zvd (req);

-- Ветка 2: соединения #t2i×#skl/#rezpd по складу+серии — кластерный индекс (образец IX_kzh_*)
CREATE CLUSTERED INDEX IX_t2i ON #t2i (Склад, СерияНоменклатуры);

SELECT N'#t2i' AS tbl, COUNT(*) AS cnt FROM #t2i
UNION ALL SELECT N'#tpi', COUNT(*) FROM #tpi
UNION ALL SELECT N'#rez', COUNT(*) FROM #rez
UNION ALL SELECT N'#ust', COUNT(*) FROM #ust
UNION ALL SELECT N'#kzh_real', COUNT(*) FROM #kzh_real
UNION ALL SELECT N'#kzh_ustks', ISNULL(SUM(ks_ust), 0) FROM #kzh_real
UNION ALL SELECT N'#kzh_sales', COUNT(*) FROM #kzh_sales
UNION ALL SELECT N'#skl', COUNT(*) FROM #skl
UNION ALL SELECT N'#dop', COUNT(*) FROM #dop
UNION ALL SELECT N'#obl', COUNT(*) FROM #obl
UNION ALL SELECT N'#rezpd', COUNT(*) FROM #rezpd
UNION ALL SELECT N'#rozzd', COUNT(*) FROM #rozzd
UNION ALL SELECT N'#zvd', COUNT(*) FROM #zvd
UNION ALL SELECT N'#opt_h', COUNT(*) FROM #opt_h
UNION ALL SELECT N'#ser', COUNT(*) FROM #ser;
"""

# --- Ветки единого запроса (У2): группы с общим входом — один fetch на группу (окно 160) -------
# Тела дословны исходному единому запросу с точностью до имён материализованных агрегатов
# (#t2i/#tpi/#rez/#ust) и каталогов фазы 1 (#skl/#obl/#rezpd/#rozzd/#zvd — окно 143; #ser —
# окно 160); одноформенные ветки с общим входом слиты дизъюнкцией предикатов, транзиты и
# ПутиКЗХ — члены UNION ALL своей группы.

#: Окно 160 (кандидат (1) §12): три ветки «Ост» слиты ОДНИМ запросом — вход
#: #t2i×#skl×#rezpd читается один раз на группу (было: три прохода). Слияние законно:
#: * предикаты веток инвариантны ключам GROUP BY (Склад/Серия — ключи группы; наименование
#:   склада и анти-ключи z/w — функции тех же ключей), дизъюнкция не меняет состав строк
#:   ни одной группы агрегации;
#: * дизъюнкты попарно непересекающиеся: НБ-область #obl даёт одну строку на склад (окно 147)
#:   — ОПТ против РОЗН/Еком, «%ответ%» против НЕ-«%ответ%» — UNION ALL исходного запроса и
#:   слитный OR дают одно мультимножество строк (живой контроль байт-в-байт, заморозка 160).
#: LEFT JOIN #rozzd добавлен общим для всех строк (у ветки «%ответ%» он был): #rozzd
#: дедуплицирован по серии — соединение не размножает строки; w.ser IS NULL стоит только
#: в дизъюнкте ветки 3.
_B123 = """
    -- «Ост» ОПТ: область опта, свободные от резерва, не «%транз%», не «%клейм%»;
    -- «Ост» РОЗН (не «%ответ%»); «Ост» РОЗН «%ответ%» с дедупликацией серий через
    -- ОстДляПроверки — дословные предикаты трёх веток в дизъюнкции
    SELECT o.Склад AS sklad, o.Склад AS skladost, N'Ост' AS pole1, o.СерияНоменклатуры AS ser,
           o.Номенклатура AS nom, CAST(NULL AS binary(16)) AS vid,
           CAST(NULL AS binary(16)) AS dokrez, 'pcs' AS kind, SUM(o.qty) AS qty
    FROM #t2i o
    JOIN #skl s ON s.Ссылка = o.Склад
    LEFT JOIN #rezpd z ON z.pod = s.Подразделение AND z.ser = o.СерияНоменклатуры
    LEFT JOIN #rozzd w ON w.ser = o.СерияНоменклатуры
    WHERE z.ser IS NULL
      AND (
           (o.Склад IN (SELECT Ссылка FROM #obl WHERE nb = @nb_opt)
            AND s.Наименование NOT LIKE N'%транз%'
            AND s.Наименование NOT LIKE N'%клейм%')
        OR (o.Склад IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret, @nb_ecom))
            AND s.Наименование NOT LIKE N'%ответ%')
        OR (o.Склад IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret, @nb_ecom))
            AND s.Наименование LIKE N'%ответ%'
            AND w.ser IS NULL)
      )
    GROUP BY o.Склад, o.СерияНоменклатуры, o.Номенклатура
"""

#: Окно 160: «Пути» ОПТ и «Пути» РОЗН слиты дизъюнкцией (НБ-области #obl непересекающиеся,
#: предикаты инвариантны ключам GROUP BY — СкладПолучатель). JOIN #skl добавлен общим: у ОПТ
#: он был для фильтров наименований, у РОЗН появился с окном; #obl ⊆ #skl и один склад —
#: одна строка #skl, соединение тотально и строки РОЗН не меняет; фильтры наименований —
#: только в ОПТ-дизъюнкте (у РОЗН их нет дословно).
_B45 = """
    -- «Пути» ОПТ: не «%Возвр%», не «%ГП%», не «%транз%», не «%пробир%»;
    -- «Пути» РОЗН (дословно, без фильтров наименований) — дизъюнкция двух веток
    SELECT i.СкладПолучатель AS sklad, CAST(NULL AS binary(16)) AS skladost, N'Пути' AS pole1,
           i.СерияНоменклатуры AS ser, i.Номенклатура AS nom, CAST(NULL AS binary(16)) AS vid,
           CAST(NULL AS binary(16)) AS dokrez, 'pcs' AS kind, SUM(i.qty) AS qty
    FROM #tpi i
    JOIN #skl s ON s.Ссылка = i.СкладПолучатель
    WHERE (i.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb = @nb_opt)
           AND s.Наименование NOT LIKE N'%Возвр%'
           AND s.Наименование NOT LIKE N'%ГП%'
           AND s.Наименование NOT LIKE N'%транз%'
           AND s.Наименование NOT LIKE N'%пробир%')
       OR i.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret, @nb_ecom))
    GROUP BY i.СкладПолучатель, i.СерияНоменклатуры, i.Номенклатура
"""

#: Окно 160: главная и дополнительная ветки «Резерв» слиты дизъюнкцией — соединение
#: #t2i×#rez×#skl×#ser (общий вход) исполняется один раз. Дизъюнкты непересекающиеся:
#: главная требует (Склад НБ=Опт ИЛИ КонтрагентСклад НБ=Розн/Еком), доп ОПТ — (Склад
#: НБ<>Опт И КонтрагентСклад НБ=Опт); предикаты инвариантны ключам GROUP BY
#: (Склад/КонтрагентСклад — ключи группы). Мера исходника — SUM(Вес серии) → kind='mass'.
_B67 = """
    -- «Резерв» главная: (склад опта, контрагент любой) ИЛИ (розничный контрагент-склад);
    -- «Резерв» доп ОПТ: Склад.НБ <> &Опт И КонтрагентСклад.НБ = &Опт (контрагент-склад с
    -- НБ=Опт — это склад: НБ в реплике есть только у складов); соединение INNER по
    -- Подразделение+Серия
    SELECT rr.КонтрагентСклад AS sklad, o.Склад AS skladost, N'Резерв' AS pole1,
           rr.СерияНоменклатуры AS ser, rr.Номенклатура AS nom,
           zvd.vid AS vid, rr.ДокументРезервирования AS dokrez, 'mass' AS kind,
           SUM(ISNULL(ser.Вес, 0)) AS qty
    FROM #t2i o
    JOIN #skl s ON s.Ссылка = o.Склад
    JOIN #rez rr ON rr.СерияНоменклатуры = o.СерияНоменклатуры
    JOIN #skl rs ON rs.Ссылка = rr.Склад AND rs.Подразделение = s.Подразделение
    LEFT JOIN #ser ser ON ser.Ссылка = rr.СерияНоменклатуры
    LEFT JOIN #zvd zvd ON zvd.req = rr.Заявка
    WHERE rr.ost > 0
      AND (
           (o.Склад IN (SELECT Ссылка FROM #obl WHERE nb = @nb_opt)
            OR rr.КонтрагентСклад IN (SELECT Ссылка FROM #obl WHERE nb IN (@nb_ret, @nb_ecom)))
        OR (s.nb <> @nb_opt
            AND rr.КонтрагентСклад IN (SELECT Ссылка FROM #skl WHERE nb = @nb_opt))
      )
    GROUP BY rr.КонтрагентСклад, o.Склад, rr.СерияНоменклатуры, rr.Номенклатура, zvd.vid,
             rr.ДокументРезервирования
"""

_B8 = """
    -- Транзит «Ост» (выход ОстТранз): дата установки < ТекДата−2мес → Склад, иначе КонтрагентСклад
    -- установки; СкладОст = Склад остатка; мера — шт (kind='pcs')
    SELECT CASE WHEN u.d < DATEADD(month, -2, tek.d) THEN t.Склад ELSE u.ks END AS sklad,
           t.Склад AS skladost, N'Ост' AS pole1, t.СерияНоменклатуры AS ser, t.nom AS nom,
           u.vid AS vid, CAST(NULL AS binary(16)) AS dokrez, 'pcs' AS kind, t.qty AS qty
    FROM (
        SELECT o.Склад, SUM(o.qty) AS qty, o.СерияНоменклатуры, ser2.Владелец AS nom, MAX(u.d) AS d
        FROM #t2i o
        JOIN #skl s ON s.Ссылка = o.Склад
        LEFT JOIN #ser ser2
             ON ser2.Ссылка = o.СерияНоменклатуры
        LEFT JOIN #ust u ON u.ser = o.СерияНоменклатуры
        LEFT JOIN #rezpd z ON z.pod = s.Подразделение AND z.ser = o.СерияНоменклатуры
        WHERE o.Склад IN (SELECT Ссылка FROM #obl WHERE nb = @nb_opt)
          AND s.Наименование LIKE N'%транз%'
          AND z.ser IS NULL
        GROUP BY o.Склад, o.СерияНоменклатуры, ser2.Владелец
    ) t
    LEFT JOIN #ust u ON u.ser = t.СерияНоменклатуры AND u.d = t.d
    CROSS JOIN tek
"""

_B9 = """
    -- Транзит «Пути» (выход ПутиТранз): Склад = КонтрагентСклад установки, СкладОст =
    -- СкладПолучатель, мера исходника — Вес серии (kind='mass'); серия — не пустая ссылка
    SELECT u.ks AS sklad, i.СкладПолучатель AS skladost, N'Пути' AS pole1,
           i.СерияНоменклатуры AS ser, ser.Владелец AS nom, u.vid AS vid,
           CAST(NULL AS binary(16)) AS dokrez, 'mass' AS kind, ISNULL(ser.Вес, 0) AS qty
    FROM (
        SELECT i2.СерияНоменклатуры, MAX(u.d) AS d, i2.СкладПолучатель
        FROM #tpi i2
        JOIN #skl s ON s.Ссылка = i2.СкладПолучатель
        LEFT JOIN #ust u ON u.ser = i2.СерияНоменклатуры
        WHERE i2.СкладПолучатель IN (SELECT Ссылка FROM #obl WHERE nb = @nb_opt)
          AND s.Наименование LIKE N'%транз%'
          AND i2.СерияНоменклатуры <> 0x00000000000000000000000000000000
        GROUP BY i2.СерияНоменклатуры, i2.СкладПолучатель
    ) i
    LEFT JOIN #ust u ON u.ser = i.СерияНоменклатуры AND u.d = i.d
    LEFT JOIN #ser ser ON ser.Ссылка = i.СерияНоменклатуры
"""

#: ПутиКЗХ — последняя группа (отдельный fetch, до окна 160 — десятый): читает ТОЛЬКО фазовые
#: агрегаты #kzh_real/#kzh_sales (материализованы
#: фазой 1 с кластерными индексами, У4): в run3 ветка стоила 3939,6 с на 4833 строки — LEFT JOIN
#: живых Продаж и Реализаций без индексов вырождался в nested loops. Оба анти-соединения дословны:
#: «серия не в Таб» — LEFT JOIN #tabser … IS NULL (фактическое множество сырых серий веток 1–9
#: вместо NOT EXISTS по всему объединению `таб`, которого после разбивки нигде нет), «без продаж
#: за месяц» — HAVING SUM(pq.q) IS NULL (≡ исходному HAVING SUM(pr.КоличествоШт) IS NULL: NULL
#: суммы ⇔ строк продаж у серии не было).
_B10 = """
    SELECT ks AS sklad, CAST(NULL AS binary(16)) AS skladost, N'Пути' AS pole1, ser AS ser,
           nom AS nom, CAST(NULL AS binary(16)) AS vid, CAST(NULL AS binary(16)) AS dokrez,
           'mass' AS kind, qty AS qty
    FROM (
        -- ПутиКЗХ: реализации ДжеРум (дата > ТекДата−1мес, проведены — это #kzh_real), серии НЕ в
        -- объединённом Таб (сшивка п. 7.2 анализа; таб здесь — фазовое множество серий веток 1–9),
        -- без продаж в оптовой иерархии за месяц (#kzh_sales); мера — Вес серии
        SELECT kr.ks AS ks, kr.ser AS ser, ser.Владелец AS nom, ISNULL(ser.Вес, 0) AS qty
        FROM #kzh_real kr
        LEFT JOIN #tabser ts ON ts.ser = kr.ser
        LEFT JOIN #kzh_sales pq ON pq.ser = kr.ser
        LEFT JOIN #ser ser ON ser.Ссылка = kr.ser
        WHERE ts.ser IS NULL
          -- Окно 149: строки без адресата не выпускаются — вид основания реализаций Джерум
          -- (0x2F36) не джойнится к «Документы.Заявка» → ks NULL → сентинел «GUID:0000» в проводе
          -- (+9 670,68 г только-наш класс сверки); docs/drafts/sverka-135-2026-11-18.md
          AND kr.ks IS NOT NULL
        GROUP BY kr.ks, kr.ser, ser.Владелец, ser.Вес
        HAVING SUM(pq.q) IS NULL
    ) kzh
"""

#: Окно 149 (REQ-2): наблюдаемость отсечки — та же ветка 10 с обращённым предикатом
#: (`kr.ks IS NULL`) под COUNT: ровно те строки, которые НЕ вышли из `_B10`. Одна строка
#: лога рядом с логом ветки 10; провод, `CaptureMeta`/`meta_payload` и паспорт не трогаются —
#: внутренний фильтр домена, соседям не виден.
_KZH_NULLKS_COUNT = """
    SELECT COUNT(*) AS cnt
    FROM (
        SELECT kr.ks AS ks, kr.ser AS ser, ser.Владелец AS nom, ISNULL(ser.Вес, 0) AS qty
        FROM #kzh_real kr
        LEFT JOIN #tabser ts ON ts.ser = kr.ser
        LEFT JOIN #kzh_sales pq ON pq.ser = kr.ser
        LEFT JOIN #ser ser ON ser.Ссылка = kr.ser
        WHERE ts.ser IS NULL
          AND kr.ks IS NULL
        GROUP BY kr.ks, kr.ser, ser.Владелец, ser.Вес
        HAVING SUM(pq.q) IS NULL
    ) kzh
"""

#: Окно 160: ветки в порядке исходного UNION сливаются в ГРУППЫ с общим входом (кандидат (1)
#: §12) — один fetch на группу: «Ост»+транзит «Ост» (вход #t2i), «Пути»+транзит «Пути» (вход
#: #tpi), «Резерв» (вход #t2i×#rez), ПутиКЗХ (последним: анти-соединение видит #tabser веток
#: 1–9). Одноформенные ветки слиты дизъюнкцией (докстринги _B123/_B45/_B67); транзиты и
#: ПутиКЗХ — члены UNION ALL того же батча: пересечения между ЧЛЕНАМИ UNION ALL — часть
#: семантики исходного объединения `таб`, они не сливались.
_GROUPS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("«Ост» + транзит «Ост»", (_B123, _B8), "ветки 1–3 + 8"),
    ("«Пути» + транзит «Пути»", (_B45, _B9), "ветки 4–5 + 9"),
    ("«Резерв»", (_B67,), "ветки 6–7"),
    ("ПутиКЗХ", (_B10,), "ветка 10"),
)

#: Проекция `таб2` — общая для всех веток (дословный хвост исходного единого запроса).
_TAIL = f"""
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
    -- Окно 152: ветвь «ОСП ТТ» (ГруппировкаСклада «Магазины ОСП%») — дословно из таб2:
    -- ПОСЛЕ «Концепт», ДО «КЗХ»; справочник синхронизирован (замер 2026-11-23).
    CASE
        WHEN t.sklad IN (SELECT Ссылка FROM opt_h) OR s1.nb = @nb_opt THEN
            CASE
                WHEN t.sklad IN (SELECT Ссылка FROM shish) THEN N'Концепт'
                WHEN gg1.Наименование LIKE N'Магазины ОСП%' THEN N'ОСП ТТ'
                WHEN s1.pod_name LIKE N'%Казах%' OR s1.pod_name LIKE N'%ДжеРум%' THEN N'КЗХ'
                WHEN s1.pod_name LIKE N'%Переплав%' THEN N'Переплавка'
                WHEN s1.nb = @nb_opt THEN N'Опт'
                ELSE N'ОптКлиенты'
            END
        ELSE COALESCE(d.nb, s1.nb)
    END AS wh_type,
    -- таб2, ТипСкладОст: опт-ветка без Переплавки, ИНАЧЕ NULL; розничная — НБ СкладОст
    -- (ветка «ОСП ТТ» — та же позиция, окно 152)
    CASE
        WHEN s2.nb = @nb_opt THEN
            CASE
                WHEN t.skladost IN (SELECT Ссылка FROM shish) THEN N'Концепт'
                WHEN gg2.Наименование LIKE N'Магазины ОСП%' THEN N'ОСП ТТ'
                WHEN s2.pod_name LIKE N'%Казах%' OR s2.pod_name LIKE N'%ДжеРум%' THEN N'КЗХ'
                WHEN s2.nb = @nb_opt THEN N'Опт'
                ELSE NULL
            END
        ELSE s2.nb
    END AS wh_type_rest,
    t.kind AS measure_kind
FROM tab t
LEFT JOIN #skl s1 ON s1.Ссылка = t.sklad
LEFT JOIN #skl s2 ON s2.Ссылка = t.skladost
LEFT JOIN {_GRUP} gg1 ON gg1.Ссылка = s1.ГруппировкаСклада
LEFT JOIN {_GRUP} gg2 ON gg2.Ссылка = s2.ГруппировкаСклада
LEFT JOIN #dop d  ON d.Ссылка = t.sklad
LEFT JOIN #ser ser ON ser.Ссылка = t.ser
OPTION (MAXRECURSION 0)
"""


def _group_sql(arms: tuple[str, ...]) -> str:
    """Собрать полный запрос группы: параметры → каталоги → ветки группы как `tab` → таб2."""
    return (
        _SQL_DECLARE + _CATALOG + ",\ntab AS ("
        + "\n    UNION ALL\n".join(arms) + ")\n" + _TAIL
    )


def _sql_literal(value: object) -> str:
    """Значение параметра — SQL-литерал (только для констант модуля: строки/GUID-байты)."""
    if isinstance(value, bytes):
        return "0x" + value.hex().upper()
    if isinstance(value, str):
        return "N'" + value.replace("'", "''") + "'"
    raise TypeError(f"литерал фазы 1 не определён для {type(value)!r}")


def _phase1_sql_literal() -> str:
    """Фаза 1 без `?`: литералы подставляются ИЗ ТОГО ЖЕ кортежа `goods_balances_params()` —
    вторая копия значений не появляется, смена параметра меняет обе фазы одним источником."""
    sql = _PHASE1
    for value in goods_balances_params():
        sql = sql.replace("?", _sql_literal(value), 1)
    return sql


_TABSER_DDL = "SET NOCOUNT ON; CREATE TABLE #tabser (ser binary(16) NOT NULL);"
#: Кластерный индекс #tabser строится ПОСЛЕ вставок (один сорт вместо поддержки на каждом INSERT):
#: правые стороны анти-соединения ветки 10 без индексов — nested loops (причина 3939,6 с run3).
#: Индексы #kzh_* строятся фазой 1, рядом с их материализацией.
_TABSER_INDEX = "CREATE CLUSTERED INDEX IX_tabser ON #tabser (ser);"
#: Чанк VALUES одного INSERT (предел сервера — 1000 строк на INSERT). Литералы, не параметры:
#: ODBC-prepared INSERT прибивает bytes к varchar («Implicit conversion from data type varchar
#: to binary is not allowed», замер окна 139) — прямой батч с hex-литералами избавлен от
#: привязки типов и быстрее построчного executemany на три порядка.
_TABSER_CHUNK = 900


@dataclass(frozen=True)
class GoodsBalanceRow:
    """Строка товарного домена уровня `таб2` (зерно захвата — data-model.md §1–2)."""

    source: str                        # Поле1: Ост | Пути | Резерв
    qty: Decimal                       # «КоличествОстаток» исходника (шт у 'pcs', вес у 'mass')
    mass: Decimal                      # Вес серии × шт ('pcs') либо вес ('mass'); NULL-вес → 0
    series_ref: bytes                  # СерияНоменклатуры
    nomenclature_ref: bytes            # Номенклатура: колонка регистра (Ост/Пути/Резерв); Владелец серии (транзит/КЗХ — по канону)
    warehouse_ref: bytes               # Склад (у Резерва — КонтрагентСклад составного типа)
    warehouse_rest_ref: bytes | None   # СкладОст; пусто → сентинел 0^16 в отображении (окно 142, §13.3)
    wh_type: str | None                # ТипСклад (таб2)
    wh_type_rest: str | None           # ТипСкладОст (NULL по построению для не-складов)
    contract_type_d: bool              # Подряд (ВидДоговора = &Подряд; ЕСТЬNULL(…, ЛОЖЬ))
    measure_kind: MeasureKind          # служебная метка меры исходника (не измерение захвата)


def goods_balances_params() -> tuple[object, ...]:
    """Параметры DECLARE-блока, строго в порядке `?` (9 позиций — см. `_SQL_DECLARE`)."""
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
    rows = fetch_all(conn, _ADM_COUNTS_SQL, (CONTRACTOR_JEROOM,))
    return {str(r.tbl): int(r.cnt) for r in rows}


def _to_rows(rows: Iterable[pyodbc.Row], by_source: dict[str, int]) -> list[GoodsBalanceRow]:
    """Сырые строки ветки → `GoodsBalanceRow`; побочно копит счётчик по блокам."""
    result: list[GoodsBalanceRow] = []
    for r in rows:
        row = GoodsBalanceRow(
            source=str(r.source_code),
            qty=Decimal(r.qty) if r.qty is not None else Decimal(0),
            mass=Decimal(r.mass) if r.mass is not None else Decimal(0),
            series_ref=bytes(r.series_ref) if r.series_ref else b"\x00" * 16,
            nomenclature_ref=bytes(r.nomenclature_ref) if r.nomenclature_ref else b"\x00" * 16,
            warehouse_ref=bytes(r.warehouse_ref) if r.warehouse_ref else b"\x00" * 16,
            # Окно 142: правило приёмника §13.3 — ссылки ровно 32 hex, пустая = сентинел 32 нуля
            # (пустая ячейка у «Путей» дала бы 422 row_invalid; симметрия с :637–639).
            warehouse_rest_ref=bytes(r.warehouse_rest_ref) if r.warehouse_rest_ref else b"\x00" * 16,
            wh_type=str(r.wh_type) if r.wh_type is not None else None,
            wh_type_rest=str(r.wh_type_rest) if r.wh_type_rest is not None else None,
            contract_type_d=bool(r.contract_type_d),
            measure_kind=str(r.measure_kind),  # type: ignore[arg-type]
        )
        result.append(row)
        by_source[row.source] = by_source.get(row.source, 0) + 1
    return result


def _fill_tabser(conn: pyodbc.Connection, series: set[bytes]) -> None:
    """Материализовать #tabser — сырые серии веток 1–9 (правая сторона анти-соединения КЗХ).

    NULL-серий в источниках нет (замер 12.11: t2i/tpi/rez/ust — по нулю), поэтому множество сырых
    серий байт-в-байт совпадает с исходным `NOT EXISTS (SELECT 1 FROM таб …)`.
    """
    cursor = conn.cursor()
    try:
        cursor.execute(_TABSER_DDL)
        ordered = sorted(series)
        for start in range(0, len(ordered), _TABSER_CHUNK):
            chunk = ", ".join(f"({_sql_literal(s)})" for s in ordered[start:start + _TABSER_CHUNK])
            cursor.execute(f"INSERT INTO #tabser (ser) VALUES {chunk};")
        cursor.execute(_TABSER_INDEX)
    finally:
        cursor.close()


def fetch_goods_balances(conn: pyodbc.Connection) -> list[GoodsBalanceRow]:
    """Прочитать товарные остатки: товарные секции единого запроса, уровень таб2.

    Двухфазно (У2/У4): фаза 1 — агрегаты источников в #tmp одной проходкой (время фазы —
    одной строкой лога, окно 160); фаза 2 — группы веток с общим входом: один fetch на
    группу с логом «группа N: строк, время» (замена молчащего часами единого fetch поезда
    11.11; до окна 160 — по одному fetch на ветку). ПутиКЗХ — последней группой: его
    анти-соединение видит #tabser, заполненный фактическими сериями веток 1–9.
    """
    t0 = time.perf_counter()
    counts = fetch_all(conn, _phase1_sql_literal())
    t_phase1 = time.perf_counter() - t0
    for c in counts:
        logger.info("Товарные остатки, фаза 1 (агрегаты в #tmp): %s=%d строк", c.tbl, int(c.cnt))
    # Окно 160: время фазы 1 — одной строкой (симметрия по-групповых логов; до окна не
    # логировалось — §12/В протокола замера).
    logger.info(
        "Товарные остатки, фаза 1: время=%.1f с (агрегаты источников в #tmp, окно 160)",
        t_phase1,
    )

    result: list[GoodsBalanceRow] = []
    by_source: dict[str, int] = {}
    tabser: set[bytes] = set()
    for idx, (gname, arms, label) in enumerate(_GROUPS, start=1):
        if gname == "ПутиКЗХ":  # после веток 1–9: #tabser заполняется фактически вычитанными сериями
            _fill_tabser(conn, tabser)
        t_group = time.perf_counter()
        rows = fetch_all(conn, _group_sql(arms), goods_balances_params())
        result.extend(_to_rows(rows, by_source))
        tabser.update(bytes(r.series_ref) for r in rows if r.series_ref is not None)
        logger.info(
            "Товарные остатки, группа %d/%d %s (%s): строк=%d, время=%.1f с",
            idx, len(_GROUPS), gname, label, len(rows), time.perf_counter() - t_group,
        )
        if gname == "ПутиКЗХ":  # окно 149 (REQ-2): счётчик отсечённых NULL-ks кандидатов
            cut_nullks = int(fetch_all(conn, _KZH_NULLKS_COUNT)[0].cnt)
            logger.info(
                "Товарные остатки, группа %d/%d %s: NULL-ks кандидатов отсечено=%d "
                "(kr.ks IS NOT NULL, окно 149)",
                idx, len(_GROUPS), gname, cut_nullks,
            )

    logger.info(
        "Товарные остатки: строк=%d по блокам (%s); двухфазная вычитка %.1f с",
        len(result),
        ", ".join(f"{k}={v}" for k, v in sorted(by_source.items())) or "пусто",
        time.perf_counter() - t0,
    )
    return result


#: Счётчики AdmDeleted-гигиены (симметрия 133): отфильтрованные строки по каждой таблице-источнику.
_ADM_COUNTS_SQL = f"""
-- Окно 145: гигиена считает ЧИТАЕМЫЕ источники (движения); сентинел-плейсхолдеры ушли
SELECT N'РегистрыНакопления.ТоварыНаСкладах2' AS tbl, COUNT(*) AS cnt FROM {_T2M}
WHERE Активность = 0x01 AND AdmDeleted IS NOT NULL
UNION ALL SELECT N'РегистрыНакопления.ТоварыВПути', COUNT(*) FROM {_TPM}
WHERE Активность = 0x01 AND AdmDeleted IS NOT NULL
UNION ALL SELECT N'РегистрыНакопления.РезервированиеТоваровСоСклада', COUNT(*) FROM {_REZ}
WHERE Активность = 0x01 AND AdmDeleted IS NOT NULL
UNION ALL SELECT N'Документы.УстановкаМестаХраненияСерийНоменклатуры', COUNT(*) FROM {_USTT} t
JOIN {_UST} u ON u.Ссылка = t.Ссылка AND u.Проведен = 0x01
WHERE t.AdmDeleted IS NOT NULL
UNION ALL SELECT N'Документы.РеализацияТоваровУслуг.Товары', COUNT(*) FROM {_REALT} rt
JOIN {_REAL} rl ON rl.Ссылка = rt.Ссылка
WHERE rl.Контрагент = ? AND rt.AdmDeleted IS NOT NULL
"""
