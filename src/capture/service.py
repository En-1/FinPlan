"""Оркестрация захвата: готовность → `as_of` → чтение → свёртка → валидация → версия (FR-001…FR-022).

Порядок шагов не декоративен, каждый следующий опирается на предыдущий:

1. **Готовность BI** — три проверки. Не прошла любая → версия не создаётся, предыдущая цела.
2. **`as_of`** вычисляется **один раз** и дальше не пересчитывается: это свойство версии, а не
   параметр запроса (FR-003).
3. **Чтение** — тот же `build_tab`, что у отчёта, с отсечкой по оси создания.
4. **Свёртка** в нужную гранулярность теми же функциями, что и отчёт.
5. **Валидация** инвариантов и разрешимости кодов групп.
6. **Сохранение** — атомарное; версия становится видимой одним переименованием.

Неудача на любом шаге означает отсутствие новой версии, а не «частичную» (FR-020, FR-021):
потребитель продолжает работать на захвате предыдущего дня, а отчёт обязан объявить его `as_of`.
"""

from __future__ import annotations

import getpass
import logging
from dataclasses import dataclass
from datetime import date, datetime

import pyodbc

from src.capture.analytic_groups import (
    load_bi_groups,
    unresolved_group_codes,
    unresolved_group_refs,
)
from src.capture.fingerprint import checksums, fingerprint
from src.capture.balances_grain import fold_balances
from src.capture.sales_grain import fold_sales
from src.capture.grains import fold
from src.capture.model import (
    BALANCES_SOURCES,
    SALES_SOURCES,
    CAPTURE_SOURCES,
    EMPTY_GROUP_CODE,
    UNRESOLVED_PERIOD,
    CaptureMeta,
    CaptureRow,
    Grain,
    ReadinessVerdict,
    SourceStamp,
)
from src.capture.readiness import (
    propagation_lag_report,
    propagation_result,
    stability_probe,
    threshold_result,
    timeliness_result,
    verdict,
)
from src.capture.store import CaptureStore
from src.capture.validate import CaptureValidationError, assert_valid, check_balances_rows, check_sales_rows
from src.config.settings import AsOfThresholds, CaptureProbeSettings
from src.config.source_registry import REGISTRY, SourceTable
from src.capture.readiness_bundle import bundle_period_guard, load_bundle
from src.models.errors import CaptureNotReadyError
from src.db.freshness import (
    decide_as_of,
    propagation_check,
    propagation_timeliness,
    server_now,
    snapshot,
)
from src.models.freshness import AsOfDecision, SourceFreshness
from src.extract.sources.goods_balances_src import GoodsBalanceRow, adm_deleted_counts
from src.extract.sources.sales_src import (
    SalesRow,
    sales_adm_counts,
    sales_future_cut_rows,
)
from src.models.tab_row import TabRow
from src.transform.context import load_context

logger = logging.getLogger("finplan")

#: Версия расчёта в метаданных: отличает «данные другие» от «код другой» при сравнении версий.
TOOL_VERSION = "2.5.0"

#: Блок `#таб` → источник захвата. Источники вне этого отображения (`Коррект`) в захват не
#: попадают: он исключён контрактом §4.3, а не «не успел попасть». `ЗаяФакт` включён окном 151
#: (контракт §4.3); его таблицы те же, что у заявочных соседей, — B4 читает `Документы.Заявка`
#: с товарной частью «как есть» (`requests_src.fetch_zaya_fakt`, статус «Утверждён»).
_SOURCE_TABLES: dict[str, tuple[str, ...]] = {
    "ФактПлан": ("Документы.План", "Документы.План.Товары"),
    "ФактБрак": ("Документы.План", "Документы.План.Товары"),
    "ЗаяУтв": (
        "Документы.Заявка",
        "Документы.Заявка.Товары",
        "Документы.КорректировкаЗаявки.Товары",
        "Документы.РезервированиеТоваровСоСклада.Товары",
    ),
    "ЗаяФакт": ("Документы.Заявка", "Документы.Заявка.Товары"),
    "ЗаяНеСогл": ("Документы.Заявка", "Документы.Заявка.Товары"),
    "Остатки": (
        "РегистрыНакопления.ОстаткиЗаявок.Итоги",
        "РегистрыНакопления.РезервированиеТоваровСоСклада",
        "РегистрыНакопления.РазмещениеВПланы.Обороты",
    ),
    "ОстаткиНепр": (
        "РегистрыНакопления.ОстаткиЗаявок.Итоги",
        "РегистрыНакопления.РезервированиеТоваровСоСклада",
        "РегистрыНакопления.РазмещениеВПланы.Обороты",
    ),
    "ОстатокПланов": (
        "РегистрыНакопления.РазмещениеВПланы.Обороты",
        "РегистрыНакопления.ОстаткиПланов.Итоги",
    ),
    # --- grain `balances` (фича 007, контракт §4.6): таблицы домена товарных остатков ---
    "Ост": (
        "РегистрыНакопления.ТоварыНаСкладах2.Итоги",
        "РегистрыНакопления.РезервированиеТоваровСоСклада",
        "Документы.УстановкаМестаХраненияСерийНоменклатуры",
        "Документы.УстановкаМестаХраненияСерийНоменклатуры.Товары",
    ),
    "Пути": (
        "РегистрыНакопления.ТоварыВПути.Итоги",
        "РегистрыНакопления.РезервированиеТоваровСоСклада",
        "РегистрыНакопления.Продажи",
        "Документы.РеализацияТоваровУслуг",
        "Документы.РеализацияТоваровУслуг.Товары",
        "Документы.УстановкаМестаХраненияСерийНоменклатуры",
        "Документы.УстановкаМестаХраненияСерийНоменклатуры.Товары",
    ),
    # --- grain `sales` (фича 008, контракт §4.7): таблицы домена факта продаж. Полиморфные
    # шапки (Реализация/Возврат/Корректировка/ОРП) + ДР-переопределитель Подразделения. ---
    "Продажи": (
        "РегистрыНакопления.Продажи",
        "Документы.РеализацияТоваровУслуг",
        "Документы.РеализацияТоваровУслуг.ДополнительныеРеквизиты",
        "Документы.ВозвратТоваровОтПокупателя",
        "Документы.КорректировкаРеализации",
        "Документы.ОтчетОРозничныхПродажах",
    ),
    "Резерв": (
        "РегистрыНакопления.ТоварыНаСкладах2.Итоги",
        "РегистрыНакопления.РезервированиеТоваровСоСклада",
        "Документы.Заявка",
        "Справочники.ДоговорыКонтрагентов",
    ),
}

#: Состав источников версии ПО GRAIN: ЗЗ-домен — восемь (контракт §4.3, окно 151), balances — три (§4.6).
#: Без фильтра штампы balances-таблиц попали бы в метаданные существующих grain (и наоборот) —
#: это меняло бы payload существующих версий, что фича 007 запрещает.
_GRAIN_SOURCES: dict[str, tuple[str, ...]] = {
    "summary": tuple(k for k in _SOURCE_TABLES if k in CAPTURE_SOURCES),
    "detail": tuple(k for k in _SOURCE_TABLES if k in CAPTURE_SOURCES),
    "balances": BALANCES_SOURCES,
    "sales": SALES_SOURCES,
}


class CaptureRejected(CaptureNotReadyError):
    """Захват не состоялся: готовность BI не подтверждена. Предыдущая версия остаётся действующей."""

    def __init__(self, readiness: ReadinessVerdict) -> None:
        self.readiness = readiness
        super().__init__(
            "готовность BI не подтверждена:\n"
            + "\n".join(f"  - {c.name}: {c.detail}" for c in readiness.failures)
        )


@dataclass(frozen=True)
class CaptureResult:
    """Итог захвата: метаданные версии и её строки."""

    meta: CaptureMeta
    rows: list[CaptureRow]


def _source_stamps(
    decision: AsOfDecision,
    freshness: tuple[SourceFreshness, ...],
    thresholds: AsOfThresholds,
    grain: Grain = "detail",
) -> tuple[SourceStamp, ...]:
    """Паспорт источников ВЕРСИИ: класс, свежесть, остаточный разрыв, отсекался ли.

    `grain` задаёт состав (восемь источников ЗЗ-домена либо три balances, §4.3/§4.6); по
    умолчанию — `detail` (те же восемь), поэтому существующие вызовы не меняются.
    """
    by_table: dict[str, SourceFreshness] = {f.table: f for f in freshness}
    registry: dict[str, SourceTable] = {t.name: t for t in REGISTRY}
    stamps: list[SourceStamp] = []
    for source_code in _GRAIN_SOURCES[grain]:
        tables = _SOURCE_TABLES[source_code]
        # Свежесть источника определяет САМАЯ ОТСТАЮЩАЯ из его таблиц: источник не свежее своего
        # самого старого входа, и брать максимум значило бы объявить свежесть, которой нет.
        vintages = [
            v for t in tables if t in by_table for v in (by_table[t].vintage,) if v is not None
        ]
        vintage = min(vintages) if vintages else None
        gap = (
            int((decision.as_of - vintage).total_seconds())
            if decision.as_of and vintage and decision.as_of > vintage
            else 0
        )
        modes = {registry[t].load_mode for t in tables if t in registry}
        cutoff = any(registry[t].cutoff for t in tables if t in registry)
        stamps.append(
            SourceStamp(
                source_code=source_code,
                tables=tables,
                load_class="+".join(sorted(modes)),
                vintage=vintage,
                residual_gap_seconds=gap,
                cutoff_applied=cutoff,
                threshold_seconds=int(thresholds.error_hours * 3600),
            )
        )
    return tuple(stamps)


def resolve_readiness(
    conn: pyodbc.Connection,
    probe_settings: CaptureProbeSettings,
    thresholds: AsOfThresholds,
    bundle_path: str | None = None,
    period_end: date | None = None,
) -> tuple[ReadinessVerdict, AsOfDecision, tuple[SourceFreshness, ...]]:
    """Готовность зерна: готовый вердикт поезда из бандла (М2) или собственные пробы.

    Единственная копия ветвления для трёх команд захвата. Бандл не перепроверяет свежесть (решение
    владельца 8.12 20:45): поезд уже доказал завершённость, срез фиксирован его `as_of`. FAILED-вердикт
    НЕ поднимается здесь — блокировку выполняет команда (существующий код: исключение готовности,
    код 17). `period_end` — гейт FR-019: бандл не принимается вслепую против чужого `--date3`
    (поезд считал вердикт для своего периода); у зерён без периода (`balances`/`sales`) — None.
    """
    if bundle_path is None:
        return check_readiness(conn, probe_settings, thresholds, period_end=period_end)
    readiness, decision = load_bundle(bundle_path)
    # Период-гейт FR-019 — единственная живая копия (readiness_bundle.bundle_period_guard): чужой
    # момент не принимается вслепую против запрашиваемого периода.
    bundle_period_guard(decision, period_end)
    return readiness, decision, decision.freshness


def check_readiness(
    conn: pyodbc.Connection,
    probe_settings: CaptureProbeSettings,
    thresholds: AsOfThresholds,
    period_end: object = None,
) -> tuple[ReadinessVerdict, AsOfDecision, tuple[SourceFreshness, ...]]:
    """Три проверки завершённости и решение о моменте данных.

    Свежесть снимается **после** пробы стабильности: считать `as_of` по данным, собранным до
    окончания батча, значило бы объявить момент, которого источники ещё не достигли.
    """
    # Проба стабильности меряет только as_of-ядро (`non_rollbackable_tables`, окно 138): инкрементальные
    # документы пишутся днём постоянно, но их метки ПОСЛЕ as_of режутся cutoff'ом и срез не меняют.
    stability = stability_probe(conn, probe_settings)
    freshness = snapshot(conn)
    decision = decide_as_of(freshness, "strict", thresholds, period_end=period_end)  # type: ignore[arg-type]
    # Две пробы доезда, и они НЕ взаимозаменяемы (решение по кругу 1 окна 106):
    #   * живость — блокирует, население «передний край загрузки», предикат «строка жива»;
    #   * своевременность — раскрывает, население «старше периода батча», предикат «существовала».
    # Свести их в одну значило бы вернуть ложный отказ на здоровых данных (резерв 0/20).
    propagation = propagation_result(propagation_check(conn, decision.as_of))
    timeliness = timeliness_result(propagation_timeliness(conn, decision.as_of))
    thresholds_check = threshold_result(decision, thresholds)
    return (
        verdict(stability, propagation, thresholds_check, server_now(conn), timeliness=timeliness),
        decision,
        freshness,
    )


def build_capture(
    conn: pyodbc.Connection,
    register_groups: dict[str, tuple[str, bool]],
    tab: list[TabRow],
    grain: Grain,
    decision: AsOfDecision,
    freshness: tuple[SourceFreshness, ...],
    thresholds: AsOfThresholds,
    readiness: ReadinessVerdict,
    applied_as_of: datetime | None,
) -> CaptureResult:
    """Собрать версию захвата из уже прочитанного `#таб` и проверить её инварианты.

    `register_groups` передаётся значением, а не соединением: справочник читается один раз вызывающим
    кодом (`load_register_groups`), а сборка остаётся чистой относительно второй БД. Это и разделяет
    ответственность, и позволяет проверить сборку на живой BI, когда доступа к регистру ещё нет.
    """
    if decision.as_of is None:
        raise CaptureRejected(readiness)

    ctx = load_context(conn, tab, applied_as_of)
    group_refs = {r.analytic_group_ref for r in tab if r.analytic_group_ref}
    groups = load_bi_groups(conn, group_refs)

    folded = fold(tab, ctx, groups, grain)
    rows = folded.rows
    # Сентинел `'00000'` и пустой код отсеивает сама проверка (`unresolved_group_codes`,
    # контракт §4.4) — здесь передаётся всё население кодов, без предварительной фильтрации: держать
    # одно правило в двух местах значит получить два места, где его можно забыть.
    used_codes = {c for c in (r.analytic_group_code for r in rows) if c is not None}
    unknown_codes = unresolved_group_codes(used_codes, register_groups)
    if unknown_codes:
        logger.warning(
            "Коды аналитических групп не разрешаются dict_analytic_group: %s. Захват принят — "
            "справочник соседнего контура зеркало, и его отставание не делает данные BI неверными; "
            "коды сохранены в метаданных версии и должны быть заведены до записи оперативного плана",
            ", ".join(f"{code} ({verdict})" for code, verdict in unknown_codes.items()),
        )
    # Штуки есть, а массы нет — признак неразрешённого атрибута номенклатуры: после перевода лукапов на
    # `LEFT JOIN` (конституция 1.4.0) такая строка больше не исчезает, и её масса приходит `NULL`, а в
    # `#таб` подставляется ноль. Молчать об этом нельзя: сумма штук сойдётся, а масса — нет, и в отчёте
    # это выглядело бы как расчётная ошибка (принцип I). Замер на первом живом захвате: 0 строк.
    massless = [r for r in rows if r.qty_pcs > 0 and r.mass_g == 0]
    if massless:
        by_source: dict[str, int] = {}
        for row in massless:
            by_source[row.source_code] = by_source.get(row.source_code, 0) + 1
        logger.warning(
            "Строк со штуками, но без массы: %d из %d (%s) — вероятно, не разрешился атрибут "
            "номенклатуры; масса подставлена нулём",
            len(massless), len(rows),
            ", ".join(f"{k}={v}" for k, v in sorted(by_source.items())),
        )

    # Считаем по СЕНТИНЕЛУ, а не по пустой строке: с 2026-08-18 код отсутствующей группы — `'00000'`
    # (контракт §4.4), и прежнее условие `not r.analytic_group_code` стало тождественно ложным, то есть
    # предупреждение молча умерло бы вместе с введением сентинела.
    # «Ссылка группы есть, но не разрешилась в BI» — ОТДЕЛЬНЫЙ сигнал, а не часть `empty_group_rows`:
    # лечится он синхронизацией BI, а не мастер-данными в 1С. Счёт — по строкам `#таб` ДО фильтров
    # свёртки, это сказано в сообщении, чтобы число не сравнивали с `row_count`.
    unresolved_refs = unresolved_group_refs(tab, groups)
    if unresolved_refs:
        logger.warning(
            "Ссылок аналитических групп, не разрешённых в BI: %d строк #таб (до фильтров свёртки) — "
            "это разрыв синхронизации справочника, а не отсутствие группы в номенклатуре; такие строки "
            "получили сентинел '%s' и в unknown_group_codes не попадут",
            unresolved_refs, EMPTY_GROUP_CODE,
        )

    # Берём уже посчитанное `fold`, а не считаем второй раз: одно правило в двух местах — это два
    # места, где его можно забыть (тот же довод, что и у исключения сентинела внутри проверки).
    ungrouped = folded.empty_group_rows
    if ungrouped:
        logger.warning(
            "Строк с сентинелом группы '%s': %d из %d — на этапе 3 их не с чем сопоставить в выходе; "
            "число уехало в метаданные версии (empty_group_rows)",
            EMPTY_GROUP_CODE, ungrouped, len(rows),
        )

    # Сентинел периода — след дефекта мастер-данных 1С (контракт §4.1 «Четвёртый уровень»). В лог он
    # выводится по той же причине, что и сентинел группы: число уезжает в метаданные версии, но прогон
    # обязан назвать его вслух, иначе «пропусков нет» читается как «данные в порядке».
    unresolved_period = folded.unresolved_period_rows
    if unresolved_period:
        logger.warning(
            "Строк с сентинелом периода '%s': %d из %d — плановый период не разрешился ни одним "
            "уровнем правила §4.1, исходные даты нереальны (дефект мастер-данных 1С). Все такие строки "
            "имеют use_flag = 0 и в отчёт не идут; число уехало в метаданные версии "
            "(unresolved_period_rows)",
            UNRESOLVED_PERIOD, unresolved_period, len(rows),
        )

    # Окно 129, решение (б) триажа 128: часть сентинельных строк пришла с исходным use_flag = 1
    # (неутверждённая заявка B5, ветка «упак») — у них use_flag ПОГАШЕН, а не был нулём. Это уже
    # не только пометка качества данных, а решение о составе отчёта, и оно обязано быть названным
    # вслух, даже когда сентинельный сосед выше промолчал.
    zeroed = folded.period_unresolved_zeroed_rows
    if zeroed:
        logger.warning(
            "Строк с погашенным use_flag (исходно 1, период неразрешим — решение (б) триажа 128): "
            "%d из %d — сохранены в захвате с сентинелом '%s', из отчёта исключены; число уехало "
            "в метаданные версии (period_unresolved_zeroed_rows)",
            zeroed, len(rows), UNRESOLVED_PERIOD,
        )

    # А1 (окно 131): битая группа — доля fallback выбрана по `Номенклатура.ОсновнойМеталл`. Число
    # уехало в метаданные версии (metal_from_main_metal_rows), но прогон обязан назвать его вслух:
    # без этого рост золота в отчёте читался бы как данные, а не как смена конвенции.
    from_main_metal = folded.metal_from_main_metal_rows
    if from_main_metal:
        logger.warning(
            "Строк с битой группой (металл fallback из ОсновнойМеталл, А1 окна 131): "
            "%d из %d — до окна такие строки тотально считались золотым fallback 0,585; "
            "число уехало в метаданные версии (metal_from_main_metal_rows)",
            from_main_metal, len(rows),
        )

    sums = checksums(rows)
    assert_valid(
        rows,
        grain,
        checksums=sums,
        declared_as_of=decision.as_of,
        applied_as_of=applied_as_of,
    )

    meta = CaptureMeta(
        as_of=decision.as_of,
        grain=grain,
        as_of_source=decision.source,
        status="accepted",
        row_count=len(rows),
        fingerprint=fingerprint(rows, grain),
        sources=_source_stamps(decision, freshness, thresholds, grain),
        checksums=sums,
        readiness=readiness,
        created_at=server_now(conn),
        created_by=getpass.getuser(),
        tool_version=TOOL_VERSION,
        unknown_group_codes=unknown_codes,
        empty_group_rows=folded.empty_group_rows,
        period_from_plan_rows=folded.period_from_plan_rows,
        unresolved_period_rows=folded.unresolved_period_rows,
        period_unresolved_zeroed_rows=folded.period_unresolved_zeroed_rows,
        # А3 (окно 121): тот же список `massless`, что и в предупреждении выше, — одно правило в
        # одном месте. Счётчик наблюдаемости: payload не меняется, ноль остаётся нулём.
        zero_mass_rows=len(massless),
        # А1 (окно 131): битая группа — металл fallback из `ОсновнойМеталл`; берётся из уже
        # посчитанной свёртки, не вторым проходом (тот же довод, что у `empty_group_rows`).
        metal_from_main_metal_rows=folded.metal_from_main_metal_rows,
    )
    logger.info(
        "Захват собран: as_of=%s, grain=%s, строк=%d, отпечаток=%s",
        meta.as_of, meta.grain, meta.row_count, meta.fingerprint[:12],
    )
    return CaptureResult(meta=meta, rows=rows)


def build_balances_capture(
    conn: pyodbc.Connection,
    tab_goods: list[GoodsBalanceRow],
    decision: AsOfDecision,
    freshness: tuple[SourceFreshness, ...],
    thresholds: AsOfThresholds,
    readiness: ReadinessVerdict,
    applied_as_of: datetime | None,
) -> CaptureResult:
    """Собрать версию захвата grain `balances` из строк товарного домена (фича 007).

    Симметрично `build_capture`, но без механик ЗЗ-домена (каналы/группы/периоды/чистота — у
    balances-строк этих измерений нет, §4.6). Счётчики AdmDeleted-гигиены источников печатаются
    в лог прогоном (симметрия 133); `zero_mass_rows` — в метаданные версии (окно 121).
    """
    if decision.as_of is None:
        raise CaptureRejected(readiness)

    folded = fold_balances(tab_goods, decision.as_of.date())
    rows = folded.rows

    massless = [r for r in rows if r.qty_pcs > 0 and r.mass_g == 0]
    if massless:
        by_source: dict[str, int] = {}
        for row in massless:
            by_source[row.source_code] = by_source.get(row.source_code, 0) + 1
        logger.warning(
            "Товарные остатки: строк со штуками, но без массы: %d из %d (%s) — вес серии не "
            "заполнен в справочнике; масса подставлена нулём, число уехало в zero_mass_rows",
            len(massless), len(rows),
            ", ".join(f"{k}={v}" for k, v in sorted(by_source.items())),
        )
    adm = adm_deleted_counts(conn)
    adm_total = sum(adm.values())
    if adm_total:
        logger.info(
            "AdmDeleted-гигиена домена: отфильтровано %d строк — в payload их нет, число видимо "
            "здесь, а не растворено (симметрия 133)",
            adm_total,
        )

    sums = checksums(rows, "balances")  # окно 140: мера чистоты не объявлена (ТЗ §8.2)
    assert_valid(
        rows,
        "balances",
        checksums=sums,
        declared_as_of=decision.as_of,
        applied_as_of=applied_as_of,
    )
    # INV-B4 — перекрёстный пересчёт счётчика отдельной проверкой (вторая точка против
    # рассинхрона будущих правок проводки): assert_valid выше B4 не знает.
    b4 = check_balances_rows(rows, zero_mass_declared=len(massless))
    if b4:
        raise CaptureValidationError(
            "захват balances отклонён:\n" + "\n".join(f"  - {v}" for v in b4),
            tuple(b4),
        )

    meta = CaptureMeta(
        as_of=decision.as_of,
        grain="balances",
        as_of_source=decision.source,
        status="accepted",
        row_count=len(rows),
        fingerprint=fingerprint(rows, "balances"),
        sources=_source_stamps(decision, freshness, thresholds, "balances"),
        checksums=sums,
        readiness=readiness,
        created_at=server_now(conn),
        created_by=getpass.getuser(),
        tool_version=TOOL_VERSION,
        zero_mass_rows=len(massless),
        negative_qty_rows=folded.negative_qty_rows,
        zero_qty_rows=folded.zero_qty_rows,
    )
    logger.info(
        "Захват собран: as_of=%s, grain=balances, строк=%d, отпечаток=%s",
        meta.as_of, meta.row_count, meta.fingerprint[:12],
    )
    return CaptureResult(meta=meta, rows=rows)

def build_sales_capture(
    conn: pyodbc.Connection,
    tab_sales: list[SalesRow],
    window: tuple[date, date],
    decision: AsOfDecision,
    freshness: tuple[SourceFreshness, ...],
    thresholds: AsOfThresholds,
    readiness: ReadinessVerdict,
    applied_as_of: datetime | None,
) -> CaptureResult:
    """Собрать версию захвата grain `sales` из строк домена продаж (фича 008, §4.7).

    Симметрично `build_balances_capture`, но зерно — запрос продаж: `period` несёт бакет
    месяца факта (не `as_of`). AdmDeleted-гигиена и отсечённое окно будущих дат — счётчиками
    в метаданные (наблюдаемость, симметрия 133); NULL-руб — INV-S4 перекрёстным пересчётом
    (та же вторая точка против рассинхрона проводки, что INV-B4 у balances).
    """
    if decision.as_of is None:
        raise CaptureRejected(readiness)

    per_from, per_to = window
    folded = fold_sales(tab_sales)
    rows = folded.rows

    if folded.null_rub_rows:
        logger.warning(
            "Факт продаж: строк захвата с NULL-СтоимостьРуб: %d из %d — нераспознанный вид "
            "регистратора (мера не объявлена для строки, НЕ ноль); число в null_rub_rows",
            folded.null_rub_rows, len(rows),
        )
    if folded.unrecognized_registrar_rows:
        logger.warning(
            "Факт продаж: исходных строк ветки 1 с нераспознанным видом регистратора: %d "
            "(полиморфные джойны не нашли шапку; NULL-маска атрибутов)",
            folded.unrecognized_registrar_rows,
        )
    adm = sales_adm_counts(conn, per_from, per_to)
    adm_total = sum(adm.values())
    if adm_total:
        logger.info(
            "AdmDeleted-гигиена домена продаж: отфильтровано %d строк (%s) — в payload их нет, "
            "число видимо здесь, а не растворено (симметрия 133)",
            adm_total, ", ".join(f"{k}={v}" for k, v in sorted(adm.items())),
        )
    cut = sales_future_cut_rows(conn, per_to)
    if cut:
        logger.info(
            "Окно периода продаж: отсечено %d строк регистра с будущим Периодом (>= %s) — в "
            "payload их нет, число в future_period_cut_rows",
            cut, per_to,
        )

    sums = checksums(rows, "sales")
    assert_valid(
        rows,
        "sales",
        checksums=sums,
        declared_as_of=decision.as_of,
        applied_as_of=applied_as_of,
    )
    s4 = check_sales_rows(rows, null_rub_declared=folded.null_rub_rows)
    if s4:
        raise CaptureValidationError(
            "захват sales отклонён:\n" + "\n".join(f"  - {v}" for v in s4),
            tuple(s4),
        )

    meta = CaptureMeta(
        as_of=decision.as_of,
        grain="sales",
        as_of_source=decision.source,
        status="accepted",
        row_count=len(rows),
        fingerprint=fingerprint(rows, "sales"),
        sources=_source_stamps(decision, freshness, thresholds, "sales"),
        checksums=sums,
        readiness=readiness,
        created_at=server_now(conn),
        created_by=getpass.getuser(),
        tool_version=TOOL_VERSION,
        empty_group_rows=folded.empty_group_rows,
        null_rub_rows=folded.null_rub_rows,
        future_period_cut_rows=cut,
        unrecognized_registrar_rows=folded.unrecognized_registrar_rows,
        adm_deleted_rows=adm_total,
        period_from=per_from,
        period_to=per_to,
    )
    logger.info(
        "Захват собран: as_of=%s, grain=sales, строк=%d, отпечаток=%s",
        meta.as_of, meta.row_count, meta.fingerprint[:12],
    )
    return CaptureResult(meta=meta, rows=rows)


def capture_passport(meta: CaptureMeta, published: dict[str, object] | None) -> dict[str, object]:
    """Паспорт УСПЕШНОГО прогона — то, что печатает `capture` и читает планировщик.

    Вынесен из `cli.py` в окно 105 не ради красоты, а ради проверяемости: содержание паспорта — это
    и есть «что видно снаружи прогона», то есть предмет требования REQ-6. Пока он существовал только
    замыканием внутри команды, единственным способом проверить наличие сигнала был полный прогон к
    живой BI, — то есть наблюдаемость объявлялась, но не проверялась (ровно тот класс, который
    закрывало окно 103: объявление шире проверки).
    """
    return {
        "published": published,
        "capture_id": meta.capture_id,
        "as_of": meta.as_of.isoformat(),
        "as_of_source": meta.as_of_source,
        "grain": meta.grain,
        "status": meta.status,
        "row_count": meta.row_count,
        "fingerprint": meta.fingerprint,
        "readiness": meta.readiness.overall,
        "unresolved_group_codes": dict(meta.unknown_group_codes),
        "empty_group_rows": meta.empty_group_rows,
        "period_from_plan_rows": meta.period_from_plan_rows,
        "unresolved_period_rows": meta.unresolved_period_rows,
        "period_unresolved_zeroed_rows": meta.period_unresolved_zeroed_rows,
        "zero_mass_rows": meta.zero_mass_rows,
        "negative_qty_rows": meta.negative_qty_rows,
        "zero_qty_rows": meta.zero_qty_rows,
        "metal_from_main_metal_rows": meta.metal_from_main_metal_rows,
        "null_rub_rows": meta.null_rub_rows,
        "future_period_cut_rows": meta.future_period_cut_rows,
        "unrecognized_registrar_rows": meta.unrecognized_registrar_rows,
        "adm_deleted_rows": meta.adm_deleted_rows,
        "period_from": meta.period_from.isoformat() if meta.period_from else None,
        "period_to": meta.period_to.isoformat() if meta.period_to else None,
        "checksums": {
            source: {
                "row_count": c.row_count,
                "qty_pcs": str(c.sum_qty_pcs),
                "mass_g": str(c.sum_mass_g),
                # Окно 121: паспорт несёт чистоту. `null` — версия до сквозной проводимости
                # (мера не объявлена); ноль был бы ложным «посчитано в ноль».
                "mass_fine_g": str(c.sum_mass_fine_g) if c.mass_fine_declared else None,
                # Фича 008 (§4.7): руб-мера; null = не объявлена для grain без неё.
                "cost_rub": str(c.sum_rub) if c.sum_rub is not None else None,
            }
            for source, c in sorted(meta.checksums.items())
        },
        "residual_gaps_seconds": {s.source_code: s.residual_gap_seconds for s in meta.sources},
        # Отставание доезда движений — в паспорте УСПЕШНОГО прогона (окно 105, предмет 3).
        # До этого частичный лаг уходил только в `logger.warning` и в `facts` вердикта готовности,
        # то есть наружу прогона не выходил вовсе: `"readiness": "passed"` — одно слово, и
        # трёхсуточное отставание регистра размещений в нём неотличимо от полного доезда. Версию
        # лаг не отменяет (решение владельца 2026-08-25), поэтому это сигнал в результате, а не
        # отказ, и в ветвь отказа с кодом 18 он не переносится.
        # Срок берётся из facts самой пробы своевременности, а не из `meta.as_of`: просрочка мерится
        # от срока (решение по кругу 1, must_fix 2), и второго измерения того же срока быть не должно.
        "propagation_lag": propagation_lag_report(meta.readiness),
    }


def publish_local(store: CaptureStore, result: CaptureResult) -> CaptureMeta:
    """Сохранить версию в хранилище (локальное — до появления bulk-эндпоинта)."""
    return store.save(result.meta, result.rows)
