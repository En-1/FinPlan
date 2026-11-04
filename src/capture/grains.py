"""Свёртка `#таб` в строки захвата: сводная и детальная гранулярности (FR-009, FR-012).

## Почему это отдельная свёртка, а не переиспользование `AggRow`

Ключ агрегации отчёта (`src/transform/aggregate.py`) содержит `auto_placement`, `auto_reservation`,
`warehouse_sender_ref`, `pole3`, `actuality_month`, `ruchnik` — и **не содержит** `nomenclature_ref`,
без которого детальная гранулярность невозможна (контракт §4.2). Достроить номенклатуру из `AggRow`
нельзя: она уже свёрнута.

Суммы при этом совпадают: обе свёртки группируют **одно и то же население** (строки `#таб` с
`КоличествоШт > 0`), а группировка ассоциативна — разный набор ключей меняет число строк, но не суммы.
Именно на этом стоит приёмочное равенство SC-001.

## Что переиспользуется дословно

Фильтр `qty_pcs > 0`, `classify_channel`, `compute_birom` и правило `ВидДоговораД` берутся из тех же
функций, что и отчёт. Скопировать их сюда означало бы завести вторую реализацию одной логики — и
доказывать равенство отчёта и захвата пришлось бы для двух разных кодов, которые расходятся при первой
же правке одного из них.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from src.capture.analytic_groups import AnalyticGroup
from src.capture.model import (
    CAPTURE_SOURCES,
    EMPTY_GROUP_CODE,
    EMPTY_GROUP_NAME,
    UNRESOLVED_PERIOD,
    CaptureRow,
    Grain,
    as_ref,
)
from src.config import onec_conventions
from src.config.resolved_params import CONTRACT_TYPE_WITH_TOLLER
from src.models.tab_row import TabRow
from src.transform.aggregate import as_date, month_start
from src.transform.channel import classify_channel
from src.transform.context import TransformContext
from src.transform.fineness import fine_mass, resolve_row_fine_result, row_uses_main_metal
from src.transform.launch import compute_birom

logger = logging.getLogger("finplan")

#: Граница «нулевой даты» 1С живёт в ОДНОМ месте на два языка — `src/config/onec_conventions.py`.
#:
#: Здесь она НЕ связывается импортом имени (`from ... import MIN_REAL_YEAR`), а читается по имени
#: модуля. Разница принципиальная: связанное имя стало бы второй копией значения, и симметричная
#: мутация границы перестала бы затрагивать Python-правило и текст SQL одновременно — то есть
#: краснела бы по построению и гейтом быть перестала (конституция 1.6.0, принцип X; задача П1).


def is_real_date(value: date | datetime | None) -> bool:
    """Значение — настоящая дата, а не «нулевая» заглушка 1С."""
    as_day = as_date(value)
    return as_day is not None and as_day.year >= onec_conventions.MIN_REAL_YEAR


def real_month_start(value: date | datetime | None) -> date | None:
    """Начало месяца, если значение — настоящая дата; иначе `None`.

    Единая точка для всех уровней правила `period`: фильтр, стоящий только на одном из них, — ровно тот
    случай, когда одно правило получает два поведения. Ровно это и было дефектом первой редакции.
    """
    return month_start(as_date(value)) if is_real_date(value) else None


def resolve_period(
    row: TabRow, ctx: TransformContext
) -> tuple[date | None, bool]:
    """`period` строки захвата и признак «сработал третий уровень» (контракт §4.1).

    ```
    period = COALESCE( собственное выражение блока,
                       НачалоМесяца(Заявка.ДатаАктуальности),
                       НачалоМесяца(План.ДатаОкончанияОтгрузки) )
    ```

    **Правило закрывает пропуски, а не переводит блоки на одну ось.** Первый уровень не трогается:
    `ФактПлан`, `ФактБрак` и `ОстатокПланов` считают дату сами, `ЗаяУтв` бакетится по `ДатаУтверждения`.
    Второй закрывает `Остатки`, `ОстаткиНепр`, `ЗаяНеСогл` — те, у кого в эталоне стоит литерал `«Мес»`.
    Третий нужен строкам **без заявки вообще**: у `ФактБрак` и у `ОстатокПланов` из `ОстаткиПланов.Итоги`
    заявки нет по построению.

    **Метка `«Мес»` сознательно не воспроизводится** (решение владельца 2026-08-18): выгрузка — сырьё для
    отчёта, а не отчёт, и типом `date` литерал не выражается вовсе. Прежний порт сводил его к `None`,
    из-за чего в регистре появлялись пустые значения.

    **Все три уровня выводятся из данных строки, а не из даты прогона** — поэтому повтор захвата даёт тот
    же `period`. Вариант «текущий месяц» этим свойством не обладает и потому отклонён: он сделал бы
    `period` функцией дня запуска, а отпечаток — невоспроизводимым.

    **Нулевая дата 1С не считается датой ни на одном уровне** (`real_month_start`): иначе она дала бы
    формально валидный период и заодно перекрыла бы переход к следующему уровню.

    Второй элемент кортежа — признак срабатывания **третьего** уровня ЭТОЙ функции. Тот же третий
    уровень частично стоит и в SQL (`extract/sources/fact_plan.py` — `COALESCE(..., НачалоМесяца(
    pl.ДатаОкончанияОтгрузки))` для `ФактПлан`; `plan_balances_src.py` — период B9b целиком из
    `ДатаОкончанияОтгрузки`), и для правила такие строки приходят уже с готовым `period`, то есть
    уровнем 1. Поэтому счётчик отвечает на вопрос «сколько строк ДОБРАЛА эта функция», а не «сколько
    строк взяли период из плана» — второе больше (найдено гейтом `verifier`). Он попадает в счётчик метаданных:
    строки, чей период выведен из плана, а не из заявки, иначе исчезли бы из вида (замер: 10 из 220 у
    `ФактБрак`, 5 из 91 у `ОстатокПланов`).
    """
    if is_real_date(row.period):
        # Уровень 1 нормализуется к началу месяца тем же `real_month_start`, что и остальные: колонка
        # описана как плановый период-**месяц**, и дата середины месяца в ней означала бы другое поле.
        # Блоки, считающие дату сами, и так дают начало месяца — нормализация здесь страхует от
        # источника, который однажды отдаст день (найдено на code-review).
        return (real_month_start(row.period), False)

    from_request = real_month_start(row.actuality_date)
    if from_request is not None:
        return (from_request, False)

    if row.plan_ref is not None:
        from_plan = real_month_start(ctx.plan_shipping_end.get(bytes(row.plan_ref)))
        if from_plan is not None:
            return (from_plan, True)

    # Ни одного уровня: ни своей даты, ни заявки, ни плана с датой отгрузки. Возвращаем `None` —
    # решение принимается там, где известен `use_flag` (`to_capture_row`, окно 129): строка получает
    # сентинел `UNRESOLVED_PERIOD` при ЛЮБОМ исходном `use_flag`, а `use_flag = 1` гасится в `0`
    # (решение (б) триажа 128). Подставлять здесь плановый месяц значило бы выдумать период, которого
    # в данных нет (принцип I), и сделать это одинаково для обеих групп строк.
    return (None, False)


def _contract_type_d(row: TabRow) -> bool:
    """`ВидДоговораД` — тот же предикат, что в агрегации отчёта (`aggregate.py`)."""
    return row.contract_type_ref is not None and bytes(row.contract_type_ref) == CONTRACT_TYPE_WITH_TOLLER


def _name(mapping: dict[bytes, str], ref: bytes | None) -> str:
    return mapping.get(bytes(ref), "") if ref else ""


def to_capture_row(
    row: TabRow,
    ctx: TransformContext,
    groups: dict[bytes, AnalyticGroup],
    grain: Grain,
) -> tuple[CaptureRow, bool, bool, bool]:
    """Одна строка `#таб` → строка захвата нужной гранулярности (до свёртки).

    Второй элемент — признак «`period` выведен третьим уровнем правила» (из плана, а не из заявки);
    третий — «`use_flag` погашен из-за неразрешимого периода» (окно 129, решение (б) триажа 128);
    четвёртый — «металл fallback взят из `ОсновнойМеталл` при битой группе» (А1, окно 131). Все три
    копятся в счётчики метаданных версии.
    """
    channel = classify_channel(row, ctx)
    use_flag = compute_birom(row, channel, ctx) == 1
    group = groups.get(bytes(row.analytic_group_ref)) if row.analytic_group_ref else None
    period, from_plan = resolve_period(row, ctx)

    # Четвёртый уровень правила — сентинел (контракт §4.1, решение владельца 2026-08-19). Он ставится
    # ЗДЕСЬ, а не в `resolve_period`, потому что зависит от `use_flag`, который известен на этом шаге.
    #
    # Окно 129, решение (б) триажа 128 (владелец 03.11): неразрешимый период гасит `use_flag` при ЛЮБОМ
    # исходном значении — сентинел ставится всегда, `use_flag = 1` превращается в `0`, строка
    # сохраняется в захвате (полнота регистра), но в отчёт не идёт. Прежнее поведение (строка отчёта с
    # `None` роняет захват через INV-9) валило расписание каждый вторник на неутверждённых заявках B5
    # с нулевой `ДатаАктуальности` — данных, нормальных для 1С. Ограничение T106 при этом НЕ снято, а
    # переведено из фильтра населения в инвариант: сентинел существует только при `use_flag = 0` —
    # здесь это гарантируется конструкцией, а INV-9 проверяет то же для любых других путей построения.
    period_zeroed = False
    if period is None:
        period = UNRESOLVED_PERIOD
        if use_flag:
            use_flag = False
            period_zeroed = True

    # Наименование берётся из справочника только вместе с кодом: сентинел ставится в ОБЕ колонки сразу
    # (`'00000'`, контракт §4.4). Пустым наименование быть не может — сервис отклоняет его у всех строк,
    # поэтому равенство с пустой ячейкой эталона недостижимо при любом значении; пустая ячейка в
    # конечном отчёте — вопрос представления, а не хранения.
    # Окно 110 (Э1-Б): та же единственная точка резолва формулы, что использует `aggregate()`
    # (`src/transform/aggregate.py::_row_fine_mass`) — свёртка здесь СВОЯ (другой ключ группировки,
    # см. докстринг модуля), но ФОРМУЛА одна, не переизобретается.
    mass_fine_g = fine_mass(row.qty, resolve_row_fine_result(row, ctx).fraction)
    uses_main_metal = row_uses_main_metal(row, ctx)
    common = CaptureRow(
        period=period,
        channel=channel,
        analytic_group_code=group.code if group else EMPTY_GROUP_CODE,
        analytic_group_name=group.name if group else EMPTY_GROUP_NAME,
        source_code=row.source,
        contract_type_d=_contract_type_d(row),
        use_flag=use_flag,
        qty_pcs=row.qty_pcs,
        mass_g=row.qty,
        mass_fine_g=mass_fine_g,
    )
    if grain == "summary":
        return (common, from_plan, period_zeroed, uses_main_metal)
    return (replace(
        common,
        request_ref=as_ref(row.request_ref),
        request_name=_name(ctx.request_names, row.request_ref),
        plan_ref=as_ref(row.plan_ref),
        plan_name=_name(ctx.plan_names, row.plan_ref),
        cw_ref=as_ref(row.cw_field3_ref),
        cw_name=_name(ctx.cw_names, row.cw_field3_ref),
        nomenclature_ref=as_ref(row.nomenclature_ref),
        plan_type_name=_name(ctx.plan_vidplana_names, row.plan_ref),
    ), from_plan, period_zeroed, uses_main_metal)


@dataclass(frozen=True)
class FoldResult:
    """Строки захвата и счётчики применённых конвенций (контракт §4.1, §4.4).

    Счётчики — **обязательное условие честности** обеих конвенций, а не диагностика на вырост. Сентинел
    `'00000'`, период, выведенный из плана, и сентинел периода `'3999-11-01'` выглядят в данных как
    обычные значения: без счётчиков через полгода не отличить настоящую группу от заглушки, строки с
    неразрешённой датой плана исчезнут из вида совсем, а за сентинелом периода стоит дефект
    мастер-данных 1С, который обязан остаться видимым, а не раствориться в «пропусков нет». Поэтому они
    едут в метаданные версии рядом с контрольными суммами. Правило §4.2.2: новый сентинел вводится
    только вместе со счётчиком.
    """

    rows: list[CaptureRow]
    empty_group_rows: int
    period_from_plan_rows: int
    unresolved_period_rows: int
    #: Сколько строк захвата получило `use_flag = 0` ПО ГАШЕНИЮ — исходный `use_flag` был `1`
    #: (ветка «упак» и подобные), но период не разрешился ни одним уровнем §4.1, и окно 129
    #: (решение (б) триажа 128, владелец 03.11) требует такую строку сохранить, а не ронять захват.
    #: Это подмножество `unresolved_period_rows`: всякая погашенная строка несёт сентинел.
    period_unresolved_zeroed_rows: int

    #: А1 (окно 131): сколько строк захвата получило металл fallback из
    #: `Номенклатура.ОсновнойМеталл` — битая группа (имя-карман №6) не оставляет выбора, и ДО
    #: окна такая строка считалась золотым fallback 0,585 даже при серебряном `ОсновнойМеталл`
    #: (замер 116 п.4: 121 серебряная строка, занижение ~37 % чистоты на строке). Считается тем
    #: же правилом ключей, что `period_from_plan_rows`: признак приходит по строке `#таб`, а
    #: число считается по строкам захвата после свёртки. Ненулев и в `summary`: битая группа к
    #: `use_flag` отношения не имеет.
    metal_from_main_metal_rows: int

    #: Счётчики считаются по строкам **захвата** (после свёртки), а не по строкам `#таб`, — чтобы их
    #: можно было сопоставлять с `row_count` той же версии. Первая редакция считала до свёртки и давала
    #: 261 при `row_count = 729`; выглядело как «36 % строк с заглушкой», хотя это были 261 строка `#таб`
    #: из 83 143. Счётчик, единицы которого молча расходятся с `row_count`, вводит в заблуждение ровно
    #: тот аудит, ради которого он и заведён.


def fold(
    rows: list[TabRow],
    ctx: TransformContext,
    groups: dict[bytes, AnalyticGroup],
    grain: Grain,
) -> FoldResult:
    """Свернуть `#таб` в строки захвата.

    В `summary` попадают только строки, идущие в отчёт (`use_flag`), — контракт §3: суточный слой и
    есть источник отчёта. В `detail` остаются обе группы: строки `use_flag = 0` нужны для разбора
    «почему не запущено», ради которого недельный слой и существует.

    Счётчики считаются по строкам **захвата** — после свёртки, чтобы их можно было сопоставлять с
    `row_count` той же версии. Признак «период выведен из плана» приходит по строке `#таб`, поэтому его
    ключи собираются до свёртки (`keys_from_plan`), а само число считается уже по результату.
    """
    acc: dict[tuple[object, ...], CaptureRow] = {}
    skipped_nonpositive = 0
    skipped_sources: dict[str, int] = {}
    #: Ключи строк захвата, в которые вложилась хотя бы одна строка `#таб` с периодом из плана.
    keys_from_plan: set[tuple[object, ...]] = set()
    #: Ключи строк захвата, в которые вложилась строка `#таб` с погашенным `use_flag` (окно 129).
    keys_zeroed: set[tuple[object, ...]] = set()
    #: Ключи строк захвата, в которые вложилась строка `#таб` с битой группой — металл fallback
    #: взят из `ОсновнойМеталл` (А1, окно 131). То же правило ключей, что `keys_from_plan`.
    keys_main_metal: set[tuple[object, ...]] = set()
    for row in rows:
        # Состав захвата — СЕМЬ источников (контракт §4.3). `#таб` шире: он несёт ещё `ЗаяФакт` (в
        # расчётных показателях отчёта не участвует) и `Коррект` (исключён вместе с задокументированной
        # дельтой +16,1 %). Отбрасываются они здесь, явно и со счётчиком в логе, а не «не доезжают»:
        # молчаливое расхождение состава — ровно то, что должен ловить INV-3, а не создавать.
        if row.source not in CAPTURE_SOURCES:
            skipped_sources[row.source] = skipped_sources.get(row.source, 0) + 1
            continue
        # Тот же фильтр, что и в агрегации отчёта (`.sel`: таб2.КоличествоШт > 0).
        if row.qty_pcs is None or row.qty_pcs <= 0:
            skipped_nonpositive += 1
            continue
        capture_row, period_from_plan, period_zeroed, uses_main_metal = to_capture_row(row, ctx, groups, grain)
        if grain == "summary" and not capture_row.use_flag:
            continue
        key = capture_row.key(grain)
        if period_from_plan:
            keys_from_plan.add(key)
        if period_zeroed:
            keys_zeroed.add(key)
        if uses_main_metal:
            keys_main_metal.add(key)
        existing = acc.get(key)
        if existing is None:
            acc[key] = capture_row
        else:
            acc[key] = replace(
                existing,
                qty_pcs=existing.qty_pcs + capture_row.qty_pcs,
                mass_g=existing.mass_g + capture_row.mass_g,
                mass_fine_g=existing.mass_fine_g + capture_row.mass_fine_g,
            )
    result = list(acc.values())
    empty_group_rows = sum(1 for r in result if r.analytic_group_code == EMPTY_GROUP_CODE)
    period_from_plan_rows = sum(1 for r in result if r.key(grain) in keys_from_plan)
    # Считается по результату свёртки — как и два соседних счётчика, чтобы единицы совпадали с
    # `row_count`. По сентинелу, а не по `period is None`: после окна 129 (гашение `use_flag` у
    # неразрешимого периода) `None` в свёртке НЕДОСТИЖИМ — четвёртый уровень правила §4.1
    # подставляет сентинел всегда, до INV-9 строка с `None` дойти не может. Счётчик описывает
    # применённую конвенцию, а не отказ.
    unresolved_period_rows = sum(1 for r in result if r.period == UNRESOLVED_PERIOD)
    # Погашенные строки — подмножество сентинельных: тот же подсчёт по ключам, что и у
    # `period_from_plan_rows`. В `summary` структурно 0: погашенная строка имеет `use_flag = 0`
    # и в сводную гранулярность не попадает вовсе (фильтр выше) — как и сентинельные соседи.
    period_unresolved_zeroed_rows = sum(1 for r in result if r.key(grain) in keys_zeroed)
    # А1 (окно 131): металл fallback из `ОсновнойМеталл` при битой группе — тот же подсчёт по
    # ключам, что и у `period_from_plan_rows`.
    metal_from_main_metal_rows = sum(1 for r in result if r.key(grain) in keys_main_metal)
    logger.info(
        "Свёртка захвата (%s): строк=%d из #таб=%d (отброшено КоличествоШт<=0: %d; "
        "источников вне состава семи: %s); сентинел группы '%s' — %d строк; "
        "период из плана (третий уровень) — %d строк; сентинел периода '%s' — %d строк, "
        "из них погашено use_flag=1 (окно 129) — %d строк; металл из ОсновнойМеталл "
        "при битой группе (А1, окно 131) — %d строк",
        grain,
        len(result),
        len(rows),
        skipped_nonpositive,
        ", ".join(f"{k}={v}" for k, v in sorted(skipped_sources.items())) or "нет",
        EMPTY_GROUP_CODE,
        empty_group_rows,
        period_from_plan_rows,
        UNRESOLVED_PERIOD,
        unresolved_period_rows,
        period_unresolved_zeroed_rows,
        metal_from_main_metal_rows,
    )
    return FoldResult(
        rows=result,
        empty_group_rows=empty_group_rows,
        period_from_plan_rows=period_from_plan_rows,
        unresolved_period_rows=unresolved_period_rows,
        period_unresolved_zeroed_rows=period_unresolved_zeroed_rows,
        metal_from_main_metal_rows=metal_from_main_metal_rows,
    )


def sort_canonically(rows: list[CaptureRow], grain: Grain) -> list[CaptureRow]:
    """Канонический порядок строк — основа отпечатка и формата публикации.

    Порядок из БД не гарантирован, поэтому без сортировки отпечаток одного и того же захвата менялся бы
    от прогона к прогону, и идемпотентность публикации перестала бы работать.
    """
    return sorted(rows, key=lambda r: _sort_key(r, grain))


def _sort_key(row: CaptureRow, grain: Grain) -> tuple[object, ...]:
    """Ключ сортировки без `None`: разнотипные значения в кортеже не сравниваются."""
    return tuple(_comparable(v) for v in row.key(grain))


def _comparable(value: object) -> tuple[int, str]:
    """`None` — всегда первым, остальное — по строковому представлению.

    Нужен тотальный порядок: в ключе соседствуют `date | None`, `bytes | None`, `str` и `bool`, и
    прямое сравнение падает на первой же паре разных типов.
    """
    if value is None:
        return (0, "")
    if isinstance(value, bytes):
        return (1, value.hex())
    return (1, str(value))


def totals(rows: list[CaptureRow]) -> tuple[Decimal, Decimal]:
    """Суммы мер по всем строкам — для контрольных сумм и быстрых сверок."""
    return (
        sum((r.qty_pcs for r in rows), Decimal(0)),
        sum((r.mass_g for r in rows), Decimal(0)),
    )


def by_source(rows: list[CaptureRow]) -> dict[str, list[CaptureRow]]:
    """Строки по источникам — для контрольных сумм по каждому из семи."""
    grouped: dict[str, list[CaptureRow]] = defaultdict(list)
    for row in rows:
        grouped[row.source_code].append(row)
    return dict(grouped)
