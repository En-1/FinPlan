"""Unit-тест классификации канала `Поле2` и «Ручник» (tasks T023/T024)."""

from __future__ import annotations

from decimal import Decimal

from src.config.resolved_params import RETAIL_DEPT_CLOSED
from src.extract.contractor_warehouse_attrs import KsAttr
from src.extract.nomenclature import NomenclatureAttrs
from src.extract.shish import ChannelFlags
from src.models.tab_row import TabRow
from src.transform.channel import BUSINESS_ECOM, BUSINESS_RETAIL, classify_channel, is_ruchnik
from src.transform.context import TransformContext

CW = b"\x11" * 16
HEAD = b"\x22" * 16
NOM = b"\x33" * 16


def _row(**over) -> TabRow:
    base = dict(
        source="ЗаяУтв", qty_pcs=Decimal(1), qty=Decimal(1), reserve=None, contract_type_ref=None,
        analytic_group_ref=None, nomenclature_ref=NOM, period=None, request_ref=b"\x01" * 16,
        plan_ref=None, warehouse_sender_ref=None, auto_placement=None, auto_reservation=None,
        cw_channel_ref=CW, cw_field3_ref=CW, actuality_date=None,
    )
    base.update(over)
    return TabRow(**base)


def _ctx(ks: KsAttr | None = None, flags: dict | None = None, shish: dict | None = None,
         nom: NomenclatureAttrs | None = None) -> TransformContext:
    return TransformContext(
        ks_attr={CW: ks} if ks else {},
        channel_flags=flags or {},
        shish=shish or {},
        nom_attrs={NOM: nom} if nom else {},
        warehouse_names={},
    )


def test_no_document_ref_is_osp() -> None:
    assert classify_channel(_row(request_ref=None), _ctx()) == "Остатки ОСП"


def test_retail_by_subdivision_parent() -> None:
    ks = KsAttr(cw_ref=CW, kind="Склад", subdivision_parent_ref=RETAIL_DEPT_CLOSED)
    assert classify_channel(_row(), _ctx(ks)) == "Розница"


def test_retail_by_business_direction() -> None:
    ks = KsAttr(cw_ref=CW, kind="Склад", business_direction=BUSINESS_RETAIL)
    assert classify_channel(_row(), _ctx(ks)) == "Розница"


def test_ecom() -> None:
    ks = KsAttr(cw_ref=CW, kind="Склад", business_direction=BUSINESS_ECOM)
    assert classify_channel(_row(), _ctx(ks)) == "Е-ком"


def test_vystavka_but_not_kazah() -> None:
    ks = KsAttr(cw_ref=CW, kind="Склад", subdivision_name="Выставка Москва")
    assert classify_channel(_row(), _ctx(ks)) == "Остатки Выст"


def test_kazahstan() -> None:
    ks = KsAttr(cw_ref=CW, kind="Склад", subdivision_name="Склад Казахстан")
    assert classify_channel(_row(), _ctx(ks)) == "Казахстан"


def test_ved_by_head_flag() -> None:
    ks = KsAttr(cw_ref=CW, kind="Контрагент", head_ref=HEAD)
    assert classify_channel(_row(), _ctx(ks, flags={HEAD: ChannelFlags(ved=True)})) == "Клиенты ВЭД"


def test_seteviki_by_head_flag() -> None:
    ks = KsAttr(cw_ref=CW, kind="Контрагент", head_ref=HEAD)
    assert classify_channel(_row(), _ctx(ks, flags={HEAD: ChannelFlags(brusov=True)})) == "Клиенты Сетевики"


def test_surikov_by_head_flag() -> None:
    ks = KsAttr(cw_ref=CW, kind="Контрагент", head_ref=HEAD)
    assert classify_channel(_row(), _ctx(ks, flags={HEAD: ChannelFlags(surikov=True)})) == "Клиенты ОСП"


def test_default_osp() -> None:
    ks = KsAttr(cw_ref=CW, kind="Контрагент", name="Прочий контрагент")
    assert classify_channel(_row(), _ctx(ks)) == "Остатки ОСП"


def test_branch_order_retail_wins_over_ved() -> None:
    # Розница проверяется раньше ВЭД: НБ=Розница + ВЭД-флаг → всё равно Розн.
    ks = KsAttr(cw_ref=CW, kind="Склад", business_direction=BUSINESS_RETAIL, head_ref=HEAD)
    assert classify_channel(_row(), _ctx(ks, flags={HEAD: ChannelFlags(ved=True)})) == "Розница"


def test_ruchnik() -> None:
    nom = NomenclatureAttrs(NOM, None, None, None, None, None, None, None, "Кольца ручной работы")
    assert is_ruchnik(_row(), _ctx(nom=nom)) == 1
    nom2 = NomenclatureAttrs(NOM, None, None, None, None, None, None, None, "Литьё")
    assert is_ruchnik(_row(), _ctx(nom=nom2)) == 0
    assert is_ruchnik(_row(nomenclature_ref=None), _ctx()) == 0
