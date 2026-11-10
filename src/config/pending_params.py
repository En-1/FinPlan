"""Незакрытые GUID-параметры — явный маркер вместо угадывания/подстановки.

См. params.md (обновлено 2026-07-23, T040 закрыт):

- `@Свойство`, `@СвойствоДМ`, `@ВидУстан` — закрыты решением «не резолвить, изменить запрос»
  (блоки #Коррект/#ФаактДатаПлан/#СОстСУ скорректированы в extract/*.py, GUID реально не нужен).
- `ОсновнойМеталл` («Золото»), `СостояниеПлана` («Закрыт», резолвлен по плану №4286019) — оба
  резолвлены (T040 завершён), см. `src/config/resolved_params.py` (`METAL_GOLD`, `PLAN_STATE_CLOSED`).

"""

from __future__ import annotations

from typing import Final

NOT_RESOLVED: Final[None] = None

# Ключи — человекочитаемое имя параметра (как в params.md), значение — GUID (bytes) либо NOT_RESOLVED.
# «СтатусНесогласована» снят окном 136 (10.11): GUID «Не согласован» 0xa167…51ca резолвлен
# владельцем 06.11 и перенесён в resolved_params.py (STATUS_NOT_APPROVED) — см. историю в
# src/reconcile/coverage.py.
PENDING_PARAMS: Final[dict[str, bytes | None]] = {}


def is_pending(param_name: str) -> bool:
    """True, если параметр всё ещё не резолвлен (раздел должен получить статус not_covered)."""
    return PENDING_PARAMS.get(param_name) is NOT_RESOLVED and param_name in PENDING_PARAMS
