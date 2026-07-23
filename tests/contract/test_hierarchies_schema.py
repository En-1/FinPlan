"""Contract-тест: структуры иерархий контрагентов/подразделений (FR-003/FR-013, C1/C2 из /speckit-analyze)."""

from __future__ import annotations

import dataclasses

from src.extract.hierarchies import (
    CHANNEL_ROOT_LABELS,
    RETAIL_DEPT_LABELS,
    ContractorChannelMembership,
    RetailDepartment,
)
from src.extract.turnovers import PlanTurnoverRow


def test_contractor_channel_membership_fields() -> None:
    fields = {f.name for f in dataclasses.fields(ContractorChannelMembership)}
    assert {"contractor_ref", "root_label"} <= fields


def test_retail_department_fields() -> None:
    fields = {f.name for f in dataclasses.fields(RetailDepartment)}
    assert {"department_ref", "root_label"} <= fields


def test_plan_turnover_row_fields() -> None:
    fields = {f.name for f in dataclasses.fields(PlanTurnoverRow)}
    assert {"plan_ref", "nomenclature_ref", "qty_pcs", "qty_pcs_assembled"} <= fields


def test_channel_root_labels_cover_all_four_roots() -> None:
    assert len(CHANNEL_ROOT_LABELS) == 4


def test_retail_dept_labels_cover_all_four_departments() -> None:
    assert len(RETAIL_DEPT_LABELS) == 4
