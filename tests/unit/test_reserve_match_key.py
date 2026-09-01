"""Ключ сопоставления резерва B6 и ограждения диагностического режима (фича 005).

Проверки на ТЕКСТЕ SQL, без БД: предмет — структура запроса, а не числа.
"""

from __future__ import annotations

import pytest

from src.config.resolved_params import RESERVE_MATCH_DEFAULT, RESERVE_MATCH_MODES
from src.config.settings import MissingSettingError, load_reserve_match
from src.extract.sources import balances_src
from src.extract.sources.balances_src import build_balances_sql
from src.reconcile import balance_terms
from src.reconcile.balance_terms import invariant_is_defined


def _ka_sql(**kwargs: object) -> str:
    return build_balances_sql(
        None, placement_from_docs=False, request_source="itogi", **kwargs  # type: ignore[arg-type]
    )


# --- FR-001/FR-002: путь по умолчанию ---------------------------------------------------------------

def test_default_path_joins_reserve_by_row_key() -> None:
    """Резерв соединяется по естественному ключу строки, как и остальные члены формулы."""
    sql = _ka_sql()
    assert "LEFT JOIN rez ON rez.req = o.req AND rez.nom = o.nom AND rez.ka = o.ka" in sql


def test_default_path_has_no_bridge_and_no_arbitrary_pick() -> None:
    """FR-002: ни моста, ни выбора произвольного представителя в пути по умолчанию."""
    sql = _ka_sql()
    assert "kamap" not in sql, "мост не должен присутствовать в пути по умолчанию"
    assert "MIN(" not in sql, "выбор произвольного представителя запрещён (FR-002)"


def test_reserve_fold_and_having_share_one_key() -> None:
    """D2: свёртка и отсечка по знаку стоят на ОДНОМ ключе.

    Раньше `HAVING > 0` применялся на «узком» ключе — до сведения к `КлючиАналитики`, из-за чего
    компенсирующие пары между характеристиками внутри ключа не схлопывались перед проверкой знака.
    """
    cte = balances_src._REZ
    assert "GROUP BY Заявка, Номенклатура, КлючиАналитики" in cte
    group_pos = cte.index("GROUP BY")
    having_pos = cte.index("HAVING")
    assert group_pos < having_pos, "HAVING обязан идти ПОСЛЕ свёртки по тому же ключу"


def test_independent_copy_uses_the_same_key() -> None:
    """FR-005: правка внесена и в независимый пересчёт — иначе тождество упало бы по ложной причине."""
    assert "GROUP BY Заявка, Номенклатура, КлючиАналитики" in balance_terms._REZ
    assert "MIN(" not in balance_terms._REZ
    assert balance_terms._REZ_JOIN == "rez.req = pop.req AND rez.nom = pop.nom AND rez.ka = pop.ka"


def test_independent_copy_has_no_bridge_left() -> None:
    """Мост удалён из независимого пересчёта целиком: второй копии моста быть не должно."""
    assert not hasattr(balance_terms, "_KAMAP"), (
        "копия моста в независимом пересчёте вернула бы слепое пятно, ради устранения которого "
        "делалась фича"
    )


# --- FR-013: ограждения диагностического режима -----------------------------------------------------

def test_bridge_mode_reproduces_the_defect() -> None:
    """Диагностический режим действительно воспроизводит прежнее поведение (иначе замер бессмыслен)."""
    sql = _ka_sql(reserve_match="bridge")
    assert "kamap" in sql
    assert "MIN(ИДХарактеристики)" in sql
    assert "rez.idh = km.idh AND rez.pgn = km.pgn" in sql


def test_default_mode_is_ka(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ограждение 1: путь по умолчанию — исправленный, режим включается только явно.

    `RESERVE_MATCH` снимается из окружения: иначе строка в `.env` разработчика покрасила бы тест,
    ничего не сказав о коде (найдено на повторном `/speckit-review`).
    """
    monkeypatch.delenv("RESERVE_MATCH", raising=False)
    assert RESERVE_MATCH_DEFAULT == "ka"
    assert load_reserve_match(None) == "ka"
    assert _ka_sql() == _ka_sql(reserve_match="ka")


def test_bridge_takes_block_outside_invariant_domain() -> None:
    """Ограждение 3: в диагностическом режиме инвариант НЕ определён.

    Продуктивный путь там намеренно считает заведомо неверный резерв, а независимый — верный:
    расхождение было бы ожидаемым, а не находкой. Без ограждения диагностический прогон ронял бы
    блокирующий assert и приучал гасить его глазами.
    """
    assert invariant_is_defined(placement_from_docs=False, request_source="itogi") is True
    assert (
        invariant_is_defined(
            placement_from_docs=False, request_source="itogi", reserve_match="bridge"
        )
        is False
    )


def test_unknown_mode_rejected() -> None:
    """Неизвестное значение отвергается на входе, а не подставляется молча."""
    with pytest.raises(MissingSettingError, match="режим сопоставления резерва"):
        load_reserve_match("нет-такого")
    with pytest.raises(ValueError, match="режим сопоставления резерва"):
        _ka_sql(reserve_match="нет-такого")


def test_modes_registry_is_the_single_source_of_truth() -> None:
    """Список режимов объявлен один раз — в слое конфигурации."""
    assert RESERVE_MATCH_MODES == ("ka", "bridge")
    assert RESERVE_MATCH_DEFAULT in RESERVE_MATCH_MODES


# --- Отсечка и параметры не изменились (FR-012) -----------------------------------------------------

def test_parameter_order_unchanged_by_the_fix() -> None:
    """Порядок `?` не сдвинулся: ошибка порядка не падает, а молча меняет числа (принцип I)."""
    from src.models.run_metadata import PeriodParams
    from datetime import date

    period = PeriodParams(
        date0=date(2018, 10, 1), date1=date(2026, 5, 1), date2=date(2026, 6, 1),
        date3=date(2026, 7, 1), today=date(2026, 7, 24),
        shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
    )
    params = balances_src.balances_params(
        period, placement_from_docs=False, request_source="itogi"
    )
    # Число `?` в тексте обязано совпасть с числом параметров — в обоих режимах.
    for mode in RESERVE_MATCH_MODES:
        sql = _ka_sql(reserve_match=mode)
        assert sql.count("?") == len(params), (
            f"режим {mode}: {sql.count('?')} плейсхолдеров против {len(params)} параметров"
        )
