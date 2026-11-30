"""Ретенция версий захвата: раздельные лимиты и пиннинг (FR-029, FR-030).

## Почему счёт раздельный

Правило «храним 60 последних захватов» **без разделения по гранулярности** незаметно съело бы недельную
историю: суточных версий приходит по одной в день, и через два месяца они вытеснили бы все `detail`
(контракт §9). Поэтому лимиты независимы: 60 сводных и 5–6 детальных.

## Почему пиннинг обязателен

Записанный оперативный план ссылается на `capture_id`, из которого посчитан (контракт §10). Удалить
такую версию значит лишить план доказательства «на каких входах» — прямое нарушение принципа III.
Ретенция поэтому не может быть чисто временнóй.

## Что остаётся после удаления

Строки версии, а не сама версия: метаданные и контрольные суммы занимают килобайты и нужны для аудита
и трендов (контракт §9). Функция ниже возвращает именно **версии, у которых пора удалить строки**.

Физическое удаление выполняет сторона, у которой есть право записи (сервис). Здесь — правило: чистая
функция, которую можно проверить тестом, а не наблюдением за БД.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from src.capture.model import CaptureMeta, Grain

logger = logging.getLogger("finplan")

#: Лимиты по гранулярностям (контракт §9). `detail` — «5–6»; берём верхнюю границу: терять недельную
#: историю дороже, чем хранить лишние 0,04 ГБ.
DEFAULT_LIMITS: dict[Grain, int] = {"summary": 60, "detail": 6, "balances": 6, "sales": 6}
#: `balances` (фича 007, §4.2/§9 контракта): до замера фактического тела первого прогона —
#: консервативный предел, равный `detail`; пересчитывается от замера (прецедент «сначала мерить,
#: потом решать»). Пиннинг на него действует так же, как на остальные.


@dataclass(frozen=True)
class RetentionPlan:
    """Что подлежит удалению и что сохранено — с указанием причины сохранения."""

    expired: tuple[CaptureMeta, ...]
    kept_pinned: tuple[CaptureMeta, ...]

    @property
    def is_empty(self) -> bool:
        return not self.expired


def is_pinned(version: CaptureMeta, pinned: set[str]) -> bool:
    """Закреплена ли версия. Ключ — `capture_id` **или** отпечаток (в т.ч. по префиксу).

    Двойная адресация не удобство, а необходимость: `capture_id` присваивает сервис при публикации, и у
    локальной версии его **нет** (`None`). Пиннинг только по `capture_id` был бы инертен на локальном
    хранилище — то есть закреплённая версия удалялась бы, а тест этого не заметил бы, потому что
    фикстура подставляет синтетический идентификатор. Найдено гейтом `verifier` 2026-08-14.
    """
    if version.capture_id is not None and str(version.capture_id) in pinned:
        return True
    return any(
        len(key) >= 8 and version.fingerprint.startswith(key)
        for key in pinned
    )


def plan_retention(
    versions: list[CaptureMeta],
    pinned: set[str] | None = None,
    limits: dict[Grain, int] | None = None,
) -> RetentionPlan:
    """Определить версии, чьи строки пора удалить.

    `pinned` — ключи версий, на которые ссылается записанный оперативный план (`capture_id` или
    отпечаток, допускается префикс от 8 символов). Они **не удаляются** и не занимают место в лимите:
    иначе закреплённая версия вытесняла бы свежие, и ретенция начала бы работать против той же цели —
    сохранности аудита.
    """
    effective_limits = limits or DEFAULT_LIMITS
    pinned_keys = pinned or set()
    expired: list[CaptureMeta] = []
    kept_pinned: list[CaptureMeta] = []

    # Гранулярности берутся ИЗ ДАННЫХ, а не только из словаря лимитов: при частичном `limits`
    # (например, `{"summary": 1}`) версии `detail` иначе не рассматривались бы вовсе и не истекали
    # никогда — тихое накопление вместо ретенции.
    grains = {v.grain for v in versions} | set(effective_limits)
    for grain in sorted(grains):
        limit = effective_limits.get(grain, DEFAULT_LIMITS.get(grain, 0))
        same_grain = sorted(
            (v for v in versions if v.grain == grain),
            key=lambda v: (v.as_of, v.created_at),
            reverse=True,
        )
        kept = 0
        for version in same_grain:
            if is_pinned(version, pinned_keys):
                kept_pinned.append(version)
                continue
            kept += 1
            if kept > limit:
                expired.append(version)

    logger.info(
        "Ретенция: к удалению строк — %d версий (закреплено и сохранено: %d); лимиты %s",
        len(expired), len(kept_pinned), effective_limits,
    )
    return RetentionPlan(expired=tuple(expired), kept_pinned=tuple(kept_pinned))
