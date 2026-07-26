"""Унифицированная строка `#таб` — data-model.md §2 (раздел 3 Выборка.sql).

Единый набор из 9 источников потребности/остатков. Пер-источниковые формулы количества/массы
вычисляются при сборке (`src/transform/sources.py`); здесь — контейнер результата.

Замечание о точности (принцип I): числовые ресурсы храним как Decimal, чтобы не терять разряды при
суммировании (масса — numeric(15,3) в источнике). Булевы 1С — bytes(1): 0x01=Истина, 0x00=Ложь.

Колонки `#таб` `КС_Подр`/`КС_ГК`/`КС_ГК_Р1..Р3` из Выборка.sql намеренно НЕ переносятся: они
carried-through в `#таб2` через `t.*`, но ни `#таб3` (GROUP BY), ни итоговый SELECT (раздел 6) их не
используют — классификация канала берёт атрибуты заново по `КСКанал` (`ksk` в разделе 4). Опущены как
мёртвые (на итог не влияют).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

# Тип строки-источника (`Поле1` в Выборка.sql, раздел 3). `СОстСУ` (B8) исключён (дельта этапа 1).
SourceKind = Literal[
    "ФактПлан",       # B1
    "ФактБрак",       # B2
    "ЗаяУтв",         # B3
    "ЗаяФакт",        # B4
    "ЗаяНеСогл",      # B5 (не покрыт — GUID статуса не резолвлен)
    "Остатки",        # B6
    "ОстаткиНепр",    # B6 (не производится/не освоено/в доработке)
    "Коррект",        # B7
    "ОстатокПланов",  # B9a/B9b
]


@dataclass(frozen=True)
class TabRow:
    """Одна строка `#таб` (раздел 3 Выборка.sql)."""

    source: SourceKind                    # Поле1 — тип строки/источник
    qty_pcs: Decimal                      # КоличествоШт
    qty: Decimal                          # Количество (масса)
    reserve: Decimal | None               # Количество1 — резерв (только B3)
    contract_type_ref: bytes | None       # ВидДоговора (из шапки заявки)
    analytic_group_ref: bytes | None      # АналГр (Номенклатура→НоменклатурнаяГруппа→АналитическаяГруппа)
    nomenclature_ref: bytes | None        # Номенклатура
    period: date | None                   # Период (по источнику, research §7; NULL для B5/B7)
    request_ref: bytes | None             # Ссылка — документ-источник (в основном Заявка); в отчёте «Заявка»
    plan_ref: bytes | None                # План (B1/B9)
    warehouse_sender_ref: bytes | None    # СкладОтправитель (из шапки заявки)
    auto_placement: bytes | None          # Авторазмещение (0x01/0x00)
    auto_reservation: bytes | None        # Авторезервирование (0x01/0x00)
    cw_channel_ref: bytes | None          # КСКанал — КонтрагентСклад для классификации канала
    cw_field3_ref: bytes | None           # КонтрагентСклад1 — для Поле3 и колонки отчёта
    actuality_date: datetime | None       # ДатаАктуальности
