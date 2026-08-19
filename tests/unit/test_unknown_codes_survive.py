"""«Факт не потерян»: незнакомые коды групп доезжают до метаданных, журнала и тела публикации.

Заведено по находке гейта `verifier`: перевод незнакомого кода из отказа в предупреждение
(T057) держался **только кодом**. Мутации «не писать список в `meta.json`», «читать его всегда
пустым», «отправлять пустой список в `source_diagnostics`», «не проводить его в `CaptureMeta`» и «не
логировать предупреждение» проходили ЗЕЛЁНЫМИ — то есть предупреждение можно было потерять целиком, и
ни одна проверка бы не заметила.

Это важнее, чем кажется: отказ был громким и терялся заметно, а предупреждение тихое. Единственное, что
делает его пригодной заменой отказу, — гарантия, что оно доживёт до записи выхода (этап 3), где
неразрешимый код уже блокирует. Поэтому здесь закрыт каждый из трёх путей: метаданные версии, журнал
прогона и тело публикации.

Проводка внутри `build_capture` проверяется по исходнику: функция требует живого соединения (читает
контекст и справочник BI), и подставить его дешевле нельзя. Приём для проекта не новый — так же
устроены `tests/unit/test_channels.py:120` и `tests/unit/test_cutoff_gate.py`.
"""

from __future__ import annotations

import ast
import json
import pathlib
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from src.capture.model import CaptureMeta, Checksum
from src.capture.publisher import meta_payload
from src.capture.store import LocalCaptureStore
from tests.contract.test_publish_payload import meta_for, summary_row


#: Пути от корня репозитория, а не от текущего каталога: иначе тест зелёный только при
#: запуске pytest из корня (найдено на code-review).
_REPO = pathlib.Path(__file__).resolve().parents[2]


def _REPO_PATH(relative: str) -> pathlib.Path:
    return _REPO / relative

UNKNOWN = {"00098": "missing", "00099": "inactive"}


def meta_with_unknown(codes: dict[str, str] | None = None) -> CaptureMeta:
    base = meta_for("summary")
    return CaptureMeta(**{**base.__dict__, "unknown_group_codes": dict(codes or UNKNOWN)})


# --- путь 1: метаданные версии -----------------------------------------------------------------


def test_unknown_codes_are_written_to_meta_json(tmp_path: Path) -> None:
    """Красная на мутации «`store` не пишет `unknown_group_codes`»."""
    store = LocalCaptureStore(tmp_path)
    store.save(meta_with_unknown(), [summary_row()])
    data = json.loads(next(tmp_path.glob("*/meta.json")).read_text(encoding="utf-8"))
    assert data["unknown_group_codes"] == UNKNOWN


def test_unknown_codes_survive_the_round_trip(tmp_path: Path) -> None:
    """Красная на мутации «читать список всегда пустым».

    Прежняя фикстура round-trip задавала пустой список, поэтому «пусто → пусто» проходило и с
    выключенным чтением: проверка была неотличима от своего отсутствия.
    """
    store = LocalCaptureStore(tmp_path)
    store.save(meta_with_unknown(), [summary_row()])
    restored = store.latest("summary")
    assert restored is not None
    assert restored.unknown_group_codes == UNKNOWN


def test_a_version_without_unknown_codes_stays_empty(tmp_path: Path) -> None:
    """Обратная сторона: пустой список не превращается в непустой."""
    store = LocalCaptureStore(tmp_path)
    store.save(meta_for("summary"), [summary_row()])
    restored = store.latest("summary")
    assert restored is not None
    assert restored.unknown_group_codes == {}


def test_versions_written_before_the_field_existed_are_still_readable(tmp_path: Path) -> None:
    """Версии до 2026-08-18 поля не имеют — их чтение не должно падать."""
    store = LocalCaptureStore(tmp_path)
    store.save(meta_for("summary"), [summary_row()])
    meta_file = next(tmp_path.glob("*/meta.json"))
    data = json.loads(meta_file.read_text(encoding="utf-8"))
    del data["unknown_group_codes"]
    meta_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    restored = store.latest("summary")
    assert restored is not None
    assert restored.unknown_group_codes == {}


# --- путь 2: тело публикации --------------------------------------------------------------------


def test_unknown_codes_travel_in_the_publish_payload() -> None:
    """Красная на мутации «отправлять пустой список в `source_diagnostics`»."""
    diagnostics = meta_payload(meta_with_unknown())["source_diagnostics"]
    assert diagnostics["unresolved_group_codes"] == UNKNOWN  # type: ignore[index]


# --- путь 3: проводка и журнал в `build_capture` (по исходнику) ---------------------------------


def service_source() -> ast.FunctionDef:
    tree = ast.parse(_REPO_PATH("src/capture/service.py").read_text(encoding="utf-8"))
    return next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "build_capture"
    )


def test_build_capture_passes_the_found_codes_into_the_metadata() -> None:
    """Красная на мутации «`unknown_group_codes=()`» — проводка «найдено → в метаданные»."""
    func = service_source()
    call = next(
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "CaptureMeta"
    )
    keyword = next(
        (kw for kw in call.keywords if kw.arg == "unknown_group_codes"),
        None,
    )
    assert keyword is not None, "CaptureMeta собирается без unknown_group_codes"
    assert isinstance(keyword.value, ast.Name), (
        "в метаданные уходит литерал, а не найденные коды — предупреждение потеряно"
    )
    assert keyword.value.id == "unknown_codes"



def test_build_capture_warns_about_the_codes_in_the_run_log() -> None:
    """Красная на мутации «убрать `logger.warning`» — журнал прогона.

    Проверяется и то, что в сообщение подставляются САМИ коды: предупреждение «есть незнакомые
    группы» без перечня не позволяет их завести, а именно это и требуется в ответ.
    """
    func = service_source()
    warnings = [
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "warning"
    ]
    assert warnings, "build_capture не предупреждает ни о чём"
    mentions_codes = [
        call
        for call in warnings
        if "unknown_codes" in ast.dump(call) or "dict_analytic_group" in ast.dump(call)
    ]
    assert mentions_codes, "нет предупреждения, называющего незнакомые коды групп"


# --- INV-5 и INV-6: не были закрыты ничем (находка того же гейта) -------------------------------


def test_checksum_mismatch_is_still_rejected() -> None:
    """INV-5: метаданные и строки разъехались — публиковать нельзя, аудит по такой версии врал бы."""
    from src.capture.validate import check_checksums

    rows = [summary_row(qty_pcs=Decimal("10.000"), mass_g=Decimal("20.500"))]
    honest = {"ФактПлан": Checksum(row_count=1, sum_qty_pcs=Decimal("10.000"), sum_mass_g=Decimal("20.500"))}
    assert check_checksums(rows, honest) == []

    lying = {"ФактПлан": Checksum(row_count=1, sum_qty_pcs=Decimal("99.000"), sum_mass_g=Decimal("20.500"))}
    assert [v.code for v in check_checksums(rows, lying)] == ["INV-5"]

    missing_source = {"Остатки": Checksum(row_count=1, sum_qty_pcs=Decimal("10.000"), sum_mass_g=Decimal("20.500"))}
    assert "INV-5" in [v.code for v in check_checksums(rows, missing_source)]


def test_reference_of_wrong_length_is_still_rejected() -> None:
    """INV-6: ссылка не 16 байт — не ссылка 1С; такую строку нельзя соединить ни с чем."""
    from src.capture.validate import check_rows

    good = summary_row(request_ref=bytes.fromhex("11" * 16))
    assert [v.code for v in check_rows([good], "detail")] == []

    truncated = summary_row(request_ref=b"\x01\x02\x03")
    assert "INV-6" in [v.code for v in check_rows([truncated], "detail")]


def test_assert_valid_actually_applies_the_checksum_and_as_of_checks() -> None:
    """Композиция, а не только сами проверки: `assert_valid` обязан их **вызывать**.

    Отдельные тесты `check_checksums` / `check_as_of` проходят и тогда, когда из `assert_valid`
    выброшено само слагаемое, — мутации «`+ check_checksums(...)` → `+ []`» и то же для `check_as_of`
    выживали. Инвариант, который посчитан, но не применён, не является инвариантом.
    """
    from src.capture.validate import CaptureValidationError, assert_valid

    moment = datetime(2026, 8, 14, 9, 0, 42)
    rows = [summary_row(qty_pcs=Decimal("10.000"), mass_g=Decimal("20.500"))]
    honest = {
        "ФактПлан": Checksum(
            row_count=1, sum_qty_pcs=Decimal("10.000"), sum_mass_g=Decimal("20.500")
        )
    }
    # Опорная точка: на честных данных отказа нет — иначе проверки ниже ничего не значили бы.
    assert_valid(rows, "summary", honest, declared_as_of=moment, applied_as_of=moment)

    lying = {
        "ФактПлан": Checksum(
            row_count=1, sum_qty_pcs=Decimal("99.000"), sum_mass_g=Decimal("20.500")
        )
    }
    with pytest.raises(CaptureValidationError, match="INV-5"):
        assert_valid(rows, "summary", lying, declared_as_of=moment, applied_as_of=moment)

    with pytest.raises(CaptureValidationError, match="INV-7"):
        assert_valid(
            rows, "summary", honest, declared_as_of=moment, applied_as_of=datetime(2026, 8, 14, 9, 0, 43)
        )

    with pytest.raises(CaptureValidationError, match="INV-7"):
        assert_valid(rows, "summary", honest, declared_as_of=moment, applied_as_of=None)


def test_declared_as_of_must_match_the_applied_one() -> None:
    """INV-7 без БД: раньше он проверялся только интеграционным тестом, который скипается."""
    from src.capture.validate import check_as_of

    moment = datetime(2026, 8, 14, 9, 0, 42)
    assert check_as_of(moment, moment) == []
    assert [v.code for v in check_as_of(moment, datetime(2026, 8, 14, 9, 0, 43))] == ["INV-7"]
    assert [v.code for v in check_as_of(moment, None)] == ["INV-7"], (
        "захват без отсечки не описывает объявленный момент"
    )


# --- секреты не попадают в текстовое представление настроек ------------------------------------


def test_publisher_settings_do_not_print_the_credentials() -> None:
    """FR-025: любой `logger.exception` или traceback печатает `repr` — секрет туда попасть не должен."""
    from src.capture.publisher import PublisherSettings

    marker_password = "п" * 12
    marker_token = "т" * 12
    settings = PublisherSettings(
        base_url="https://service.invalid",
        user="кто-то",
        password=marker_password,
        token=marker_token,
    )
    text = repr(settings)
    assert marker_password not in text
    assert marker_token not in text
    assert "service.invalid" in text, "repr стал бесполезным — адрес сервиса нужен в диагностике"


def test_database_settings_do_not_print_the_password_either() -> None:
    """То же правило для подключения к БД — оно старше и тем же дефектом страдало.

    `MssqlConnectionSettings` уезжает в `get_connection` и попадает в traceback при любом сбое
    соединения, то есть ровно тем путём, ради которого секрет и держат вне `repr`. Правило T063
    применялось только к новому классу — найдено на code-review.
    """
    from src.config.settings import MssqlConnectionSettings

    marker = "б" * 12
    settings = MssqlConnectionSettings(host="srv", user="кто-то", database="db", password=marker)
    text = repr(settings)
    assert marker not in text
    assert "srv" in text, "repr стал бесполезным — хост нужен в диагностике"


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
