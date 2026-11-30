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
from src.capture.model import (
    BALANCES_SOURCES,
    SALES_SOURCES,
    CAPTURE_SOURCES,
    UNRESOLVED_PERIOD,
    CaptureRow,
    Checksum,
    Grain,
)
from src.models.errors import CaptureInvalidError

_REF_FIELDS = ("request_ref", "plan_ref", "cw_ref", "nomenclature_ref")


class CaptureValidationError(CaptureInvalidError):
    """Захват нарушает инварианты — отклонён, предыдущая версия остаётся действующей.

    Несёт нарушения СТРУКТУРНО (`violations`, `codes`), а не только текстом сообщения. Причина —
    наблюдаемость (окно 103, REQ-6): сводка отказа обязана назвать коды инвариантов, а разбирать их
    обратно из готовой строки значило бы завести вторую запись формата сообщения, которая разошлась
    бы с первой молча.
    """

    def __init__(self, message: str, violations: "tuple[Violation, ...]" = ()) -> None:
        super().__init__(message)
        self.violations = violations

    @property
    def codes(self) -> tuple[str, ...]:
        """Коды нарушенных инвариантов в порядке проверки, без повторов."""
        seen: dict[str, None] = {}
        for violation in self.violations:
            seen.setdefault(violation.code, None)
        return tuple(seen)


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


_BALANCES_REF_FIELDS = ("series_ref", "warehouse_ref", "warehouse_rest_ref", "nomenclature_ref")


def check_balances_rows(
    rows: list[CaptureRow], zero_mass_declared: int | None = None
) -> list[Violation]:
    """INV-B1, INV-B3, INV-B4 — инварианты строк grain `balances` (фича 007, контракт §4.6).

    Существующие INV-1/INV-9/INV-10 неприменимы к этому grain предметно: у balances-строк
    `channel`/`analytic_group_*` законно `None` (§4.4 «измерения нет на гранулярности»), а
    сентинела периода не существует (`period = as_of` по построению). Проверка ветвится по grain
    в `check_rows` ДО этих инвариантов — иначе оба дали бы ложные отказы на валидных строках.
    """
    violations: list[Violation] = []

    bad_sources = {r.source_code for r in rows if r.source_code not in BALANCES_SOURCES}
    if bad_sources:
        violations.append(
            Violation(
                "INV-B1",
                f"источники вне состава {{Ост, Пути, Резерв}} (контракт §4.6): {_sample(bad_sources)}. "
                "Транзит и ПутиКЗХ входят литералами Ост/Пути исходника",
            )
        )

    bad_refs: list[str] = []
    for row in rows:
        for field in _BALANCES_REF_FIELDS:
            value = getattr(row, field)
            if value is not None and len(value) != 16:
                bad_refs.append(f"{field}={value.hex()}")
        # Серия и номенклатура — обязательные измерения зерна (§4.6): их отсутствие — дефект
        # проводки, а не свойство данных (fetch уже подставляет сентинел 0x00…00). Склады могут
        # быть NULL по построению источника (резерв без КонтрагентСклада, «Пути» без СкладОст).
        if row.series_ref is None or row.nomenclature_ref is None:
            bad_refs.append(
                f"{row.source_code}: series_ref/nomenclature_ref пусты (ожидался сентинел 0x00…00)"
            )
    if bad_refs:
        violations.append(
            Violation("INV-B3", f"ссылочные поля balances-строк некорректны: {_sample(bad_refs)}")
        )

    if zero_mass_declared is not None:
        actual = sum(1 for r in rows if r.qty_pcs > 0 and r.mass_g == 0)
        if actual != zero_mass_declared:
            violations.append(
                Violation(
                    "INV-B4",
                    f"счётчик zero_mass_rows={zero_mass_declared} расходится со строками "
                    f"(пересчёт по захвату: {actual}) — «шт > 0, масса = 0» обязан быть виден "
                    "в метаданных точно (прецедент окна 121)",
                )
            )
    return violations


_SALES_REF_FIELDS = ("contractor_ref", "nomenclature_ref", "series_ref")


def check_sales_rows(
    rows: list[CaptureRow], null_rub_declared: int | None = None
) -> list[Violation]:
    """INV-S1, INV-S3, INV-S4 — инварианты строк grain `sales` (фича 008, контракт §4.7).

    Существующие INV-1/INV-3/INV-9/INV-10 неприменимы к этому grain предметно: `channel` несёт
    дословные литералы ТипПодр запроса (НЕ отчётные значения §4.5), источник домена один
    (`Продажи`), сентинела периода не существует (бакет месяца всегда разрешим). Проверка
    ветвится по grain в `check_rows` ДО этих инвариантов — иначе все три дали бы ложные
    отказы на валидных строках.
    """
    violations: list[Violation] = []

    bad_sources = {r.source_code for r in rows if r.source_code not in SALES_SOURCES}
    if bad_sources:
        violations.append(
            Violation(
                "INV-S1",
                f"источники вне состава {{Продажи}} (контракт §4.7): {_sample(bad_sources)}. "
                "Ветки запроса не кодируются (clarify 27.11: выводимы из зерна)",
            )
        )

    bad_refs: list[str] = []
    empty_group: list[str] = []
    for row in rows:
        for field in _SALES_REF_FIELDS:
            value = getattr(row, field)
            if value is not None and len(value) != 16:
                bad_refs.append(f"{field}={value.hex()}")
        # Контрагент/номенклатура/серия — обязательные измерения зерна (§4.7): их отсутствие —
        # дефект проводки, а не свойство данных (fetch уже подставил сентинел 0x00…00).
        if row.contractor_ref is None or row.nomenclature_ref is None or row.series_ref is None:
            bad_refs.append("пустые contractor/nomenclature/series_ref (ожидался сентинел 0x00…00)")
        # Группа объявлена NOT NULL (§4.7): отсутствие группы — сентинел '00000' в обеих
        # колонках, не пустота (та же конвенция, что INV-10 ЗЗ-домена).
        if not row.analytic_group_code or not row.analytic_group_name:
            empty_group.append(f"{row.source_code}: пустые analytic_group_* (ожидался '00000')")
    if bad_refs:
        violations.append(
            Violation("INV-S3", f"ссылочные поля sales-строк некорректны: {_sample(bad_refs)}")
        )
    if empty_group:
        violations.append(
            Violation(
                "INV-S3",
                f"у {len(empty_group)} строк пусты колонки группы: {_sample(empty_group)}. "
                "Отсутствие группы обозначается сентинелом '00000' (§4.4), не пустотой",
            )
        )

    if null_rub_declared is not None:
        actual = sum(1 for r in rows if r.cost_rub is None)
        if actual != null_rub_declared:
            violations.append(
                Violation(
                    "INV-S4",
                    f"счётчик null_rub_rows={null_rub_declared} расходится со строками "
                    f"(пересчёт по захвату: {actual}) — NULL-маска «мера не объявлена для "
                    "строки» обязана быть видна в метаданных точно (симметрия zero_mass 121)",
                )
            )
    return violations


def check_rows(rows: list[CaptureRow], grain: Grain) -> list[Violation]:
    """INV-1, INV-3, INV-4, INV-6, INV-9, INV-10 — инварианты состава строк (INV-2 снят, см. ниже)."""
    violations: list[Violation] = []

    if grain == "balances":
        # Собственные инварианты домена (контракт §4.6); существующие ниже неприменимы к нему
        # предметно (channel/analytic_group законно None, сентинела периода нет) — см. докстринг
        # `check_balances_rows`.
        return check_balances_rows(rows)
    if grain == "sales":
        # Собственные инварианты домена продаж (контракт §4.7): существующие INV-1/3/9/10
        # неприменимы предметно — см. докстринг `check_sales_rows`.
        return check_sales_rows(rows)

    bad_channels = {
        c for c in (r.channel for r in rows) if c is not None and c not in REPORT_CHANNELS
    }
    if bad_channels:
        violations.append(
            Violation(
                "INV-1",
                f"значения канала вне списка восьми отчётных: {_sample(bad_channels)}. "
                "Переименование (FR-013) сломано или появился новый канал",
            )
        )

    # INV-2 снят с уровня инварианта 2026-08-18: незнакомый код аналитической группы больше не
    # отклоняет захват, а фиксируется предупреждением в метаданных версии
    # (`analytic_groups.unresolved_group_codes`, `CaptureMeta.unknown_group_codes`). Причина —
    # реализация сервиса: `capture/load` такие коды принимает, а `dict_analytic_group` соседнего
    # контура — зеркало, чья несвежесть не делает данные BI неверными. Отказ здесь наказывал бы
    # корректный захват за отставание чужого справочника. Обязательным сопоставление остаётся на
    # записи выхода (этап 3), и отказ живёт там.

    # Отсутствие группы версию не отклоняет: строка получает сентинел `'00000'` в обеих колонках
    # (контракт §4.4). В `unknown_group_codes` сентинел не попадает — заводить в справочнике нечего, —
    # а его масштаб виден отдельной позицией метаданных: `CaptureMeta.empty_group_rows`
    # (на версии 35 — 29 строк из 729).

    bad_sources = {r.source_code for r in rows if r.source_code not in CAPTURE_SOURCES}
    if bad_sources:
        violations.append(
            Violation(
                "INV-3",
                f"источники вне состава восьми: {_sample(bad_sources)}. "
                "`Коррект` исключён сознательно (контракт §4.3; `ЗаяФакт` включён окном 151)",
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

    # INV-9 (введён 2026-08-18 вместе с правилом `period`; роль изменена 2026-08-19, контракт §4.1
    # «Четвёртый уровень»). Раньше он отклонял захват при любом неразрешённом периоде. Теперь он
    # **требует сентинел `'3999-11-01'` и `use_flag = 0`**: неразрешимость — реальное свойство части
    # данных (дефект мастер-данных 1С), и ронять из-за неё строки, которые в отчёт всё равно не идут,
    # значит терять весь недельный слой ради 14 строк из 184 362 (замер версии 36, 2026-08-25).
    #
    # Отклоняется ровно то, что подставить нечем и спрятать нельзя:
    #   * `period is None` — сентинел не проставлен (дефект проводки: `to_capture_row` ставит его сам);
    #   * сентинел на строке с `use_flag = 1` — она идёт в отчёт, и «периода нет» там означало бы
    #     фантомный ноябрь 3999 года в целевой сводной и в записи этапа 3.
    # Проверяем это своим инвариантом, а не ждём `422 row_invalid` от сервиса: тот пришёл бы за минуты
    # до конца прогона и без разбивки по источникам.
    bad_period: dict[str, int] = {}
    for row in rows:
        if row.period is None:
            key = f"{row.source_code} (период пуст, ожидался сентинел)"
        elif row.period == UNRESOLVED_PERIOD and row.use_flag:
            key = f"{row.source_code} (строка идёт в отчёт, а периода нет: сентинел при use_flag = 1)"
        else:
            continue
        bad_period[key] = bad_period.get(key, 0) + 1
    if bad_period:
        violations.append(
            Violation(
                "INV-9",
                f"у {sum(bad_period.values())} строк плановый период не разрешился ни одним уровнем "
                f"правила §4.1 (ни своя дата блока, ни ДатаАктуальности заявки, ни "
                f"ДатаОкончанияОтгрузки плана) и не обозначен допустимым способом "
                f"(по источникам: {', '.join(f'{k}={v}' for k, v in sorted(bad_period.items()))}). "
                f"Сентинел '{UNRESOLVED_PERIOD}' допустим ТОЛЬКО при use_flag = 0",
            )
        )

    # INV-10 (введён 2026-08-19). Обе колонки группы объявлены `NOT NULL`, и сервис отклоняет пустое
    # значение у ВСЕХ строк, не только у сентинельных. Проверяем сами — по той же причине, что и INV-9:
    # иначе `422 row_invalid` придёт от сервиса за минуты до конца прогона и без разбивки по источникам.
    # Пустым здесь остаться нечему: отсутствие группы даёт сентинел `'00000'` в обеих колонках, а группа,
    # разрешённая в BI неполно, считается неразрешённой (`load_bi_groups`). Пустое значение поэтому
    # означает дефект проводки, а не свойство данных (найдено на code-review).
    empty_group_fields: list[str] = []
    for row in rows:
        if not row.analytic_group_code:
            empty_group_fields.append(f"{row.source_code}: пустой analytic_group_code")
        if not row.analytic_group_name:
            empty_group_fields.append(f"{row.source_code}: пустое analytic_group_name")
    if empty_group_fields:
        violations.append(
            Violation(
                "INV-10",
                f"у {len(empty_group_fields)} строк пусты колонки группы: "
                f"{_sample(empty_group_fields)}. Отсутствие группы обозначается сентинелом "
                f"'00000' в обеих колонках (контракт §4.4), а не пустотой",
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
    actual_fine: dict[str, Decimal] = {}
    # Фича 008 (§4.7): руб-мера — только для grain sales (sum_rub не None = «объявлена»);
    # NULL-строки в сумму не входят и нулём не подменяются (INV-S2).
    actual_rub: dict[str, Decimal] = {}
    for row in rows:
        actual_rows[row.source_code] = actual_rows.get(row.source_code, 0) + 1
        actual_pcs[row.source_code] = actual_pcs.get(row.source_code, Decimal(0)) + row.qty_pcs
        actual_mass[row.source_code] = actual_mass.get(row.source_code, Decimal(0)) + row.mass_g
        actual_fine[row.source_code] = actual_fine.get(row.source_code, Decimal(0)) + row.mass_fine_g
        if row.cost_rub is not None:
            actual_rub[row.source_code] = actual_rub.get(row.source_code, Decimal(0)) + row.cost_rub

    violations: list[Violation] = []
    for source in sorted(set(actual_rows) | set(checksums)):
        declared = checksums.get(source)
        if declared is None:
            violations.append(Violation("INV-5", f"источник {source} есть в строках, но не в суммах"))
            continue
        if source not in actual_rows:
            violations.append(Violation("INV-5", f"источник {source} есть в суммах, но не в строках"))
            continue
        # Окно 121: чистота — четвёртое слагаемое INV-5, симметрично строкам/шт/массе.
        # `mass_fine_declared=False` — версия, записанная до сквозной проводимости меры:
        # проверять нечего, легаси читается без отказа (умолчание мандата). Объявленный
        # ноль проверяется как любое другое значение.
        fine_mismatch = (
            declared.mass_fine_declared and declared.sum_mass_fine_g != actual_fine[source]
        )
        if (
            declared.row_count != actual_rows[source]
            or declared.sum_qty_pcs != actual_pcs[source]
            or declared.sum_mass_g != actual_mass[source]
            or fine_mismatch
            or (
                declared.sum_rub is not None
                and declared.sum_rub != actual_rub.get(source, Decimal(0))
            )
        ):
            declared_fine = (
                "не объявлена" if not declared.mass_fine_declared else str(declared.sum_mass_fine_g)
            )
            violations.append(
                Violation(
                    "INV-5",
                    f"{source}: объявлено строк={declared.row_count}, шт={declared.sum_qty_pcs}, "
                    f"масса={declared.sum_mass_g}, чистота={declared_fine}, руб={declared.sum_rub}; фактически "
                    f"строк={actual_rows[source]}, шт={actual_pcs[source]}, масса={actual_mass[source]}, "
                    f"чистота={actual_fine[source]}",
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
    checksums: dict[str, Checksum],
    declared_as_of: datetime,
    applied_as_of: datetime | None,
) -> None:
    """Проверить все инварианты разом и отклонить захват при любом нарушении."""
    violations = (
        check_rows(rows, grain)
        + check_checksums(rows, checksums)
        + check_as_of(declared_as_of, applied_as_of)
    )
    if violations:
        raise CaptureValidationError(
            "захват отклонён, нарушены инварианты:\n" + "\n".join(f"  - {v}" for v in violations),
            tuple(violations),
        )


def rejection_summary(exc: CaptureValidationError) -> dict[str, object]:
    """Сводка ОТКАЗА захвата — то, что прогон печатает вместо паспорта версии.

    ## Зачем она есть (окно 103, REQ-6)

    `assert_valid` поднимается ДО `publish_local`, поэтому при нарушении инварианта версия захвата
    не создаётся и паспорт (`row_count`, отпечаток, счётчики) не печатается вовсе. Прогон при этом
    завершается кодом 18 и строкой в `stderr` — громко, но **бесструктурно**: планировщик и
    оператор видят «ошибка», а не «сорвался INV-9». Незамеченный отказ есть незамеченный пропуск
    ЦЕЛОГО прогона, а `INV-9` срабатывает по качеству мастер-данных 1С, то есть не по нашему
    дефекту и без предупреждения.

    Правило `INV-9` эта сводка НЕ трогает и не смягчает: вердикт «проверка права» вынесен 02.09,
    срабатывание — свойство данных. Меняется только видимость срабатывания снаружи.

    Коды берутся из `exc.codes`, а не разбором текста сообщения: разбор был бы второй записью
    формата и разошёлся бы с первой молча.
    """
    return {
        "status": "rejected",
        "exit_code": exc.exit_code,
        "violated_invariants": list(exc.codes),
        "violations": [str(v) for v in exc.violations],
    }
