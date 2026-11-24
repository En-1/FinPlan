"""Окно 153 (hot-fix): Склады.НаправлениеБизнеса стал binary-GUID — резолв имён справочником.

При починке инцидента 19–23.11 архитекторы перевели реплику на ссылки: колонка
`Склады.НаправлениеБизнеса` хранит binary-GUID, имена выгружены справочником
`Справочники.НаправленияБизнеса` (замер 23.11: Розничное 3 953 / Оптовое 1 937 /
Интернет (МП) 61 складов-владельцев). Симптом поломки (прогон 23.11 15:52): строковые
сравнения с binary всегда ложны — `#obl=12968` (норма ~7 555), ветка 1 «Ост» ОПТ пустая,
весь домен wh_type «Розничное подразделение». Резолв на нашей стороне: LEFT JOIN справочника,
сравнения остаются именными (`@nb_opt/@nb_ret/@nb_ecom`, константы NB_* не меняются);
без отсечки — склад без НБ даёт nb NULL, как раньше пустые значения.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.config.source_registry import BY_NAME
from src.extract.contractor_warehouse_attrs import _WAREHOUSE_QUERY
from src.extract.sources import goods_balances_src as gbs

SRC = Path(__file__).resolve().parents[2] / "src"

_NBB_JOIN = f"LEFT JOIN {gbs._NBB} nbb ON nbb.Ссылка = s.НаправлениеБизнеса"


# --- REQ-1: резолв НБ справочником в #skl и #dop -------------------------------------------------

def _skl_into() -> str:
    """Оператор каталога #skl целиком: колонки (до `INTO #skl`) + FROM/JOIN (после)."""
    head = gbs._PHASE1.split("INTO #skl", 1)
    return head[0].rsplit(";", 1)[1] + "INTO #skl" + head[1].split(";", 1)[0]


def _dop_into() -> str:
    """Сегмент фазы 1 от `INTO #dop` до точки с запятой."""
    return gbs._PHASE1.split("INTO #dop", 1)[1].split(";", 1)[0]


def _require_skl_nb_resolution(skl: str) -> None:
    """Каталог #skl несёт имя НБ (`nb`), а не сырую ссылку: `nbb.Наименование AS nb`."""
    assert _NBB_JOIN in skl, "#skl обязан резолвить НБ справочником (GUID → имя)"
    assert "nbb.Наименование AS nb" in skl
    assert "s.НаправлениеБизнеса AS nb" not in skl, "сырое поле #skl — binary-GUID, не имя"


def _require_dop_nb_resolution(dop: str) -> None:
    """ДопРозн: LEFT JOIN справочника в обеих частях UNION; условия НБ — на имя справочника.
    Окно 154: условия несут NULL-политику пустой ссылки (имя NULL ⇒ НЕ-Розница/НЕ-Еком,
    ≡ 1С) — исключения @nb_ret/@nb_ecom живут внутри скобки OR, префикса AND больше нет."""
    assert dop.count(_NBB_JOIN) == 2, "LEFT JOIN справочника НБ — в ОБОИХ под-запросах ДопРозн"
    assert "nbb.Наименование IS NULL" in dop  # окно 154: пустая ссылка НБ входит в #dop
    assert "nbb.Наименование <> @nb_ret" in dop
    assert "nbb.Наименование <> @nb_ecom" in dop
    assert "s.НаправлениеБизнеса <> @" not in dop, "условия на сырое binary-поле всегда ложны"


def test_skl_nb_resolved_by_directory_pinned() -> None:
    _require_skl_nb_resolution(_skl_into())


def test_dop_nb_resolved_by_directory_pinned() -> None:
    _require_dop_nb_resolution(_dop_into())


def test_raw_field_regression_mutation_is_red() -> None:
    """Мутация «вернуть сырое поле» (состояние до окна 153) обязана краснить оба пина."""
    skl = _skl_into().replace(_NBB_JOIN, "").replace(
        "nbb.Наименование AS nb", "s.НаправлениеБизнеса AS nb"
    )
    assert skl != _skl_into(), "мутация #skl не применилась"
    with pytest.raises(AssertionError):
        _require_skl_nb_resolution(skl)

    dop = _dop_into().replace(f"    {_NBB_JOIN}\n", "").replace(
        "nbb.Наименование <> @nb_ret", "s.НаправлениеБизнеса <> @nb_ret"
    ).replace("nbb.Наименование <> @nb_ecom", "s.НаправлениеБизнеса <> @nb_ecom")
    assert dop != _dop_into(), "мутация #dop не применилась"
    with pytest.raises(AssertionError):
        _require_dop_nb_resolution(dop)


# --- Путь канала: SQL #КСAttr читает НаправлениеБизнеса — тот же резолв --------------------------

def test_channel_warehouse_sql_resolves_nb_name() -> None:
    """`_WAREHOUSE_QUERY` кормит `ks.business_direction` → `classify_channel` (сравнения с
    BUSINESS_RETAIL/BUSINESS_ECOM строковые): сырое binary-поле сделало бы их всегда ложными
    и каналы Розн/Е-ком тихо падали бы в ОСП. Окно 153 — резолв тем же способом."""
    assert (
        "LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.НаправленияБизнеса] AS nbb"
        in _WAREHOUSE_QUERY
    )
    flat = re.sub(r"\s+", " ", _WAREHOUSE_QUERY)
    assert "nbb.Наименование AS business_direction" in flat
    assert "skl.НаправлениеБизнеса AS business_direction" not in flat


# --- REQ-2: справочник в реестре источников -------------------------------------------------------

def test_nb_directory_registered() -> None:
    t = BY_NAME.get("Справочники.НаправленияБизнеса")
    assert t is not None, "справочник НБ обязан быть в реестре (полнота, принцип IX)"
    assert t.kind == "dimension"
    assert "bal" in t.blocks and "ctx" in t.blocks


# --- REQ-3: устаревших утверждений о строковом формате НБ в src нет -------------------------------

def test_no_stale_not_guid_claims_in_src() -> None:
    """Греп «не GUID» (в любом регистре) по src/ пуст: утверждение о строковом формате
    колонки переписано окном 153 (goods_balances_src, channel, contractor_warehouse_attrs)."""
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        stale = re.search(r"не\s+guid", text, re.IGNORECASE)
        assert stale is None, f"{path}: устаревшее утверждение о строковом формате НБ"
