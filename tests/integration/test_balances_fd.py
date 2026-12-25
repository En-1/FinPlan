"""ФЗ производных разрезов домена balances (фича 007, FR-006 / data-model §5).

Производные разрезы единого запроса (Подразделения/Родители складов, АналитическаяГруппа,
КатегорияОпт, ПодНаправление) в захват НЕ дублируются — они резолвятся при потреблении как
функции от (`warehouse_ref`, `nomenclature_ref`, резерва). Тест охраняет ровно предпосылку этого
решения: зависимость ЕДИНСТВЕННА. Сегодня она единственна по построению справочников (FK), и
именно поэтому тест — регрессия против изменения схемы (реквизит станет переопределяемым /
многозначным — тест покраснеет раньше, чем числа отчёта молча изменят смысл), а не проверка
текущих данных «на всякий случай».

Нарушение ФЗ — не молчаливая правка, а сигнал владельцу: разрез, не являющийся функцией ключа,
нельзя резолвить при потреблении, и решение ТЗ придётся пересматривать (принцип I).
"""

from __future__ import annotations

import pytest

from src.db.connection import fetch_all

pytestmark = pytest.mark.data_dependent


def test_subdivision_is_function_of_warehouse(conn) -> None:  # type: ignore[no-untyped-def]
    """Склад → Подразделение(+Родитель): единственный резолв в справочнике."""
    dup = fetch_all(
        conn,
        """
        SELECT COUNT(*) AS n FROM (
            SELECT s.Ссылка
            FROM bigsoft5_bi_storage.dbo.[Справочники.Склады] s
            JOIN bigsoft5_bi_storage.dbo.[Справочники.Подразделения] p ON p.Ссылка = s.Подразделение
            GROUP BY s.Ссылка
            HAVING COUNT(DISTINCT p.Родитель) > 1
        ) d
        """,
    )[0].n
    assert dup == 0, "Склад → Родитель подразделения стал многозначным — ФЗ производных разрезов нарушена"


def test_analytic_group_and_category_are_function_of_nomenclature(conn) -> None:  # type: ignore[no-untyped-def]
    """Номенклатура → (АналитическаяГруппа, КатегорияОпт): единственный резолв через группу."""
    dup = fetch_all(
        conn,
        """
        SELECT COUNT(*) AS n FROM (
            SELECT n.Ссылка
            FROM bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n
            JOIN bigsoft5_bi_storage.dbo.[Справочники.НоменклатурныеГруппы] g
                 ON g.Ссылка = n.НоменклатурнаяГруппа
            GROUP BY n.Ссылка
            HAVING COUNT(DISTINCT COALESCE(g.АналитическаяГруппа, 0x00)) > 1
                OR COUNT(DISTINCT COALESCE(g.КатегорияОпт, 0x00)) > 1
        ) d
        """,
    )[0].n
    assert dup == 0, (
        "Номенклатура → (АналитическаяГруппа, КатегорияОпт) стала многозначной — ФЗ производных "
        "разрезов нарушена: резолв при потреблении даст разные значения в одной строке захвата"
    )


def test_wh_type_of_local_capture_resolves_uniquely(conn, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Если локальный каталог уже несёт захват balances — классификация wh_type каждой строки
    резолвится из справочника единственным значением НБ/Подразделения (симметрия наблюдаемости)."""
    from src.capture.store import LocalCaptureStore
    from src.config.settings import load_capture_dir

    store = LocalCaptureStore(load_capture_dir(None))
    try:
        meta = store.latest("balances")
    except Exception:  # noqa: BLE001 — каталога может не быть вовсе
        meta = None
    if meta is None:
        pytest.skip("локального захвата balances нет — сверка классификации на первом прогоне")

    # Протокол `CaptureStore` (`store.py`): чтение строк — `rows(meta)`; `read_rows` в нём нет
    # (вызов был латентным — до захвата balances на станции тест скипается строкой выше).
    rows = store.rows(meta)
    warehouses = {r.warehouse_ref for r in rows if r.warehouse_ref}
    if not warehouses:
        pytest.skip("захват без складских ссылок")
    placeholders = ",".join("?" * len(warehouses))
    attrs = fetch_all(
        conn,
        f"""
        SELECT Ссылка, НаправлениеБизнеса AS nb, Подразделение AS pod
        FROM bigsoft5_bi_storage.dbo.[Справочники.Склады]
        WHERE Ссылка IN ({placeholders})
        """,
        tuple(sorted(warehouses)),
    )
    by_ref = {a.Ссылка: a for a in attrs}
    ambiguous = [
        bytes(r.warehouse_ref).hex()
        for r in rows
        if r.warehouse_ref in by_ref and by_ref[r.warehouse_ref].nb is None and r.wh_type is not None
    ]
    # wh_type без НБ склада возможен только у контрагент-складов резерва/КЗХ (гейт опт-иерархии);
    # для СКЛАДОВ направление обязано резолвиться — иначе классификация не воспроизводима.
    assert not ambiguous, f"у складов без НБ есть wh_type — классификация невоспроизводима: {ambiguous[:5]}"
