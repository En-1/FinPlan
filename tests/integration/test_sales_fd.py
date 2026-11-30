"""Фича 008, T021 (data_dependent): ФЗ-контроль аналитгруппы (data-model §5).

Аналитгруппа несётся в ЗЕРНЕ grain `sales` по решению владельца 27.11 — потребитель Э2 без BI
не может резолвить зависимость сам. Зависимость номенклатура → аналитгруппа обязана быть
функциональной: нарушение = размножение строк по разным группам, сигнал владельцу (мастер-данные
1С), не молчаливая правка. Живая BI; набор данных — MR не гейтит (свежесть/состояние BI).
"""

from __future__ import annotations

import pytest

from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection

pytestmark = pytest.mark.data_dependent


def test_analytic_group_is_functional_dependency_of_nomenclature() -> None:
    """Для каждой номенклатуры аналитгруппа единственна (через НоменклатурнуюГруппу)."""
    with get_connection(load_mssql_settings(), load_retry_settings()) as conn:
        rows = fetch_all(
            conn,
            """
SELECT COUNT(*) AS bad FROM (
  SELECT n.Ссылка
  FROM bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n
  LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] ng
         ON ng.Ссылка = n.НоменклатурнаяГруппа
  GROUP BY n.Ссылка
  HAVING COUNT(DISTINCT ng.АналитическаяГруппа) > 1
) b
""",
        )
    bad = int(rows[0].bad)
    assert bad == 0, (
        f"у {bad} номенклатур более одной аналитгруппы — ФЗ нарушена: строки grain sales "
        "размножатся по группам (не схлопнутся). Это дефект мастер-данных 1С — сигнал "
        "владельцу, не молчаливая правка (принцип V)"
    )
