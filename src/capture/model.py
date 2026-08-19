"""Модель захвата: строка, паспорт источника, вердикт готовности, метаданные версии.

Состав полей — контракт `docs/contracts/capture-register-v1.md` §4–§5 и
`specs/004-registr-vyborki/data-model.md`. Все структуры неизменяемы: захват существует ровно для
того, чтобы зафиксировать результат логики, и объект, который можно поправить после сборки, эту цель
подрывает.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

Grain = Literal["summary", "detail"]

#: Состояние версии. `pruned` — строки удалены ретенцией, **метаданные и контрольные суммы остались**
#: (контракт §9: «после истечения ретенции от версии остаются метаданные и контрольные суммы —
#: килобайты, нужные для аудита и трендов»). Без отдельного состояния такую версию нельзя ни отдать
#: потребителю (строк уже нет), ни сохранить для аудита — пришлось бы удалять целиком, теряя ответ на
#: вопрос «на каких входах» по всем прошлым планам.
CaptureStatus = Literal["accepted", "rejected", "pruned"]
CheckStatus = Literal["passed", "failed"]

#: Пустая ссылка 1С. В регистре хранится ИМЕННО она, а не `NULL` (контракт §4.4): `NULL` имеет особую
#: семантику в `GROUP BY`, соединениях и уникальных индексах, из-за чего «нет значения» и «значение
#: неизвестно» перестают различаться, а два одинаковых по смыслу ключа не склеиваются.
EMPTY_REF: bytes = b"\x00" * 16

#: Сентинел «аналитической группы нет» — код `'00000'` (решение владельца 2026-08-18, контракт §4.4).
#:
#: Не `NULL` и не пустая строка: `analytic_group_code` — ключ группировки суточного слоя, а `NULL` имеет
#: особую семантику в `GROUP BY`, join'ах и уникальных индексах, из-за чего «нет значения» и «значение
#: неизвестно» перестают различаться. Та же конвенция, что у пустой ссылки `0x00…00`.
#:
#: **Почему именно `'00000'`:** все коды 1С пятизначные с ведущими нулями, автонумерация начинается с
#: `00001`, поэтому `00000` структурно недостижим и при этом не ломает формат. Односимвольный `'0'` был
#: бы тоже свободен, но выпадал бы из формата и ронял любую проверку вида `LEN(code) = 5`.
EMPTY_GROUP_CODE = "00000"

#: Наименование при сентинеле — **тоже `'00000'`** (решение владельца, контракт §4.4, уточнено
#: 2026-08-18 по замеру сервиса).
#:
#: Прежняя редакция предписывала **пустую строку** ради сверки колонка-в-колонку с эталоном, где ячейка
#: пуста. Замер это обоснование снял: сервис требует непустое наименование у **всех** строк, а не только
#: у сентинельных — `422 row_invalid` получают и `00000 + ''`, и `00002 + ''`, и `00000 + пробел`. Значит
#: равенство с пустой ячейкой эталона недостижимо **при любом** значении, и выбор им больше не
#: определяется.
#:
#: Из непустых вариантов выбран `'00000'`, а не «Без группы»: он повторяет сентинел кода (единое «все
#: нули» для пустоты), читается как заглушка с первого взгляда и не столкнётся с реальным наименованием,
#: если такую группу однажды завёдут в 1С. Пустую ячейку в конечном отчёте это не отменяет — там вопрос
#: представления, а не хранения.
#:
#: ⚠️ **Значение фиксируется один раз:** `analytic_group_name` входит в отпечаток захвата, поэтому смена
#: заглушки изменила бы отпечаток одних и тех же данных, а с ним и ключ идемпотентности публикации.
#: Менять можно, пока регистр пуст; после первой реальной версии — уже нет.
EMPTY_GROUP_NAME = "00000"

#: Семь источников захвата. `ЗаяФакт` исключён (в расчётных показателях отчёта не участвует),
#: `Коррект` исключён вместе с задокументированной дельтой +16,1 % (контракт §4.3).
CAPTURE_SOURCES: tuple[str, ...] = (
    "ФактПлан",
    "ФактБрак",
    "ЗаяУтв",
    "ЗаяНеСогл",
    "Остатки",
    "ОстаткиНепр",
    "ОстатокПланов",
)


def as_ref(value: bytes | None) -> bytes:
    """Ссылка для записи в захват: `None` → пустая ссылка, иначе — ровно 16 байт."""
    if value is None:
        return EMPTY_REF
    raw = bytes(value)
    if len(raw) != 16:
        raise ValueError(f"ссылка должна быть 16 байт, получено {len(raw)}: {raw.hex()}")
    return raw


@dataclass(frozen=True)
class CaptureRow:
    """Строка захвата.

    Поля 1–9 есть в обеих гранулярностях; поля `request_*`…`plan_type_name` заполняются только в
    `detail` и в `summary` равны `None` — это отсутствие **измерения**, а не отсутствие значения
    (пустая ссылка означает другое: измерение есть, значение пустое).
    """

    period: date | None
    channel: str
    analytic_group_code: str
    analytic_group_name: str
    source_code: str
    contract_type_d: bool
    use_flag: bool
    qty_pcs: Decimal
    mass_g: Decimal

    request_ref: bytes | None = None
    request_name: str | None = None
    plan_ref: bytes | None = None
    plan_name: str | None = None
    cw_ref: bytes | None = None
    cw_name: str | None = None
    nomenclature_ref: bytes | None = None
    plan_type_name: str | None = None

    @property
    def summary_key(self) -> tuple[object, ...]:
        return (
            self.period,
            self.channel,
            self.analytic_group_code,
            self.source_code,
            self.contract_type_d,
            self.use_flag,
        )

    @property
    def detail_key(self) -> tuple[object, ...]:
        return self.summary_key + (
            self.request_ref,
            self.plan_ref,
            self.cw_ref,
            self.nomenclature_ref,
            self.plan_type_name,
        )

    def key(self, grain: Grain) -> tuple[object, ...]:
        return self.summary_key if grain == "summary" else self.detail_key


@dataclass(frozen=True)
class SourceStamp:
    """Паспорт источника внутри версии: класс, свежесть, разрыв, применялась ли отсечка.

    Сохраняется и для источников без разрыва: «проверка не проводилась» и «разрыв нулевой» обязаны
    различаться в аудите (принцип V — неполноту не скрывать).
    """

    source_code: str
    tables: tuple[str, ...]
    load_class: str
    vintage: datetime | None
    residual_gap_seconds: int | None
    cutoff_applied: bool
    threshold_seconds: int | None = None


@dataclass(frozen=True)
class Checksum:
    """Контрольные суммы по одному источнику — быстрое сравнение версий между собой."""

    row_count: int
    sum_qty_pcs: Decimal
    sum_mass_g: Decimal


@dataclass(frozen=True)
class CheckResult:
    """Результат одной из трёх проверок завершённости синхронизации."""

    name: str
    status: CheckStatus
    detail: str
    facts: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ReadinessVerdict:
    """Совокупный вердикт готовности BI к чтению (контракт `capture-readiness.md`).

    `overall == 'failed'` означает: версия не публикуется, предыдущая остаётся действующей. Промежуточных
    состояний нет — «частично готов» не бывает: захват либо описывает согласованный момент, либо нет.
    """

    stability: CheckResult
    propagation: CheckResult
    thresholds: CheckResult
    decided_at: datetime

    @property
    def checks(self) -> tuple[CheckResult, ...]:
        return (self.stability, self.propagation, self.thresholds)

    @property
    def overall(self) -> CheckStatus:
        return "passed" if all(c.status == "passed" for c in self.checks) else "failed"

    @property
    def failures(self) -> tuple[CheckResult, ...]:
        return tuple(c for c in self.checks if c.status == "failed")


@dataclass(frozen=True)
class CaptureMeta:
    """Метаданные версии захвата (контракт §5).

    `capture_id` присваивает сторона, которая владеет записью: при публикации через сервис — сервис,
    локально — идентификатор прогона. До присвоения он `None`, и это состояние честнее, чем суррогат,
    который потом разойдётся с настоящим.
    """

    as_of: datetime
    grain: Grain
    as_of_source: str
    status: CaptureStatus
    row_count: int
    fingerprint: str
    sources: tuple[SourceStamp, ...]
    checksums: dict[str, Checksum]
    readiness: ReadinessVerdict
    created_at: datetime
    created_by: str
    tool_version: str
    capture_id: int | None = None

    #: Код аналитической группы → почему не разрешается справочником: `missing` (нет в
    #: `dict_analytic_group`) или `inactive` (есть, но выключен).
    #: **Предупреждение, а не отказ** (изменено 2026-08-18 по реализации сервиса): справочник
    #: соседнего контура — зеркало, и его отставание не делает данные BI неверными. Но список обязан
    #: жить в метаданных, а не только в логе прогона: сопоставить группу придётся при записи выхода
    #: (этап 3), и к тому моменту лог суточного прогона читать будет негде.
    #: Причина хранится вместе с кодом, потому что действия по ней разные — завести против активировать.
    unknown_group_codes: dict[str, str] = field(default_factory=dict)

    #: Сколько строк захвата ушло с сентинелом группы `'00000'` (контракт §4.4) и сколько получили
    #: `period` третьим уровнем правила — из `План.ДатаОкончанияОтгрузки`, а не из заявки (§4.1).
    #:
    #: **Обязательное условие честности обеих конвенций, а не диагностика на вырост.** И сентинел, и
    #: выведенный период выглядят в данных как обычные значения: без счётчиков через полгода не отличить
    #: настоящую группу от заглушки, а строки с неразрешённой датой плана исчезнут из вида совсем.
    empty_group_rows: int = 0
    period_from_plan_rows: int = 0

    @property
    def idempotency_key(self) -> tuple[str, str, str]:
        """Ключ идемпотентности публикации: (`as_of`, `grain`, отпечаток) — контракт §7.

        Момент и гранулярность входят в ключ вместе с отпечатком, чтобы совпадение содержимого на
        РАЗНЫХ моментах не выдавалось за повтор: два дня могут дать одинаковые строки (например,
        выходные), и это две разные версии, а не одна.
        """
        return (self.as_of.isoformat(timespec="microseconds"), self.grain, self.fingerprint)
