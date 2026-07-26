"""Блок #ФаактДатаПлан — стаб этапа 1 (не используется этапом 2).

ЭТАП 2 (research §8/§9): `#ФаактДатаПлан` РЕАЛЬНО заполняется — данные доп.реквизита `@СвойствоДМ` есть
в BI (вывод этапа 1 «не выгружено» оказался неверен). Заполнение реализовано INLINE как CTE `fdp` в
source-блоках B1/B2/B9a (`src/extract/sources/fact_plan.py`, `plan_balances_src.py`) — отдельный модуль-
lookup не нужен. Эта функция оставлена как стаб этапа 1 (никем не вызывается).
"""

from __future__ import annotations

import logging

import pyodbc

from src.models.request import RequestLine

logger = logging.getLogger("finplan")


def extract_fact_plan_date(conn: pyodbc.Connection) -> list[RequestLine]:
    """Стаб этапа 1 (не вызывается). Этап 2 заполняет #ФаактДатаПлан inline-CTE `fdp`."""
    logger.warning("extract_fact_plan_date (стаб этапа 1) вызван — этап 2 использует inline-CTE fdp")
    return []
