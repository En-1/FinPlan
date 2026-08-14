"""Инварианты захвата INV-1…INV-7 (`specs/004-registr-vyborki/data-model.md` §8).

Проверяются **до** публикации: версия либо описывает согласованный момент и корректный состав, либо не
существует. Все нарушения собираются разом и перечисляются **конкретными значениями** — «захват
невалиден» не позволяет ни оценить масштаб, ни понять, что чинить, а именно это и требуется в ответ.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from src.capture.channels import REPORT_CHANNELS
from src.capture.model import CAPTURE_SOURCES, CaptureRow, Checksum, Grain
from src.models.errors import CaptureInvalidError

_REF_FIELDS = ("request_ref", "plan_ref", "cw_ref", "nomenclature_ref")


class CaptureValidationError(CaptureInvalidError):
    """Захват нарушает инварианты — отклонён, предыдущая версия остаётся действующей."""


@dataclass(frozen=True)
class Violation:
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def _sample(values: set[str] | list[str], limit: int = 10) -> str:
    ordered = sorted(values)
    shown = ", ".join(ordered[:limit])
    return shown if len(ordered) <= limit else f"{shown} … (всего {len(ordered)})"


def check_rows(rows: list[CaptureRow], grain: Grain, known_group_codes: set[str]) -> list[Violation]:
    """INV-1…INV-4, INV-6 — инварианты состава строк."""
    violations: list[Violation] = []

    bad_channels = {r.channel for r in rows if r.channel not in REPORT_CHANNELS}
    if bad_channels:
        violations.append(
            Violation(
                "INV-1",
                f"значения канала вне списка восьми отчётных: {_sample(bad_channels)}. "
                "Переименование (FR-013) сломано или появился новый канал",
            )
        )

    # Пустой код — «группа не определена в источнике». Это свойство исходных данных, а не дефект
    # захвата, поэтому версия не отклоняется; строки видны в метаданных отдельной позицией, и на
    # этапе 3 их нельзя будет сопоставить с выходом — но узнать об этом нужно из чисел, а не из отказа.
    bad_groups = {
        r.analytic_group_code
        for r in rows
        if r.analytic_group_code and r.analytic_group_code not in known_group_codes
    }
    if bad_groups:
        violations.append(
            Violation(
                "INV-2",
                f"коды аналитических групп не разрешаются справочником: {_sample(bad_groups)}",
            )
        )

    bad_sources = {r.source_code for r in rows if r.source_code not in CAPTURE_SOURCES}
    if bad_sources:
        violations.append(
            Violation(
                "INV-3",
                f"источники вне состава семи: {_sample(bad_sources)}. "
                "`ЗаяФакт` и `Коррект` исключены сознательно (контракт §4.3)",
            )
        )

    if grain == "summary":
        excluded = sum(1 for r in rows if not r.use_flag)
        if excluded:
            violations.append(
                Violation(
                    "INV-4",
                    f"в сводной гранулярности {excluded} строк с `use_flag = 0`; "
                    "суточный слой содержит только то, что идёт в отчёт (контракт §3)",
                )
            )

    bad_refs: list[str] = []
    for row in rows:
        for field in _REF_FIELDS:
            value = getattr(row, field)
            if value is not None and len(value) != 16:
                bad_refs.append(f"{field}={value.hex()}")
    if bad_refs:
        violations.append(
            Violation("INV-6", f"ссылочные поля не по 16 байт: {_sample(bad_refs)}")
        )

    return violations


def check_checksums(
    rows: list[CaptureRow], checksums: dict[str, Checksum]
) -> list[Violation]:
    """INV-5 — контрольные суммы метаданных совпадают с фактическими строками.

    Расхождение означает, что метаданные и строки разъехались (например, строки пересобрали после
    расчёта сумм) — публиковать такую версию нельзя: аудит по ней врал бы.
    """
    actual_rows: dict[str, int] = {}
    actual_pcs: dict[str, Decimal] = {}
    actual_mass: dict[str, Decimal] = {}
    for row in rows:
        actual_rows[row.source_code] = actual_rows.get(row.source_code, 0) + 1
        actual_pcs[row.source_code] = actual_pcs.get(row.source_code, Decimal(0)) + row.qty_pcs
        actual_mass[row.source_code] = actual_mass.get(row.source_code, Decimal(0)) + row.mass_g

    violations: list[Violation] = []
    for source in sorted(set(actual_rows) | set(checksums)):
        declared = checksums.get(source)
        if declared is None:
            violations.append(Violation("INV-5", f"источник {source} есть в строках, но не в суммах"))
            continue
        if source not in actual_rows:
            violations.append(Violation("INV-5", f"источник {source} есть в суммах, но не в строках"))
            continue
        if (
            declared.row_count != actual_rows[source]
            or declared.sum_qty_pcs != actual_pcs[source]
            or declared.sum_mass_g != actual_mass[source]
        ):
            violations.append(
                Violation(
                    "INV-5",
                    f"{source}: объявлено строк={declared.row_count}, шт={declared.sum_qty_pcs}, "
                    f"масса={declared.sum_mass_g}; фактически строк={actual_rows[source]}, "
                    f"шт={actual_pcs[source]}, масса={actual_mass[source]}",
                )
            )
    return violations


def check_as_of(declared: datetime, applied: datetime | None) -> list[Violation]:
    """INV-7 — объявленный `as_of` совпадает с фактически применённым в отсечке.

    Расхождение означает, что версия объявляет один момент, а собрана на другом, то есть аудит «на
    каких входах» показывает не те входы (принцип III).

    **Честная граница этой проверки.** Сегодня оба значения приходят из одного `AsOfDecision`, поэтому
    инвариант ловит **ошибку проводки**, а не независимо подтверждает момент: он сработает, если в
    вызывающем коде появится второй источник момента (например, CLI-опция `--as-of`, переданная в
    чтение, но не в метаданные) или если политика окажется `latest` и отсечка не применится вовсе.
    Полностью независимой проверка станет, когда путь чтения начнёт **возвращать** применённый момент,
    а не получать его параметром. Называть это здесь важнее, чем выглядеть сильнее: тавтологичный
    инвариант, принятый за настоящий, уже находили гейтом в фиче 003 (тождество баланса).
    """
    if applied is None:
        return [
            Violation(
                "INV-7",
                f"объявлен as_of={declared.isoformat()}, но отсечка не применялась (политика latest) — "
                "захват без отсечки не описывает объявленный момент",
            )
        ]
    if applied != declared:
        return [
            Violation(
                "INV-7",
                f"объявлен as_of={declared.isoformat()}, применён {applied.isoformat()}",
            )
        ]
    return []


def assert_valid(
    rows: list[CaptureRow],
    grain: Grain,
    known_group_codes: set[str],
    checksums: dict[str, Checksum],
    declared_as_of: datetime,
    applied_as_of: datetime | None,
) -> None:
    """Проверить все инварианты разом и отклонить захват при любом нарушении."""
    violations = (
        check_rows(rows, grain, known_group_codes)
        + check_checksums(rows, checksums)
        + check_as_of(declared_as_of, applied_as_of)
    )
    if violations:
        raise CaptureValidationError(
            "захват отклонён, нарушены инварианты:\n" + "\n".join(f"  - {v}" for v in violations)
        )
