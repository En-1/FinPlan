"""Unit-тесты сверок этапа 1 в `cli.py` (окно 133): Г2 — сверка заявок по скорректированному
населению, №4 — симметрия `AdmDeleted` у источника сверки планов, А2/П8 — счётчик NULL SUM.
Окно 136, волна 2 — источник сверки requests считает тот же фильтр статусов, что выгрузка
(резолв «Не согласован» 06.11).

`fetch_all` мокается в МОДУЛЕ-ВЛАДЕЛЬЦЕ (`src.cli`): функции сверки вызывают его оттуда, и мок в
`src.db.connection` проверял бы не тот вызов (правило окна 133: мок покрывает модуль-владелец).
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from types import SimpleNamespace

from src.cli import _reconcile_plans, _reconcile_requests
from src.config.resolved_params import (
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    STATUS_APPROVED,
    STATUS_NOT_APPROVED,
    SUPPLIER_KOSTROMA_CHAIN_FACTORY,
    SUPPLIER_TOPAZ_KOYUZ,
)
from src.extract.corrections import EMPTY_SERIES
from src.extract.plans import PlansFilter
from src.extract.requests import RequestsFilter
from src.models.contractor_warehouse import ContractorWarehouse
from src.models.request import RequestLine

CW = ContractorWarehouse(kind="warehouse", raw_guid=b"\x00" * 16, warehouse_ref=b"\x01" * 16)
DATE1 = date(2026, 6, 1)
AS_OF = datetime(2026, 8, 14, 9, 0, 0)
PLANS_FILTER = PlansFilter(organization_refs=(ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT), date1=DATE1)


def _request(qty: float, has_correction: bool = False) -> RequestLine:
    return RequestLine(
        request_ref=b"\x10" * 16,
        request_date=DATE1,
        status="approved",
        nomenclature_ref=b"\x20" * 16,
        qty_pcs=qty,
        qty=qty,
        has_correction=has_correction,
        has_reservation=False,
        contractor_warehouse=CW,
    )


def test_requests_source_sees_corrected_population(monkeypatch) -> None:
    """Г2 (реестр «Сверка этапа 1»/П6): строка с коррекцией сверяется по СКОРРЕКТИРОВАННОМУ
    количеству — коррекция ЗАМЕНЯЕТ количество заявки (specs/001 spec.md:134), не суммируется
    и не игнорируется. Источник дублирует логику `#Коррект` в SQL (CTE `кор` + COALESCE), а не
    переиспользует `apply_corrections`, — сверка остаётся независимой проверкой, не тавтологией.

    Негатив по тексту: замена `COALESCE(кор.qty_pcs, rt.КоличествоШт)` обратно на `rt.КоличествоШт`
    или снятие CTE `кор` красит структурные утверждения — сверка снова считала бы сырые строки.
    """
    captured: dict[str, object] = {}

    def fake_fetch_all(conn, sql, params):
        captured["sql"], captured["params"] = sql, params
        return [SimpleNamespace(cnt=1, qty_pcs=3.0, qty=3.0)]

    monkeypatch.setattr("src.cli.fetch_all", fake_fetch_all)
    # выгрузка: строка была 5.0, корректировка ЗАМЕНИЛА на 3.0 (apply_corrections уже отработал)
    extracted = [_request(3.0, has_correction=True)]

    section = _reconcile_requests(
        object(), RequestsFilter(date1=DATE1), extracted, date0=date(2026, 1, 1), as_of=AS_OF
    )

    assert section.status == "matched", "источник, считающий по скорректированному населению, сходится"
    sql = " ".join(str(captured["sql"]).split())
    assert "SUM(COALESCE(кор.qty_pcs, rt.КоличествоШт))" in sql
    assert "SUM(COALESCE(кор.qty, rt.Количество))" in sql
    assert "Документы.КорректировкаЗаявки.Товары" in sql
    # отбор CTE совпадает с выгрузкой коррекций после Г1: серия + AdmDeleted (qual и main)
    assert "кт.СерияНоменклатуры = ?" in sql
    assert "зт.AdmDeleted IS NULL" in sql and "кт.AdmDeleted IS NULL" in sql
    assert "rt.AdmDeleted IS NULL" in sql
    # сторона JOIN: у Заявка.Товары НЕТ колонки «Заявка» (таблица — табчасть заявки, связь через
    # `Ссылка`) — коррекция цепляется к шапке `r.Ссылка`; `rt.Заявка` падает на живой БД
    # (SQL 207, поймано интеграционным test_parametrized_run в окне 133)
    assert "кор.request_ref = r.Ссылка AND кор.nomenclature_ref = rt.Номенклатура" in sql
    # порядок связывания: qual подз (статус approved-only, дата0, ОП, ОП2, дата1) → серия →
    # дата1 main → статус×2, дата1 — один GUID в подз (ось корректировок B7, review 136 круг 1),
    # оба GUID FR-002 только в заявочном main (резолв 06.11, волна 2)
    assert captured["params"] == (
        STATUS_APPROVED,
        date(2026, 1, 1),
        SUPPLIER_TOPAZ_KOYUZ,
        SUPPLIER_KOSTROMA_CHAIN_FACTORY,
        DATE1,
        EMPTY_SERIES,
        DATE1,
        STATUS_APPROVED,
        STATUS_NOT_APPROVED,
        DATE1,
    )


def test_requests_reconcile_passes_both_status_guids(monkeypatch) -> None:
    """Волна правок review 136 (круг 1): статусы распределяются ПО ОСЯМ. Заявочная ось
    (main-контур, `r.Статус`) несёт ОБА GUID FR-002 — резолв 06.11 (волна 2): иначе после снятия
    not_covered раздел requests получает ложный дифференциал ~190,7 тыс. строк. Ось корректировок
    B7 (подзапрос `подз`, `з.Статус`) — approved-only, как расчёт (`sources/corrections_src.py:47`)
    и выгрузка (`src/extract/corrections.py`): резолв 06.11 расширял статусы ТОЛЬКО заявочной оси.
    Зонд: возврат `IN (?, ?)` в подз или одиночный GUID в main красит все утверждения ниже.
    """
    captured: dict[str, object] = {}

    def fake_fetch_all(conn, sql, params):
        captured["sql"], captured["params"] = sql, params
        return [SimpleNamespace(cnt=0, qty_pcs=0.0, qty=0.0)]

    monkeypatch.setattr("src.cli.fetch_all", fake_fetch_all)

    section = _reconcile_requests(
        object(), RequestsFilter(date1=DATE1), [], date0=date(2026, 1, 1), as_of=AS_OF
    )

    sql = " ".join(str(captured["sql"]).split())
    assert "з.Статус = ?" in sql, "qual-CTE подз: ось корректировок B7 approved-only"
    assert "з.Статус IN" not in sql, "подз не расширяет статусы: резолв 06.11 — только заявочная ось"
    assert "r.Статус IN (?, ?)" in sql, "основной WHERE: оба статуса FR-002"
    params = captured["params"]
    assert params[0] == STATUS_APPROVED, "подз: единственный GUID — утверждённые"
    assert params[7:9] == (STATUS_APPROVED, STATUS_NOT_APPROVED), "main: оба GUID по порядку"
    assert len(params) == 10, "параметров 10: один GUID в подз + два в main + семь прочих"
    assert "Утвержден + Не согласован (резолв 06.11)" in section.filter_description
    assert "не резолвлена" not in section.filter_description, (
        "формулировка нерезолвленного статуса вернулась в filter_description"
    )


def test_plans_source_filters_soft_deleted_rows(monkeypatch) -> None:
    """№4: источник сверки планов видит то же население, что выгрузка (`pt.AdmDeleted IS NULL`),
    иначе новый фильтр выгрузки сам рождал бы ложное расхождение сверки. Негатив: снятие — краснеет.
    """
    captured: dict[str, object] = {}

    def fake_fetch_all(conn, sql, params):
        captured["sql"] = sql
        return [SimpleNamespace(cnt=0, qty_pcs=0.0, qty=0.0)]

    monkeypatch.setattr("src.cli.fetch_all", fake_fetch_all)

    section = _reconcile_plans(object(), PLANS_FILTER, [], as_of=AS_OF)

    assert section.status == "matched"
    assert "pt.AdmDeleted IS NULL" in " ".join(str(captured["sql"]).split())


def test_null_source_sum_zeroing_is_visible(monkeypatch, caplog) -> None:
    """А2/П8 (реестр «Сверка этапа 1»): NULL SUM источника → 0 остаётся (значение мер окно не
    меняет), но замена наблюдаема — счётчик названных мер в логе (прецедент 121-А3 `zero_mass_rows`;
    замер 116: 0 таких строк на моменте). Негатив: возврат к молчаливой замене красит тест.
    """
    monkeypatch.setattr(
        "src.cli.fetch_all", lambda conn, sql, params: [SimpleNamespace(cnt=0, qty_pcs=None, qty=None)]
    )

    with caplog.at_level(logging.WARNING, logger="finplan"):
        section = _reconcile_plans(object(), PLANS_FILTER, [], as_of=AS_OF)

    assert section.qty_pcs_source == 0.0 and section.qty_source == 0.0
    assert "SUM источника NULL" in caplog.text, "тихая замена NULL→0 снова не наблюдаема"
    assert "заменено на 0 мер: 2" in caplog.text
