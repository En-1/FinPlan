"""Коды возврата ошибок прогона уникальны (найдено на повторном `/speckit-review`).

Коды раскиданы по четырём модулям (`src/models/errors.py`, `src/capture/publisher.py`,
`src/config/settings.py`, `src/reconcile/granularity_gate.py`), поэтому коллизия была лишь вопросом
времени — и случилась: `GranularityViolation` получил 19, уже занятый `PublishError`. Планировщик
различает исходы прогона по коду возврата, так что «структурное нарушение гранулярности» и
«публикация в регистр не состоялась» стали бы неотличимы.

Тест держит инвариант со стороны кода: любой новый подкласс `FinplanRunError` обязан взять
свободный код, а не тот, который «кажется свободным».
"""

from __future__ import annotations

import importlib
import pkgutil

import src
from src.models.errors import FinplanRunError


def _all_error_classes() -> dict[int, list[str]]:
    """Все подклассы `FinplanRunError` во всём пакете `src`, сгруппированные по коду возврата."""
    failed: list[str] = []
    for module in pkgutil.walk_packages(src.__path__, prefix="src."):
        try:
            importlib.import_module(module.name)
        except Exception as exc:  # noqa: BLE001 — собираем, а не глотаем
            failed.append(f"{module.name}: {exc}")
    # Модуль, переставший импортироваться, тихо выпал бы из инвентаризации, и «коды уникальны» стало
    # бы зелёным по ложной причине — тот же класс, что урок про allow-list (замечание ревью).
    assert not failed, "модули не импортируются, инвентаризация неполна: " + "; ".join(failed)

    by_code: dict[int, list[str]] = {}
    stack = [FinplanRunError]
    seen: set[type] = set()
    while stack:
        cls = stack.pop()
        if cls in seen:
            continue
        seen.add(cls)
        stack.extend(cls.__subclasses__())
        if cls is FinplanRunError:
            continue
        # Наследники, не переопределившие код, делят его с родителем намеренно — учитываем только
        # классы, объявившие `exit_code` в собственном теле.
        if "exit_code" in vars(cls):
            by_code.setdefault(int(cls.exit_code), []).append(f"{cls.__module__}.{cls.__name__}")
    return by_code


def test_exit_codes_are_unique() -> None:
    """Два разных исхода прогона не должны выглядеть одинаково для планировщика."""
    collisions = {code: names for code, names in _all_error_classes().items() if len(names) > 1}
    assert not collisions, (
        "коды возврата совпадают у разных ошибок: "
        + "; ".join(f"{code} → {sorted(names)}" for code, names in sorted(collisions.items()))
    )


def test_granularity_violation_has_its_own_code() -> None:
    """Конкретно нарушение гранулярности обязано быть отличимо в CI."""
    from src.reconcile.granularity_gate import GranularityViolation

    by_code = _all_error_classes()
    assert by_code.get(GranularityViolation.exit_code) == [
        "src.reconcile.granularity_gate.GranularityViolation"
    ], f"код {GranularityViolation.exit_code} делят: {by_code.get(GranularityViolation.exit_code)}"
