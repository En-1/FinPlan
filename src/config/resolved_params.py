"""Резолвленные GUID-параметры выборки (binary(16), 1С:Рарус BI).

Источник истины — specs/001-vygruzka-i-sverka-dannyh/params.md (резолвинг 2026-07-21 через MCP
`mssql` против bigsoft5_bi_storage, подтверждён владельцем). Любое изменение значения здесь MUST
сопровождаться обновлением params.md — так сохраняется трасса REQ → значение → код (принцип I
конституции).

Значения — bytes(16), готовые к передаче как параметр pyodbc-запроса (сравнение с колонкой
binary(16) без doslovnogo hex-парсинга на стороне SQL).
"""

from __future__ import annotations


def _guid(hex_str: str) -> bytes:
    """0x-hex-строка (как из sys.fn_varbintohexstr) → bytes(16) для параметра pyodbc."""
    cleaned = hex_str.removeprefix("0x")
    value = bytes.fromhex(cleaned)
    if len(value) != 16:
        raise ValueError(f"Ожидались 16 байт GUID, получено {len(value)}: {hex_str}")
    return value


# --- Документы.Заявка.Статус --- (params.md: @Статус)
STATUS_APPROVED = _guid("0x82870443cf8850f94a6b4ee722815ea7")  # «Утвержден»

# --- Справочники.Контрагенты.ОсновнойПоставщик --- (params.md: @ОП / @ОП2)
SUPPLIER_TOPAZ_KOYUZ = _guid("0xbc3c000fea15cd5911dc686d0159c3dc")  # «Топаз ООО КоЮЗ»
SUPPLIER_KOSTROMA_CHAIN_FACTORY = _guid("0x93fa0025904c71d711e3565dd784a2fe")  # «Костромской Цепевязальный Завод»

# --- Справочники.Организации --- (params.md: @орг / @орг2)
ORG_ZOLOTO_I_STIL = _guid("0xb89c3cecef5d465311ed08f4d7719b7c")  # «Золото и Стиль ООО»
ORG_SILVERLIGHT = _guid("0x93f70025904c71d711e34dd09e14a67e")  # «СИЛВЕРЛАЙТ»

# --- Справочники.КлассификаторВидовПланов --- (params.md: @ВидПлана, @ВидПлана14 — уже был по имени)
PLAN_TYPE_EXCLUDED_RECUT = _guid("0x940e0025904c71d711e42374c1bc2a77")  # «Перерезка в размер» (исключаемый)
PLAN_TYPE_WAREHOUSE_14 = _guid("0x94150025904c71d711e42e75214c6b1d")  # «на склад 14»

# --- Справочники.Контрагенты (иерархии каналов сбыта) --- (params.md: @Опт/@ВЭД/@Брусов/@Суриков)
WHOLESALE_ROOT = _guid("0xa652f09ec4ef91ba481bc9dfa6203037")  # «оптовая торговля» (корень, @Опт)
CHANNEL_VED = _guid("0x86e90015176c443711e0e83d9d2d73fe")  # «ВЭД» (@ВЭД)
CHANNEL_SETEVIKI = _guid("0x86e90015176c443711e0e83d9d2d745d")  # «Сетевики» (@Брусов)
CHANNEL_FILIALY_OPT = _guid("0x94440025904c71d711e750db17529542")  # «Филиалы ОПТ» (@Суриков; Родитель = WHOLESALE_ROOT)

# --- Справочники.Подразделения (розница, М1..М4) --- (params.md: @М1..@М4)
# Имена в БД содержат ведущий пробел — сравнение MUST идти по GUID, не по строке.
RETAIL_DEPT_CLOSED = _guid("0x94330025904c71d711e56bffaf966339")  # " ТТ  ЗАКРЫТЫЕ" (@М1)
RETAIL_DEPT_NOT_ORDERING = _guid("0x94360025904c71d711e6224d68887b26")  # " ТТ ВРЕМЕННО НЕ ЗАКАЗЫВАТЬ" (@М2)
RETAIL_DEPT_CLOSING_LEGAL_CHANGE = _guid("0x942f0025904c71d711e53b6780357b30")  # " ТТ ЗАКРЫВАЮЩИЕСЯ, СМЕНА ЮЛ" (@М3)
RETAIL_DEPT_WORKING = _guid("0x94370025904c71d711e6767b800db6eb")  # " ТТ РАБОТАЮЩИЕ" (@М4)

# --- Справочники.Склады --- (params.md: @СкладОтпр, @ШиШ)
# ВНИМАНИЕ: @СкладОтпр резолвлен, но блок #СОстСУ, где он использовался, УБРАН из выгрузки решением
# владельца (см. params.md → «@ВидУстан ... убрать блок #СОстСУ целиком»). Константа оставлена на
# случай возврата блока в будущем этапе — сейчас extract/*.py её не использует.
WAREHOUSE_PACKING = _guid("0x842989973b722a1c4b91780d9802d4d0")  # «Склад упаковки» (@СкладОтпр)
WAREHOUSE_SHOP_IN_SHOP = _guid("0xb8c83cecef5d465311ef9778eae5354e")  # «ШОП ин ШОП» ≈ «ШОП и ШОП» (@ШиШ, подтверждено владельцем)

# --- Справочники.Подразделения (переделка) --- (params.md: @Переделка)
DEPT_RESIZE_WORKSHOP = _guid("0x946a00093d13905b11dd10febbba7c21")  # «Склад переделки размеров»

# --- Перечисления.ВидыДоговоровКонтрагентов --- (params.md: @Д)
CONTRACT_TYPE_WITH_TOLLER = _guid("0xab1555cc409a684c4572f6fa8cc26bd5")  # «СДавальцем»

# --- Уже резолвленные по имени в Выборка.sql, сверка подтвердила совпадение ---
NOMENCLATURE_TYPE_ITEM = _guid("0xbea96637bf94d9a04c4f7f2742a27721")  # «Изделие» (@ТипНом)
ANALYTIC_GROUP_SILVER_CHAINS = _guid("0x94340025904c71d711e5f66261d2a58d")  # «Серебро цепи» (@ЦепиС)
ANALYTIC_GROUP_CHAINS = _guid("0x94340025904c71d711e5c00a92d50198")  # «Цепи» (@АналГр)

# --- Справочники.КлассификаторМеталлов --- (params.md: ОсновнойМеталл, из /speckit-clarify, T040)
METAL_GOLD = _guid("0xbe7bdafd0ff8d3ed4977d5be313683be")  # «Золото»

# --- Документы.План.СостояниеПлана --- (params.md: СостояниеПлана, из /speckit-clarify, T040)
# Перечисление без таблицы имён в BI — резолвлено по номеру плана 4286019 (владелец подтвердил,
# что этот план в статусе «Закрыт», 2026-07-23).
PLAN_STATE_CLOSED = _guid("0xb3fa892f3b1961654901b5e3e2a539ec")  # «Закрыт»
