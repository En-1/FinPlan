"""Коды аналитических групп: чтение из BI и проверка против `dict_analytic_group` (FR-017).

`analytic_group_code` берётся из BI (`Справочники.АналитическиеГруппы.Код`) и служит ключом соединения
с `dict_analytic_group` соседнего контура. Замер 2026-08-14: 10 из 10 кодов и наименований совпадают
побитово, все активны (`research.md` §5).

**Проверка вводится не из-за расхождения, а из-за времени его обнаружения.** Новая группа появляется в
BI раньше, чем в справочнике фин-плана; без проверки захват молча принял бы код, который не с чем
соединить, и это выяснилось бы через неделю — при записи оперативного плана, когда разбираться уже
дороже. Поэтому незнакомый код **фиксируется в метаданных версии и в журнале**, но захват не роняет
(изменено 2026-08-18 по реализации сервиса — см. `unresolved_group_codes`).

У `Справочники.АналитическиеГруппы` **нет колонки `AdmDeleted`** (замер по `INFORMATION_SCHEMA`,
2026-08-14) — фильтр мягкого удаления здесь не ставится сознательно, а не по забывчивости: он упал бы
с `Invalid column name`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pyodbc

from src.capture.model import EMPTY_GROUP_CODE
from src.db.connection import fetch_all
from src.models.errors import CaptureInvalidError

logger = logging.getLogger("finplan")

_BATCH = 1000

_BI_GROUPS_SQL = (
    "SELECT Ссылка AS ref, Код AS code, Наименование AS name "
    "FROM bigsoft5_bi_storage.dbo.[Справочники.АналитическиеГруппы] WHERE Ссылка IN ({ph})"
)

_REGISTER_GROUPS_SQL = "SELECT code, name, is_active FROM app_fin_plan_db.dbo.dict_analytic_group"


@dataclass(frozen=True)
class AnalyticGroup:
    """Аналитическая группа в терминах BI."""

    code: str
    name: str


class UnknownAnalyticGroupError(CaptureInvalidError):
    """Оставлена для случая, когда незнакомый код обязан ронять прогон.

    Захват её больше не поднимает (см. `unresolved_group_codes`): решение о том, что делать с
    незнакомым кодом, принадлежит стороне, которая владеет справочником. Класс сохранён, потому что на
    этапе 3 запись выхода обязана сопоставить группу с `dict_analytic_group`, и там неразрешимый код —
    именно отказ, а не предупреждение: сопоставлять будет нечем.
    """


def load_bi_groups(conn: pyodbc.Connection, refs: set[bytes]) -> dict[bytes, AnalyticGroup]:
    """Ссылка группы → её код и наименование (батчами, как остальные лукапы контекста)."""
    clean = [r for r in refs if r]
    result: dict[bytes, AnalyticGroup] = {}
    for i in range(0, len(clean), _BATCH):
        chunk = clean[i : i + _BATCH]
        ph = ", ".join("?" for _ in chunk)
        for row in fetch_all(conn, _BI_GROUPS_SQL.format(ph=ph), tuple(chunk)):
            if row.code is None:
                continue
            result[bytes(row.ref)] = AnalyticGroup(
                code=str(row.code).strip(), name=(row.name or "").strip()
            )
    logger.info("Аналитические группы из BI: %d из %d ссылок", len(result), len(clean))
    return result


def load_register_groups(conn: pyodbc.Connection) -> dict[str, tuple[str, bool]]:
    """Код → (наименование, активность) из `dict_analytic_group` (read-only)."""
    return {
        str(row.code).strip(): ((row.name or "").strip(), bool(row.is_active))
        for row in fetch_all(conn, _REGISTER_GROUPS_SQL)
    }


def unresolved_group_refs(
    rows: list[object], groups: dict[bytes, AnalyticGroup]
) -> int:
    """Сколько строк несут ссылку группы, которую **не удалось разрешить** в BI.

    Отдельный счёт от «ссылки нет вовсе», и это не педантизм: случаи лечатся по-разному. «Ссылки нет» —
    у номенклатуры не заполнена номенклатурная группа, правится мастер-данными в 1С. «Ссылка есть, но не
    резолвится» — разрыв синхронизации справочника в BI. В данных они неотличимы (оба дают сентинел), а
    из проверки незнакомых кодов сентинел исключён, поэтому без отдельного счётчика второй случай
    исчезает без следа.

    Пустая ссылка 1С (`0x00…00`) считается «ссылки нет» наравне с `None`: объявлять её разрывом
    синхронизации значило бы ровно то смешение, которое счётчик обязан различать.

    Чистая функция, а не выражение внутри `build_capture`: поведение так проверяется числами, а не
    текстом исходника (найдено гейтом `verifier` — мутации «пустая ссылка = разрыв» и «счётчик занулён»
    проходили зелёными).
    """
    from src.capture.model import EMPTY_REF

    total = 0
    for row in rows:
        ref = getattr(row, "analytic_group_ref", None)
        if not ref:
            continue
        as_bytes = bytes(ref)
        if as_bytes == EMPTY_REF or as_bytes in groups:
            continue
        total += 1
    return total


def unresolved_group_codes(
    used_codes: set[str], register_groups: dict[str, tuple[str, bool]]
) -> dict[str, str]:
    """Коды выборки, которые не разрешаются справочником фин-плана — **предупреждение**, не отказ.

    ## Почему больше не отказ (изменено на этапе публикации, 2026-08-18)

    Раньше незнакомый код ронял захват — на том основании, что расхождение лучше обнаружить сразу.
    Реализация сервиса решила иначе: `capture/load` **принимает** незнакомые коды и возвращает их
    списком в ответе, складывая в `capture_batch.unknown_group_codes`. И это правильнее нашего
    прежнего правила: `dict_analytic_group` — **зеркало**, которое обновляет соседний контур, а данные
    BI от его отставания не становятся неверными. Отказ наказывал бы корректный захват за несвежесть
    чужого справочника — и ровно в тот день, когда предприятие завело новую группу, то есть когда
    данные нужны больше всего.

    Проверка остаётся у нас, потому что узнать о разрыве всё равно нужно **до** записи выхода: там
    сопоставление обязательно, и там незнакомый код — уже отказ (`UnknownAnalyticGroupError`). Поэтому
    результат не только логируется, но и уезжает в метаданные версии: предупреждение, которое живёт
    лишь в логе прогона, к моменту записи плана прочитать будет негде.

    Возвращаются **конкретные** коды: «есть незнакомые группы» не позволяет ни оценить масштаб, ни
    завести их в справочнике, а именно это и требуется сделать в ответ.

    Различие `missing` / `inactive` сохранено намеренно (прежний текст отказа его различал, и при
    переходе на предупреждение оно чуть не потерялось — найдено на code-review): действия разные.
    `missing` — код нужно **завести** в `dict_analytic_group`; `inactive` — он уже есть, но его нужно
    **активировать**. Слитый список заставлял бы выяснять это заново по каждому коду.
    """
    verdicts: dict[str, str] = {}
    for code in sorted(used_codes):
        if not code or code == EMPTY_GROUP_CODE:
            # Пустой код и сентинел `'00000'` — «группа не определена в источнике», а не незнакомая
            # группа: заводить в справочнике нечего.
            #
            # Для сентинела это **обязательное условие** контракта §4.4, а не удобство: он наш по
            # построению, и попав в список, он оказался бы там в КАЖДОМ захвате — и утопил бы
            # единственный сигнал, ради которого список существует, «в BI появилась новая группа».
            #
            # Фильтр стоит ЗДЕСЬ, в самой проверке, а не у вызывающего: на вызывающей стороне его
            # удаление не заметил бы никто (найдено на code-review), да и «исключается из проверки» —
            # свойство проверки, а не того, кто её звал.
            continue
        if code not in register_groups:
            verdicts[code] = "missing"
        elif not register_groups[code][1]:
            verdicts[code] = "inactive"
    return verdicts
