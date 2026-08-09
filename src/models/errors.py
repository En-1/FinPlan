"""Ошибки прогона фичи 003 (as_of) — spec.md, data-model.md «Исключения».

Каждая ошибка означает: результат прогона **не публикуется** (ни Excel, ни отчёт о сверке, ни — в
будущем — запись в mcp-БД). Частичный результат никогда не используется (принцип V конституции,
FR-020). Код возврата CLI фиксирован контрактом quickstart.md.
"""

from __future__ import annotations


class FinplanRunError(RuntimeError):
    """Базовая ошибка прогона с фиксированным кодом возврата CLI.

    Коды начинаются с 10, чтобы не совпадать с кодами click: `UsageError` = 2, `Abort` = 1.
    Иначе «передан не тот аргумент» и «свежесть источника неопределима» были бы неразличимы в CI.
    """

    exit_code: int = 10


class FreshnessError(FinplanRunError):
    """Свежесть источника неопределима или переданный as_of некорректен (FR-005)."""

    exit_code = 11


class StaleDataError(FinplanRunError):
    """as_of старше порога отказа или старше границы запрашиваемого периода (FR-018, FR-019)."""

    exit_code = 12


class InvariantError(FinplanRunError):
    """Нарушено тождество баланса на уровне блока (FR-023)."""

    exit_code = 13


class FreshnessChangedError(FinplanRunError):
    """Свежесть на финише не совпала со свежестью на старте — результат невалиден (FR-020)."""

    exit_code = 14


class CutoffOrderError(FinplanRunError):
    """Вычитаемое отсечено строже уменьшаемого — систематическая ошибка баланса (FR-035).

    Отдельный код возврата, а не `InvariantError`: это дефект **момента данных**, а не арифметики, и
    лечится он выбором `as_of` (правило 12–13 docs/data-freshness.md), а не правкой формулы.
    """

    exit_code = 15


class SourceClassError(FinplanRunError):
    """Класс загрузки источника не определяется или не совпадает с объявленным в реестре (FR-033)."""

    exit_code = 16
