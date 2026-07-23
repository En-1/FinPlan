"""Заявка — data-model.md → Заявка."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from src.models.contractor_warehouse import ContractorWarehouse

RequestStatus = Literal["approved", "unagreed"]


@dataclass(frozen=True)
class RequestLine:
    """Одна строка Документы.Заявка.Товары, с применёнными корректировками и резервированием.

    qty/qty_pcs отражают АКТУАЛЬНОЕ состояние (исходная строка + корректировки), не промежуточные
    версии — см. Edge Case в spec.md и src/extract/corrections.py.
    """

    request_ref: bytes
    request_date: date
    status: RequestStatus
    nomenclature_ref: bytes
    qty_pcs: float
    qty: float
    has_correction: bool
    has_reservation: bool
    contractor_warehouse: ContractorWarehouse
