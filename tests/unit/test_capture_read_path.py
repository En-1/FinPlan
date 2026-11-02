"""Путь чтения версии из БД и доставка счётчиков во все четыре адресата.

Заведено по находкам финального `verifier`: девять мутаций выжили, и все — **за пределами** `fold`.
Само правило считалось верно, а вот доставка результата не проверялась нигде:

* счётчики не доезжали до `meta.json`, до тела публикации и до вывода CLI — а T092 утверждала, что
  доезжают;
* восстановленное предупреждение о сентинеле (T094) можно было откатить обратно на мёртвое условие;
* переписанный под фактическую схему `_meta_from_row` не был закрыт **ничем**, и мутация, превращающая
  «готовность не записана» в «готовность прошла», проходила зелёной — то есть версия с неизвестной
  готовностью читалась бы как проверенная. Это прямое нарушение принципа V (неполноту не скрывать), и
  именно такие дефекты дорого стоят: они не ломают прогон, а тихо меняют смысл прочитанного.

`pyodbc.Row` не конструируется вручную, поэтому строка БД подменяется простым объектом с теми же
атрибутами: `_meta_from_row` обращается к ним по имени, а не через курсор.
"""

from __future__ import annotations

import ast
import json
import pathlib
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.capture.db_reader import _meta_from_row
from src.capture.model import EMPTY_GROUP_CODE
from src.capture.publisher import meta_payload
from src.capture.store import LocalCaptureStore
from tests.contract.test_publish_payload import meta_for, summary_row


#: Пути от корня репозитория, а не от текущего каталога: иначе тест зелёный только при
#: запуске pytest из корня (найдено на code-review).
_REPO = pathlib.Path(__file__).resolve().parents[2]


def _REPO_PATH(relative: str) -> pathlib.Path:
    return _REPO / relative

AS_OF = datetime(2026, 8, 19, 8, 57, 38)
LOADED = datetime(2026, 8, 19, 9, 10, 0)


class FakeRow:
    """Строка `capture_batch` в терминах фактической схемы (замер 2026-08-18)."""

    def __init__(self, **fields: Any) -> None:
        defaults: dict[str, Any] = {
            "capture_id": 42,
            "as_of": AS_OF,
            "grain": "summary",
            "status": "accepted",
            "row_count": 729,
            "fingerprint": "a" * 64,
            "checksum_qty_pcs": Decimal("1666217.000"),
            "checksum_mass_g": Decimal("1892892.432"),
            "checksum_mass_fine_g": None,
            "unknown_group_codes": None,
            "source_diagnostics": None,
            "loaded_at": LOADED,
            "loaded_by": "finplan",
        }
        defaults.update(fields)
        for key, value in defaults.items():
            setattr(self, key, value)


def diagnostics(**extra: Any) -> str:
    base: dict[str, Any] = {
        "as_of_source": "max_non_rollbackable",
        "tool_version": "2.5.0",
        "empty_group_rows": 29,
        "period_from_plan_rows": 3,
        "readiness": {
            "overall": "passed",
            "decided_at": AS_OF.isoformat(),
            "checks": {
                "stability": {"status": "passed", "detail": "две одинаковые пробы"},
                "propagation": {"status": "passed", "detail": "20/20"},
                "thresholds": {"status": "passed", "detail": "разрыв 319 с"},
            },
        },
        "sources": [
            {
                "source_code": "ФактПлан",
                "tables": ["Документы.План"],
                "load_class": "incremental",
                "vintage": "2026-08-19T08:55:00",
                "residual_gap_seconds": 158,
                "cutoff_applied": True,
                "threshold_seconds": 86400,
            }
        ],
        "checksums_by_source": {
            "ФактПлан": {"row_count": 262, "qty_pcs": "766147.000", "mass_g": "762730.530"}
        },
    }
    base.update(extra)
    return json.dumps(base, ensure_ascii=False)


# --- чтение версии из фактической схемы ----------------------------------------------------------


def test_scalar_columns_come_from_the_table() -> None:
    meta = _meta_from_row(FakeRow(source_diagnostics=diagnostics()))  # type: ignore[arg-type]
    assert meta.capture_id == 42
    assert meta.as_of == AS_OF
    assert meta.grain == "summary"
    assert meta.row_count == 729
    assert meta.fingerprint == "a" * 64
    # `created_at`/`created_by` в развёрнутой таблице называются `loaded_at`/`loaded_by`.
    assert meta.created_at == LOADED
    assert meta.created_by == "finplan"


def test_audit_metadata_comes_from_source_diagnostics() -> None:
    """Колонок `as_of_source`/`tool_version`/`sources_json` в таблице нет — читаем из диагностики."""
    meta = _meta_from_row(FakeRow(source_diagnostics=diagnostics()))  # type: ignore[arg-type]
    assert meta.as_of_source == "max_non_rollbackable"
    assert meta.tool_version == "2.5.0"
    assert meta.empty_group_rows == 29
    assert meta.period_from_plan_rows == 3
    assert [s.source_code for s in meta.sources] == ["ФактПлан"]
    assert meta.sources[0].residual_gap_seconds == 158
    assert meta.sources[0].vintage == datetime(2026, 8, 19, 8, 55)
    assert meta.readiness.overall == "passed"


def test_the_two_counters_are_not_swapped() -> None:
    """Разные величины с одинаковым типом — самая тихая из возможных подмен."""
    meta = _meta_from_row(  # type: ignore[arg-type]
        FakeRow(source_diagnostics=diagnostics(empty_group_rows=29, period_from_plan_rows=3))
    )
    assert (meta.empty_group_rows, meta.period_from_plan_rows) == (29, 3)


def test_per_source_checksums_are_preferred_over_the_scalar_totals() -> None:
    meta = _meta_from_row(FakeRow(source_diagnostics=diagnostics()))  # type: ignore[arg-type]
    assert set(meta.checksums) == {"ФактПлан"}
    assert meta.checksums["ФактПлан"].sum_qty_pcs == Decimal("766147.000")
    assert meta.checksums["ФактПлан"].sum_mass_g == Decimal("762730.530")


def test_measures_are_not_swapped_in_the_fallback_totals() -> None:
    """Версия без разбивки: итог берётся из колонок, и штуки не должны встать на место массы."""
    meta = _meta_from_row(FakeRow())  # type: ignore[arg-type]
    assert set(meta.checksums) == {""}, "итог кладётся под пустым ключом, а не под именем источника"
    assert meta.checksums[""].sum_qty_pcs == Decimal("1666217.000")
    assert meta.checksums[""].sum_mass_g == Decimal("1892892.432")
    assert meta.checksums[""].row_count == 729


def test_unrecorded_readiness_is_failed_not_passed() -> None:
    """Принцип V: «не записано» и «проверка прошла» обязаны различаться.

    Мутация `status="failed"` → `"passed"` выживала — версия с неизвестной готовностью читалась бы как
    проверенная, то есть аудит утверждал бы непроверенное.
    """
    meta = _meta_from_row(FakeRow())  # type: ignore[arg-type]
    assert meta.readiness.overall == "failed"
    for check in meta.readiness.checks:
        assert check.status == "failed"
        assert "не записано" in check.detail
    assert meta.as_of_source == "unknown"
    assert meta.tool_version == "unknown"


def test_unparseable_diagnostics_do_not_break_the_read() -> None:
    """Строки и суммы у такой версии на месте — падать на середине чтения незачем."""
    meta = _meta_from_row(FakeRow(source_diagnostics="<html>не json</html>"))  # type: ignore[arg-type]
    assert meta.row_count == 729
    assert meta.sources == ()
    assert meta.readiness.overall == "failed"


def test_unknown_codes_are_read_in_both_shapes() -> None:
    """Наш словарь «код → причина» и плоский список сервиса — разные формы одного поля."""
    ours = _meta_from_row(  # type: ignore[arg-type]
        FakeRow(unknown_group_codes=json.dumps({"00099": "missing", "00098": "inactive"}))
    )
    assert ours.unknown_group_codes == {"00099": "missing", "00098": "inactive"}

    theirs = _meta_from_row(FakeRow(unknown_group_codes=json.dumps(["00099"])))  # type: ignore[arg-type]
    assert theirs.unknown_group_codes == {"00099": "unspecified"}, (
        "причину в плоском списке сервис не сообщает — выдумывать её нельзя"
    )

    assert _meta_from_row(FakeRow()).unknown_group_codes == {}  # type: ignore[arg-type]


def test_the_query_does_not_mention_columns_that_do_not_exist() -> None:
    """Развёрнутая схема не имеет пяти колонок нашего контракта — запрос обязан их не упоминать."""
    from src.capture.db_reader import _VERSIONS_SQL

    for absent in ("as_of_source", "readiness_json", "sources_json", "checksums_json", "tool_version"):
        assert absent not in _VERSIONS_SQL, f"запрос всё ещё читает несуществующую колонку {absent}"
    for present in ("loaded_at", "loaded_by", "source_diagnostics", "checksum_qty_pcs",
                    "checksum_mass_fine_g"):
        assert present in _VERSIONS_SQL


# --- доставка счётчиков во все адресаты ----------------------------------------------------------


def meta_with_counters() -> Any:
    base = meta_for("summary")
    return type(base)(**{**base.__dict__, "empty_group_rows": 29, "period_from_plan_rows": 3})


def test_counters_reach_the_local_meta_json(tmp_path: Path) -> None:
    store = LocalCaptureStore(tmp_path)
    store.save(meta_with_counters(), [summary_row(period=date(2026, 5, 1))])
    data = json.loads(next(tmp_path.glob("*/meta.json")).read_text(encoding="utf-8"))
    assert data["empty_group_rows"] == 29
    assert data["period_from_plan_rows"] == 3


def test_counters_survive_the_local_round_trip(tmp_path: Path) -> None:
    store = LocalCaptureStore(tmp_path)
    store.save(meta_with_counters(), [summary_row(period=date(2026, 5, 1))])
    restored = store.latest("summary")
    assert restored is not None
    assert (restored.empty_group_rows, restored.period_from_plan_rows) == (29, 3)


def test_counters_reach_the_publish_payload() -> None:
    diagnostics_part = meta_payload(meta_with_counters())["source_diagnostics"]
    assert diagnostics_part["empty_group_rows"] == 29  # type: ignore[index]
    assert diagnostics_part["period_from_plan_rows"] == 3  # type: ignore[index]


def test_counters_reach_the_cli_output() -> None:
    """Счётчики доезжают до вывода команды — проверяется САМ вывод, а не текст `cli.py`.

    Прежняя редакция искала подстроки `'"empty_group_rows": meta.empty_group_rows,'` в исходнике
    команды: `capture_cmd` требует живой BI, и построить её вывод в юнит-тесте было нечем. По
    содержанию новая проверка сильнее: подстрока падала от переименования переменной и НЕ падала от
    подстановки нуля вместо счётчика.

    Ось «команда печатает паспорт» этой заменой НЕ покрывается и закрыта отдельно —
    `tests/unit/test_publish_wiring.py::test_capture_command_prints_the_passport`. Называть замену
    просто «усилением» было бы заявлением шире факта (найдено гейтом `review` окна 105, круг 1).
    """
    from src.capture.service import capture_passport

    meta = meta_for("summary")
    passport = capture_passport(meta, published=None)
    assert passport["empty_group_rows"] == meta.empty_group_rows
    assert passport["period_from_plan_rows"] == meta.period_from_plan_rows
    assert passport["unresolved_period_rows"] == meta.unresolved_period_rows


# --- предупреждение о сентинеле (T094) ----------------------------------------------------------


def test_sentinel_warning_counts_by_the_sentinel_not_by_emptiness() -> None:
    """Прежнее условие `not r.analytic_group_code` стало тождественно ложным от введения `'00000'`.

    Мутация, откатывающая его обратно, выживала — предупреждение умерло бы молча.
    """
    tree = ast.parse(_REPO_PATH("src/capture/service.py").read_text(encoding="utf-8"))
    func = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "build_capture"
    )
    dumped = ast.dump(func)
    assert "EMPTY_GROUP_CODE" in dumped, "предупреждение больше не опирается на сентинел"
    assert EMPTY_GROUP_CODE == "00000"

    source = _REPO_PATH("src/capture/service.py").read_text(encoding="utf-8")
    assert "ungrouped = folded.empty_group_rows" in source, (
        "предупреждение считает число заново вместо готового из fold — одно правило в двух местах"
    )
    assert "sum(1 for r in rows if not r.analytic_group_code)" not in source, (
        "вернулось мёртвое условие: с сентинелом '00000' оно всегда даёт 0"
    )


def test_unresolved_group_reference_gets_its_own_warning() -> None:
    """Проводка: `build_capture` обязан ЗВАТЬ счётчик и предупреждать по нему.

    Само поведение счётчика проверяется числами ниже; здесь — только то, что он подключён. Иначе
    корректная функция лежала бы мёртвой, и сигнал «справочник BI не досинхронизирован» не появился бы.
    """
    source = _REPO_PATH("src/capture/service.py").read_text(encoding="utf-8")
    assert "unresolved_group_refs(" in source, "чистый счётчик не вызывается из build_capture"
    tree = ast.parse(source)
    func = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "build_capture"
    )
    called = [
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "unresolved_group_refs"
    ]
    assert called, "unresolved_group_refs не вызывается внутри build_capture"
    warnings = [
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "warning"
        and "unresolved_refs" in ast.dump(node)
    ]
    assert warnings, "неразрешённые ссылки не логируются отдельным предупреждением"


def test_unresolved_group_refs_counts_only_genuinely_unresolved() -> None:
    """«Ссылка есть, но не резолвится в BI» ≠ «ссылки нет» — лечатся по-разному.

    Мутации «пустая ссылка 1С считается разрывом синхронизации» и «счётчик занулён» проходили зелёными,
    пока проверка смотрела текст исходника, а не числа: счёт жил выражением внутри `build_capture`.
    Теперь это чистая функция — и проверяется числами.
    """
    from src.capture.analytic_groups import AnalyticGroup, unresolved_group_refs
    from src.capture.model import EMPTY_REF

    known = b"\x02" * 16
    unknown = b"\x09" * 16
    groups = {known: AnalyticGroup(code="00002", name="Массовка")}

    class Row:
        def __init__(self, ref: bytes | None) -> None:
            self.analytic_group_ref = ref

    # Разрешённая ссылка, отсутствующая и пустая — не считаются.
    assert unresolved_group_refs([Row(known)], groups) == 0
    assert unresolved_group_refs([Row(None)], groups) == 0
    assert unresolved_group_refs([Row(EMPTY_REF)], groups) == 0, (
        "пустая ссылка 1С — это «ссылки нет», а не разрыв синхронизации справочника"
    )

    # Неразрешённая — считается, и счёт идёт по строкам.
    assert unresolved_group_refs([Row(unknown)], groups) == 1
    assert unresolved_group_refs([Row(unknown), Row(unknown), Row(known)], groups) == 2

    # Смешанный набор: только настоящие неразрешённые.
    mixed = [Row(known), Row(None), Row(EMPTY_REF), Row(unknown)]
    assert unresolved_group_refs(mixed, groups) == 1
