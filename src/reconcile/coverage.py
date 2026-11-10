"""Пометка неполного покрытия сверки — FR-008, contracts/reconciliation-report.md.

Если раздел зависит от параметра из src/config/pending_params.py (ещё не резолвлен), статус
принудительно `not_covered` — неполнота фиксируется явно, а не маскируется под «сверка пройдена».

История: `plans` зависел от `ОсновнойМеталл`/`СостояниеПлана` — оба резолвлены на T040 (2026-07-23),
зависимость снята. `balances_requests` считался not_covered из-за предполагаемой «формулы нетто» — при
уточнении с владельцем выяснилось, что формулы нет: оригинальный отчёт 1С сам переносит 4 ресурса
регистра ОстаткиЗаявок.Остатки как отдельные колонки, без вычисления единого остатка (см.
src/extract/balances.py) — зависимость тоже снята. `requests` зависел от `СтатусНесогласована`
(найдено на /speckit-verify 2026-07-23) — снят 10.11 окном 136: GUID «Не согласован» 0xa167…51ca
резолвлен владельцем 06.11 и вошёл в фильтр статусов выгрузки (FR-002, `STATUS_NOT_APPROVED`).
"""

from __future__ import annotations

from dataclasses import replace

from src.config.pending_params import PENDING_PARAMS, is_pending
from src.models.reconciliation_report import ReconciliationSection, SectionName

# Какие разделы зависят от каких незакрытых параметров (params.md). Пусто, пока не появится новый
# неподтверждённый параметр — не значит "проверка не нужна", значит "сейчас нечего проверять".
SECTION_DEPENDENCIES: dict[SectionName, tuple[str, ...]] = {
    "plans": (),
    "requests": (),  # СтатусНесогласована снят окном 136 (резолв владельца 06.11) — см. историю выше
    "balances_requests": (),
    "balances_plans": (),
    "contractor_warehouse_resolution": (),
}


def apply_coverage(section: ReconciliationSection) -> ReconciliationSection:
    pending = [p for p in SECTION_DEPENDENCIES.get(section.section, ()) if is_pending(p)]
    if not pending:
        return section

    joined = ", ".join(pending)
    comment = (
        f"Раздел не полностью покрыт сверкой: параметр(ы) {joined} не резолвлены (params.md) — "
        "фильтр по ним не применялся при выгрузке."
    )
    return replace(section, status="not_covered", comment=comment)


def any_params_pending() -> bool:
    return any(is_pending(name) for name in PENDING_PARAMS)
