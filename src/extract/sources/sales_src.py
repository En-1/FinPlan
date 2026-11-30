"""Факт продаж — T-SQL перевод запроса 1С владельца (фича 008, этап 4 домен 2).

Источник — `out/Запрос1с_Продажи.txt` (версия с реквизитом Период, решение владельца 26.11):
4 ветки UNION ALL по `РегистрыНакопления.Продажи`, перевод **дословный** — фильтры, ВЫБОР-ы,
группировки и свёртки как в подтверждённом запросе (research `specs/008-sales-capture/research.md`
§1). Зерно и семантика полей — `specs/008-sales-capture/data-model.md` §1–2.

* **Период** — полуоткрытый интервал `[1-е прошлого месяца, 1-е следующего)` от дня прогона
  (FR-002, динамика — аналог правила №13; Период2 запроса 1С «МЕЖДУ … до конца текущего»
  translates в `< 1-е следующего`). Бакет месяца = `началопериода(Период, месяц)` в зерне всех
  веток. Границы вычисляет `sales_window()` и передаёт ПАРАМЕТРАМИ (datetime2) — одно правило,
  один источник формулы, не SQL-литерал.
* **Полиморфные регистраторы ветки 1** — параллельные LEFT JOIN шапок по Регистратору
  (Реализация/Возврат/КорректировкаРеализации) с COALESCE-семантикой 1С (приём `#kzh_real`,
  `goods_balances_src.py:251-268`): Курс/Кратность/Подразделение есть у всех трёх видов
  (замер 26.11), Грузополучатель — только у Реализации и Корректировки (у Возврата атрибута
  нет — `ВЫБОР` запроса уходит в Контрагент). Нераспознанные виды (~2 строки из 200 314,
  замер 26.11) дают NULL-маску: СтоимостьРуб = NULL, счётчик `Нераспознаны`.
* **Ветка 3** «Регистратор ССЫЛКА Документ.ОтчетОРозничныхПродажах» — INNER JOIN шапки ОРП:
  binary(16) Регистратора тип документа НЕ кодирует (замер 26.11: GUID-ссылки регистра
  случайны), вид определяется только джойном таблицы.
* **Ветка 4**: контрагент-литерал запроса «Интернет покупатели» — имя группы; строка несёт ref
  этой группы (параметр `&Интернет_покупатели`), не выдуманный ключ (принцип I).
* **Валюты**: ветка 1 мультивалютная (замер 26.11: рубль/KZT/EUR/USD) — конвертация
  `CAST(Стоимость × Курс ÷ Кратность AS numeric(10,2))` ПОСТРОЧНО до СУММА, как в запросе;
  ветки 2–4 суммируют `Стоимость` как есть (только рубли — замер). Кратность NULL/0: NULL
  распространяется как в 1С (СУММА пропускает), 0 — ошибка деления → отказ захвата с причиной
  (0 случаев в замере; тихое NaN запрещено).
* **Гигиена**: `AdmDeleted` есть у `РегистрыНакопления.Продажи` и ДР (замер 27.11
  INFORMATION_SCHEMA), у шапок документов НЕТ (замер 09.11, реестр) — фильтры в WHERE/ON +
  счётчики `sales_adm_counts` (симметрия 133). Строки с будущим Периодом (замер: 2026-12-05,
  2027-07-07) отсекаются интервалом; их число — `sales_future_cut_rows` (наблюдаемость).
* **Меры**: `КоличествоШт` (шт); `Количество` — ВЕС В ГРАММАХ (замер 26.11: `шт × Серия.Вес`
  в 491 356 из 491 357 строк; при незаполненном Весе серии значение берётся из регистра,
  справочник не запрашивается и мера не подменяется); `СтоимостьРуб` — руб.
* **Sample-профиль** (первое применение, мандат окна реализации): `sample_org` — срез литералом
  одной организации ветки 2 (валидация по белому списку трёх имён) для быстрых прогонов;
  полный прогон на verify обязателен.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta
from decimal import Decimal

import pyodbc

from src.config.resolved_params import (
    CONTRACT_TYPE_WITH_BUYER,
    CONTRACT_TYPE_WITH_TOLLER,
    INTERNET_BUYERS_GROUP,
    SALES_DEPT_PROP,
    WHOLESALE_ROOT,
)
from src.config.onec_conventions import min_real_date_sql
from src.db.connection import fetch_all

logger = logging.getLogger("finplan")

# --- Таблицы BI-реплики (bigsoft5_bi_storage) ---------------------------------------------------
_PRODAZH = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.Продажи]"
_REAL = "bigsoft5_bi_storage.dbo.[Документы.РеализацияТоваровУслуг]"
_DR = "bigsoft5_bi_storage.dbo.[Документы.РеализацияТоваровУслуг.ДополнительныеРеквизиты]"
_VOZV = "bigsoft5_bi_storage.dbo.[Документы.ВозвратТоваровОтПокупателя]"
_KORR = "bigsoft5_bi_storage.dbo.[Документы.КорректировкаРеализации]"
_ORP = "bigsoft5_bi_storage.dbo.[Документы.ОтчетОРозничныхПродажах]"
_KONTR = "bigsoft5_bi_storage.dbo.[Справочники.Контрагенты]"
_DOG = "bigsoft5_bi_storage.dbo.[Справочники.ДоговорыКонтрагентов]"
_NOM = "bigsoft5_bi_storage.dbo.[Справочники.Номенклатура]"
_NOMGRP = "bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы]"
_AGRP = "bigsoft5_bi_storage.dbo.[Справочники.АналитическиеГруппы]"
_POD = "bigsoft5_bi_storage.dbo.[Справочники.Подразделения]"
_ORG = "bigsoft5_bi_storage.dbo.[Справочники.Организации]"

#: Организации ветки 2 (Е-ком) — дословные наименования запроса (ПОДОБНО без % = точное
#: равенство). Они же — белый список sample-среза (sample_org валидируется по этому кортежу).
ECOM_ORGS: tuple[str, ...] = (
    "Вайлдберриз, ООО, Московская область г.",
    "Интернет Решения ООО",
    "Яндекс Маркет, ООО, Москва г.",
)

#: Нулевая ссылка 1С — конвенция регистра (контракт §4.2.2).
_EMPTY_REF = b"\x00" * 16


@dataclass(frozen=True)
class SalesRow:
    """Строка домена продаж по зерну запроса 1С (data-model.md §1–2)."""

    contractor_ref: bytes            # КонтрагентНов (в.4 — ref группы «Интернет покупатели»)
    contract_type_d: bool            # ВидДоговора = СДавальцем (в.2–4 False по построению)
    channel: str | None              # ТипПодр: ВЭД/КЗХ/Сети/ОСП (в.1); None для веток 2–4
    dept_group: str | None           # ПодразделениГруппа: Остатки ОСП/Остатки Выст/СУ (в.1); None для 2–4
    nomenclature_ref: bytes          # Номенклатура
    series_ref: bytes                # СерияНоменклатуры
    analytic_group_code: str | None  # Код АналитическойГруппы; None/пусто → сентинел '00000' в capture-слое
    analytic_group_name: str | None  # Наименование группы; None/пусто → '00000'
    qty_pcs: Decimal                 # СУММА(КоличествоШт) — штуки
    mass_g: Decimal                  # СУММА(Количество) — граммы (мера регистра)
    cost_rub: Decimal | None         # СтоимостьРуб; None — мера не объявлена для строки (NULL-маска)
    period: date                     # началопериода(Период, месяц) — бакет месяца факта
    #: Служебный признак домена, НЕ измерение захвата: сколько исходных строк ветки 1 дали
    #: нераспознанный вид регистратора (NULL-маску) — наблюдаемость (FR-004).
    unrecognized: int = 0


def sales_window(today: date | None = None) -> tuple[date, date]:
    """Окно периода выгрузки (FR-002): `[1-е прошлого месяца, 1-е следующего)` от дня прогона.

    Аналог правила №13: динамика от дня запуска, не свойство версии — каждый слепок перечитывает
    закрытый прошлый месяц и растущий текущий.
    """
    t = today or date.today()
    first_of_month = t.replace(day=1)
    prev_month = (first_of_month - timedelta(days=1)).replace(day=1)
    next_month = (first_of_month + timedelta(days=32)).replace(day=1)
    return prev_month, next_month


def _sample_org_filter(sample_org: str | None) -> str:
    """SQL-условие sample-среза ветки 2 по БЕЛОМУ списку организаций (литерал безопасен)."""
    if sample_org is None:
        return ""
    if sample_org not in ECOM_ORGS:
        raise ValueError(
            f"sample_org={sample_org!r} не входит в белый список организаций Е-ком "
            f"({', '.join(ECOM_ORGS)}) — срез допустим только литералом из запроса"
        )
    return f"  AND o.Наименование = N'{sample_org}'"


_SALES_SQL = f"""
WITH opt AS (
  SELECT Ссылка FROM {_KONTR} WHERE Ссылка = ?
  UNION ALL
  SELECT k.Ссылка FROM {_KONTR} k JOIN opt ON k.Родитель = opt.Ссылка
), inet AS (
  SELECT Ссылка FROM {_KONTR} WHERE Ссылка = ?
  UNION ALL
  SELECT k.Ссылка FROM {_KONTR} k JOIN inet ON k.Родитель = inet.Ссылка
),
-- Подзапрос ветки 1 (дословно из запроса 1С): полиморфные атрибуты регистратора.
podz AS (
  SELECT
    p.Период AS Период,
    CASE WHEN COALESCE(rl.Грузополучатель, kr.Грузополучатель) IN (SELECT Ссылка FROM opt)
         THEN COALESCE(rl.Грузополучатель, kr.Грузополучатель)
         ELSE p.Контрагент END AS КонтрагентНов,
    p.Номенклатура AS Номенклатура,
    p.СерияНоменклатуры AS СерияНоменклатуры,
    p.КоличествоШт AS КоличествоШт,
    p.Количество AS Количество,
    p.Стоимость AS Стоимость,
    COALESCE(rl.КурсВзаиморасчетов, vz.КурсВзаиморасчетов, kr.КурсВзаиморасчетов) AS Курс,
    COALESCE(rl.КратностьВзаиморасчетов, vz.КратностьВзаиморасчетов,
             kr.КратностьВзаиморасчетов) AS Кратность,
    p.ДоговорКонтрагента AS ДоговорКонтрагента,
    COALESCE(dr.Значение, rl.Подразделение, vz.Подразделение, kr.Подразделение) AS Значение,
    CASE WHEN COALESCE(rl.Ссылка, vz.Ссылка, kr.Ссылка) IS NULL THEN 0 ELSE 1 END AS Распознан
  FROM {_PRODAZH} p
  LEFT JOIN {_REAL} rl ON rl.Ссылка = p.Регистратор
  LEFT JOIN {_VOZV} vz ON vz.Ссылка = p.Регистратор
  LEFT JOIN {_KORR} kr ON kr.Ссылка = p.Регистратор
  LEFT JOIN {_DR} dr ON dr.Ссылка = p.Регистратор AND dr.Свойство = ? AND dr.AdmDeleted IS NULL
  WHERE p.Период >= ? AND p.Период < ?
    AND p.AdmDeleted IS NULL
    AND p.Контрагент IN (SELECT Ссылка FROM opt)
),
b1 AS (
  SELECT
    pz.КонтрагентНов AS КонтрагентНов,
    dg.ВидДоговора AS vid,
    CASE WHEN kppp.Наименование = N'ВЭД' THEN N'ВЭД'
         WHEN kppp.Наименование LIKE N'Казах%' THEN N'КЗХ'
         WHEN kppp.Наименование = N'Сетевики' THEN N'Сети'
         ELSE N'ОСП' END AS ТипПодр,
    ng.АналитическаяГруппа AS АналитГруппа,
    ag.Код AS АналитГрКод,
    ag.Наименование AS АналитГрИмя,
    CASE WHEN pd.Наименование LIKE N'%ОСП%' AND pd.Наименование NOT LIKE N'%транз%'
              THEN N'Остатки ОСП'
         WHEN pd.Наименование LIKE N'%Выст%' AND pd.Наименование NOT LIKE N'%Казах%'
              THEN N'Остатки Выст'
         ELSE N'СУ' END AS ПодразделениГруппа,
    pz.Номенклатура AS Номенклатура,
    pz.СерияНоменклатуры AS СерияНоменклатуры,
    CASE WHEN pz.Период >= {{boundary}} THEN CAST(DATEADD(month, DATEDIFF(month, 0, pz.Период), 0) AS date) END AS ПериодМесяц,
    SUM(pz.КоличествоШт) AS КоличествоШт,
    SUM(pz.Количество) AS Количество,
    SUM(CAST(pz.Стоимость * pz.Курс / pz.Кратность AS numeric(10, 2))) AS СтоимостьРуб,
    SUM(CASE WHEN pz.Распознан = 0 THEN 1 ELSE 0 END) AS Нераспознаны
  FROM podz pz
  LEFT JOIN {_DOG} dg ON dg.Ссылка = pz.ДоговорКонтрагента
  LEFT JOIN {_KONTR} kp ON kp.Ссылка = pz.КонтрагентНов
  LEFT JOIN {_KONTR} kpp ON kpp.Ссылка = kp.Родитель
  LEFT JOIN {_KONTR} kppp ON kppp.Ссылка = kpp.Родитель
  LEFT JOIN {_NOM} n ON n.Ссылка = pz.Номенклатура
  LEFT JOIN {_NOMGRP} ng ON ng.Ссылка = n.НоменклатурнаяГруппа
  LEFT JOIN {_AGRP} ag ON ag.Ссылка = ng.АналитическаяГруппа
  LEFT JOIN {_POD} pd ON pd.Ссылка = pz.Значение
  WHERE dg.ВидДоговора IN (?, ?)
  GROUP BY pz.КонтрагентНов, dg.ВидДоговора, kppp.Наименование, ng.АналитическаяГруппа,
           ag.Код, ag.Наименование, pd.Наименование, pz.Номенклатура,
           pz.СерияНоменклатуры, pz.Период
),
b2 AS (
  SELECT
    p.Контрагент AS КонтрагентНов,
    CAST(NULL AS binary(16)) AS vid,
    CAST(NULL AS nvarchar(30)) AS ТипПодр,
    ng.АналитическаяГруппа AS АналитГруппа,
    ag.Код AS АналитГрКод,
    ag.Наименование AS АналитГрИмя,
    CAST(NULL AS nvarchar(30)) AS ПодразделениГруппа,
    p.Номенклатура AS Номенклатура,
    p.СерияНоменклатуры AS СерияНоменклатуры,
    CASE WHEN p.Период >= {{boundary}} THEN CAST(DATEADD(month, DATEDIFF(month, 0, p.Период), 0) AS date) END AS ПериодМесяц,
    SUM(p.КоличествоШт) AS КоличествоШт,
    SUM(p.Количество) AS Количество,
    SUM(CAST(p.Стоимость AS numeric(10, 2))) AS СтоимостьРуб,
    0 AS Нераспознаны
  FROM {_PRODAZH} p
  LEFT JOIN {_ORG} o ON o.Ссылка = p.Организация
  LEFT JOIN {_KONTR} kk ON kk.Ссылка = p.Контрагент
  LEFT JOIN {_KONTR} kpp2 ON kpp2.Ссылка = kk.Родитель
  LEFT JOIN {_NOM} n ON n.Ссылка = p.Номенклатура
  LEFT JOIN {_NOMGRP} ng ON ng.Ссылка = n.НоменклатурнаяГруппа
  LEFT JOIN {_AGRP} ag ON ag.Ссылка = ng.АналитическаяГруппа
  WHERE p.Период >= ? AND p.Период < ?
    AND p.AdmDeleted IS NULL
    AND (o.Наименование = N'Вайлдберриз, ООО, Московская область г.'
         OR o.Наименование = N'Интернет Решения ООО'
         OR o.Наименование = N'Яндекс Маркет, ООО, Москва г.')
    AND kpp2.Наименование = N'Интернет-площадки'
{{sample_filter}}
  GROUP BY p.Контрагент, ng.АналитическаяГруппа, ag.Код, ag.Наименование,
           p.Номенклатура, p.СерияНоменклатуры,
           p.Период
),
b3 AS (
  SELECT
    p.Контрагент AS КонтрагентНов,
    CAST(NULL AS binary(16)) AS vid,
    CAST(NULL AS nvarchar(30)) AS ТипПодр,
    ng.АналитическаяГруппа AS АналитГруппа,
    ag.Код AS АналитГрКод,
    ag.Наименование AS АналитГрИмя,
    CAST(NULL AS nvarchar(30)) AS ПодразделениГруппа,
    p.Номенклатура AS Номенклатура,
    p.СерияНоменклатуры AS СерияНоменклатуры,
    CASE WHEN p.Период >= {{boundary}} THEN CAST(DATEADD(month, DATEDIFF(month, 0, p.Период), 0) AS date) END AS ПериодМесяц,
    SUM(p.КоличествоШт) AS КоличествоШт,
    SUM(p.Количество) AS Количество,
    SUM(CAST(p.Стоимость AS numeric(10, 2))) AS СтоимостьРуб,
    0 AS Нераспознаны
  FROM {_PRODAZH} p
  JOIN {_ORP} orp ON orp.Ссылка = p.Регистратор
  LEFT JOIN {_NOM} n ON n.Ссылка = p.Номенклатура
  LEFT JOIN {_NOMGRP} ng ON ng.Ссылка = n.НоменклатурнаяГруппа
  LEFT JOIN {_AGRP} ag ON ag.Ссылка = ng.АналитическаяГруппа
  WHERE p.Период >= ? AND p.Период < ?
    AND p.AdmDeleted IS NULL
  GROUP BY p.Контрагент, ng.АналитическаяГруппа, ag.Код, ag.Наименование,
           p.Номенклатура, p.СерияНоменклатуры,
           p.Период
),
b4 AS (
  SELECT
    ? AS КонтрагентНов,
    CAST(NULL AS binary(16)) AS vid,
    CAST(NULL AS nvarchar(30)) AS ТипПодр,
    ng.АналитическаяГруппа AS АналитГруппа,
    ag.Код AS АналитГрКод,
    ag.Наименование AS АналитГрИмя,
    CAST(NULL AS nvarchar(30)) AS ПодразделениГруппа,
    p.Номенклатура AS Номенклатура,
    p.СерияНоменклатуры AS СерияНоменклатуры,
    CASE WHEN p.Период >= {{boundary}} THEN CAST(DATEADD(month, DATEDIFF(month, 0, p.Период), 0) AS date) END AS ПериодМесяц,
    SUM(p.КоличествоШт) AS КоличествоШт,
    SUM(p.Количество) AS Количество,
    SUM(CAST(p.Стоимость AS numeric(10, 2))) AS СтоимостьРуб,
    0 AS Нераспознаны
  FROM {_PRODAZH} p
  LEFT JOIN {_NOM} n ON n.Ссылка = p.Номенклатура
  LEFT JOIN {_NOMGRP} ng ON ng.Ссылка = n.НоменклатурнаяГруппа
  LEFT JOIN {_AGRP} ag ON ag.Ссылка = ng.АналитическаяГруппа
  WHERE p.Период >= ? AND p.Период < ?
    AND p.AdmDeleted IS NULL
    AND p.Контрагент IN (SELECT Ссылка FROM inet)
  GROUP BY ng.АналитическаяГруппа, ag.Код, ag.Наименование,
           p.Номенклатура, p.СерияНоменклатуры,
           p.Период
)
SELECT КонтрагентНов, vid, ТипПодр, АналитГрКод, АналитГрИмя, ПодразделениГруппа,
       Номенклатура, СерияНоменклатуры, ПериодМесяц, КоличествоШт, Количество,
       СтоимостьРуб, Нераспознаны
FROM b1
UNION ALL
SELECT КонтрагентНов, vid, ТипПодр, АналитГрКод, АналитГрИмя, ПодразделениГруппа,
       Номенклатура, СерияНоменклатуры, ПериодМесяц, КоличествоШт, Количество,
       СтоимостьРуб, Нераспознаны
FROM b2
UNION ALL
SELECT КонтрагентНов, vid, ТипПодр, АналитГрКод, АналитГрИмя, ПодразделениГруппа,
       Номенклатура, СерияНоменклатуры, ПериодМесяц, КоличествоШт, Количество,
       СтоимостьРуб, Нераспознаны
FROM b3
UNION ALL
SELECT КонтрагентНов, vid, ТипПодр, АналитГрКод, АналитГрИмя, ПодразделениГруппа,
       Номенклатура, СерияНоменклатуры, ПериодМесяц, КоличествоШт, Количество,
       СтоимостьРуб, Нераспознаны
FROM b4
"""


def sales_params(per_from: date, per_to: date) -> tuple[object, ...]:
    """Параметры батча, строго в порядке `?` (14 позиций — см. `_SALES_SQL`)."""
    f = datetime.combine(per_from, dt_time.min)
    t = datetime.combine(per_to, dt_time.min)
    return (
        WHOLESALE_ROOT,      # opt (подзапрос ветки 1)
        INTERNET_BUYERS_GROUP,  # inet (иерархия ветки 4)
        SALES_DEPT_PROP,     # dr.Свойство
        f,                   # ветка 1: Период >=
        t,                   # ветка 1: Период <
        CONTRACT_TYPE_WITH_BUYER,   # b1: ВидДоговора IN (СПокупателем)
        CONTRACT_TYPE_WITH_TOLLER,  # b1: ВидДоговора IN (СДавельцем)
        f,                   # ветка 2: Период >=
        t,                   # ветка 2: Период <
        f,                   # ветка 3: Период >=
        t,                   # ветка 3: Период <
        INTERNET_BUYERS_GROUP,  # ветка 4: КонтрагентНов = ref группы
        f,                   # ветка 4: Период >=
        t,                   # ветка 4: Период <
    )


def _to_rows(rows: Iterable[pyodbc.Row]) -> list[SalesRow]:
    """Сырые строки батча → `SalesRow`; сентинел-нормализация ссылок (0x00…00, §4.2.2)."""
    result: list[SalesRow] = []
    for r in rows:
        vid = bytes(r.vid) if r.vid else None
        result.append(
            SalesRow(
                contractor_ref=bytes(r.КонтрагентНов) if r.КонтрагентНов else _EMPTY_REF,
                contract_type_d=(vid == CONTRACT_TYPE_WITH_TOLLER) if vid is not None else False,
                channel=str(r.ТипПодр) if r.ТипПодр is not None else None,
                dept_group=str(r.ПодразделениГруппа) if r.ПодразделениГруппа is not None else None,
                nomenclature_ref=bytes(r.Номенклатура) if r.Номенклатура else _EMPTY_REF,
                series_ref=bytes(r.СерияНоменклатуры) if r.СерияНоменклатуры else _EMPTY_REF,
                analytic_group_code=str(r.АналитГрКод).strip() if r.АналитГрКод else None,
                analytic_group_name=str(r.АналитГрИмя).strip() if r.АналитГрИмя else None,
                qty_pcs=Decimal(r.КоличествоШт) if r.КоличествоШт is not None else Decimal(0),
                mass_g=Decimal(r.Количество) if r.Количество is not None else Decimal(0),
                cost_rub=Decimal(r.СтоимостьРуб) if r.СтоимостьРуб is not None else None,
                period=r.ПериодМесяц.date() if hasattr(r.ПериодМесяц, "date") else r.ПериодМесяц,
                unrecognized=int(r.Нераспознаны or 0),
            )
        )
    return result


def build_sales_sql(sample_org: str | None = None) -> str:
    """Собрать текст батча продаж.

    Граница «нулевой даты» подставляется ПРИ СБОРКЕ из `min_real_date_sql()` (одна копия на два
    языка, задача П1/симметрия: посчитанный при импорте литерал стал бы второй копией);
    sample-срез — по белому списку. Плейсхолдеры `{boundary}`/`{sample_filter}` в `_SALES_SQL`
    экранированы двойными скобками (f-строка таблиц) и живут до сборки.
    """
    return (
        _SALES_SQL
        .replace("{boundary}", min_real_date_sql())
        .replace("{sample_filter}", _sample_org_filter(sample_org))
    )


def fetch_sales_rows(
    conn: pyodbc.Connection,
    per_from: date,
    per_to: date,
    sample_org: str | None = None,
) -> list[SalesRow]:
    """Прочитать факт продаж: 4 ветки запроса 1С одним параметризованным батчем.

    `sample_org` — sample-срез литералом организации ветки 2 (белый список `ECOM_ORGS`);
    полный прогон на verify обязателен (мандат окна реализации).
    """
    t0 = time.perf_counter()
    sql = build_sales_sql(sample_org)
    rows = fetch_all(conn, sql, sales_params(per_from, per_to))
    result = _to_rows(rows)
    unrecognized = sum(r.unrecognized for r in result)
    null_rub = sum(1 for r in result if r.cost_rub is None)
    logger.info(
        "Факт продаж: строк=%d за окно [%s; %s) (sample=%s); нераспознанных видов регистратора "
        "в.1 = %d строк; NULL-СтоимостьРуб (до свёртки) = %d строк; вычитка %.1f с",
        len(result), per_from, per_to, sample_org or "нет", unrecognized, null_rub,
        time.perf_counter() - t0,
    )
    return result


#: Счётчики AdmDeleted-гигиены домена (симметрия 133): Продажи — в окне, ДР — по свойству
#: (колонки периода у ДР нет; замер 27.11: AdmDeleted есть у обеих таблиц).
_ADM_COUNTS_SQL = f"""
SELECT N'РегистрыНакопления.Продажи' AS tbl, COUNT(*) AS cnt FROM {_PRODAZH}
WHERE Период >= ? AND Период < ? AND AdmDeleted IS NOT NULL
UNION ALL
SELECT N'Документы.РеализацияТоваровУслуг.ДополнительныеРеквизиты' AS tbl, COUNT(*) AS cnt
FROM {_DR}
WHERE Свойство = ? AND AdmDeleted IS NOT NULL
"""


def sales_adm_counts(conn: pyodbc.Connection, per_from: date, per_to: date) -> dict[str, int]:
    """Счётчики AdmDeleted-гигиены источников домена продаж (наблюдаемость, симметрия 133)."""
    f = datetime.combine(per_from, dt_time.min)
    t = datetime.combine(per_to, dt_time.min)
    rows = fetch_all(conn, _ADM_COUNTS_SQL, (f, t, SALES_DEPT_PROP))
    return {str(r.tbl): int(r.cnt) for r in rows}


def sales_future_cut_rows(conn: pyodbc.Connection, per_to: date) -> int:
    """Строки регистра с Периодом за верхней границей окна (будущие даты документов).

    Замер 26.11: в регистре есть строки 2026-12-05 и 2027-07-07 — полуоткрытый интервал их
    отсекает; число обязано быть видимо в метаданных, а не раствориться в «пропусков нет».
    """
    t = datetime.combine(per_to, dt_time.min)
    return int(fetch_all(conn, f"SELECT COUNT(*) AS cnt FROM {_PRODAZH} WHERE Период >= ?", (t,))[0].cnt)
