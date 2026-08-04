"""Реестр таблиц-источников BI — единственная точка правды (фича 003).

Контракт: specs/003-edinyj-moment-as-of/contracts/source-registry.md.

Из реестра питаются: расчёт `as_of` (`MIN` по фактовым таблицам), раздел свежести в отчёте о сверке,
проверка доезда движений и тесты. Добавление обращения к новой таблице BI **обязано** сопровождаться
записью здесь — иначе падает тест полноты (`tests/unit/test_source_registry.py`). Так новый источник
не может молча выпасть из расчёта `as_of` и из аудита (принципы V и IX конституции).
"""

from __future__ import annotations

from dataclasses import dataclass

from src.models.freshness import Cadence, LoadMode, SourceKindClass

DB_PREFIX = "bigsoft5_bi_storage.dbo."

# Мёртвый источник: данные 2023-09-24, три независимых замера подтвердили постоянную неактуальность.
# Решение владельца — НЕ использовать НИКОГДА (docs/data-freshness.md, правило 2; FR-006).
FORBIDDEN_TABLES: frozenset[str] = frozenset(
    {"РегистрыНакопления.РезервированиеТоваровСоСклада.Итоги"}
)


@dataclass(frozen=True)
class SourceTable:
    """Таблица-источник: класс, потребители, режим загрузки, участие в `as_of` и в отсечке."""

    name: str
    kind: SourceKindClass
    blocks: tuple[str, ...]
    load_mode: LoadMode = "incremental"
    cadence: Cadence = "intraday"
    dynamic_name: bool = False
    note: str | None = None

    @property
    def in_as_of(self) -> bool:
        """Только фактовые таблицы участвуют в `MIN` (research §1, обоснование отклонения — plan.md)."""
        return self.kind == "fact"

    @property
    def cutoff(self) -> bool:
        """Отсечка `AdmInserted <= as_of` применима только к ИНКРЕМЕНТАЛЬНЫМ ФАКТОВЫМ таблицам.

        **Не к снимкам.** Таблица-снимок перезаписывается целиком: у всех её строк одно значение
        `AdmInserted` (замер 2026-08-04: `ОстаткиЗаявок.Итоги` — 1 различное значение на 53 790 строк,
        `ОстаткиПланов.Итоги` — 1 на 602 933). Условие `AdmInserted <= as_of` при `as_of` хотя бы на
        секунду раньше момента снимка обнулило бы такую таблицу целиком, и блок молча стал бы пустым.
        Снимок нельзя «откатить» в прошлое: его момент и есть его `as_of`.

        **Не к справочникам-измерениям.** По той же причине, по которой они не входят в `MIN`
        (research §1): они дают отчёту множители и атрибуты, а не члены вычитаний. Отсечка по ним не
        улучшила бы согласованность баланса, зато у `LEFT JOIN`-лукапов могла бы тихо подменить
        атрибут на `NULL` (номенклатурная группа, вид договора) и перебросить строку в другую группу
        агрегации. Ссылочная целостность при этом сохраняется автоматически: документ, созданный после
        `as_of`, отсекается сам, вместе со ссылками на новые элементы справочников.
        """
        return self.kind == "fact" and self.load_mode == "incremental"

    @property
    def qualified(self) -> str:
        return f"{DB_PREFIX}[{self.name}]"


@dataclass(frozen=True)
class PropagationPair:
    """Пара «документ-регистратор → регистр» для проверки доезда движений (FR-021)."""

    document: str
    register: str
    tref: bytes | None
    register_document_column: str | None = None
    sample_size: int = 20


# --- Фактовые таблицы: документы и таблицы регистров. Входят в MIN при расчёте as_of. --------------
_FACT: tuple[SourceTable, ...] = (
    SourceTable("Документы.План", "fact", ("B1", "B2", "B9a", "B9b", "ctx", "recon")),
    SourceTable("Документы.План.Товары", "fact", ("B1", "B2", "B6", "B9a", "recon")),
    SourceTable("Документы.Заявка", "fact", ("B3", "B4", "B5", "B6", "B9a", "ctx", "recon")),
    SourceTable("Документы.Заявка.Товары", "fact", ("B3", "B4", "B5", "B6", "recon")),
    SourceTable(
        "Документы.КорректировкаЗаявки", "fact", ("B7", "ctx"),
        note="«новых строк не было» возможно легитимно — см. правило 9 docs/data-freshness.md",
    ),
    SourceTable("Документы.КорректировкаЗаявки.Товары", "fact", ("B7",)),
    SourceTable("Документы.РезервированиеТоваровСоСклада", "fact", ("ctx", "propagation")),
    SourceTable("Документы.РезервированиеТоваровСоСклада.Товары", "fact", ("ctx",)),
    SourceTable(
        "Документы.УстановкаМестаХраненияСерийНоменклатуры", "fact", ("propagation",),
        note="регистратор «собрано» и прихода резерва; блок B8 «СОстСУ» не перенесён (research §7)",
    ),
    SourceTable(
        "РегистрыНакопления.ОстаткиЗаявок", "fact", ("B6", "propagation"),
        note="движения, внутридневные; исторически НЕПОЛНЫ — не источник по умолчанию (research §4)",
    ),
    SourceTable(
        "РегистрыНакопления.ОстаткиЗаявок.Итоги", "fact", ("B6",), load_mode="snapshot", cadence="daily",
        note="СНИМОК утреннего батча (1 значение AdmInserted на 53 790 строк) — отсечка запрещена; "
             "источник B6 по умолчанию (обоснование — research §4)",
    ),
    SourceTable(
        "РегистрыНакопления.РезервированиеТоваровСоСклада", "fact", ("B6",), cadence="daily",
        note="движения (инкрементальные); каденция — утренний батч; знак по ВидДвижения (0 приход, 1 расход)",
    ),
    SourceTable(
        "РегистрыНакопления.РазмещениеВПланы.Обороты", "fact", ("B6", "B9a"), cadence="daily",
        note="агрегат, утренний батч, но загрузка ИНКРЕМЕНТАЛЬНАЯ (1 084 различных AdmInserted) — "
             "отсечка применима; базовой таблицы движений в BI нет",
    ),
    SourceTable(
        "РегистрыНакопления.ОстаткиПланов.Итоги", "fact", ("B9b",), load_mode="snapshot", cadence="daily",
        note="СНИМОК утреннего батча (1 значение AdmInserted на 602 933 строки) — отсечка запрещена; "
             "базовой таблицы движений в BI нет",
    ),
    SourceTable("Справочники.ДополнительныеРеквизитыДокументов", "fact", ("fdp", "B7")),
    SourceTable(
        "Справочники.ДополнительныеРеквизитыДокументов_ДополнительныеРеквизиты", "fact",
        ("fdp", "B7"),
        note="реквизиты план-документов (#ФаактДатаПлан) — фактовые, свежесть минуты",
    ),
)

# --- Справочники-измерения: в MIN НЕ входят (иначе as_of = дата правки редкого справочника). -------
# Обоснование — research.md §1; отклонение от буквы принципа IX зафиксировано в plan.md.
_DIMENSION: tuple[SourceTable, ...] = (
    SourceTable("Справочники.Номенклатура", "dimension", ("B1", "B2", "B6", "B9a", "B9b", "ctx")),
    SourceTable("Справочники.Номенклатура_РазмерыИзделия", "dimension", ("ctx",)),
    SourceTable("Справочники.НоменклатурныеГруппы", "dimension", ("B6", "B9a", "B9b", "ctx")),
    SourceTable("Справочники.ДоговорыКонтрагентов", "dimension", ("B6", "B9a", "ctx")),
    SourceTable("Справочники.Контрагенты", "dimension", ("B6", "ctx")),
    SourceTable("Справочники.Склады", "dimension", ("B6", "ctx")),
    SourceTable("Справочники.Подразделения", "dimension", ("ctx",)),
    SourceTable("Справочники.Организации", "dimension", ("recon",)),
    SourceTable("Справочники.КлассификаторВидовПланов", "dimension", ("ctx",)),
    SourceTable("Справочники.ГруппыКПодгруппамРаруса", "dimension", ("ctx",)),
    SourceTable(
        "Справочники.АналитическиеГруппы", "dimension", ("ctx",), dynamic_name=True,
        note="имя таблицы подставляется динамически в src/transform/context.py::_names",
    ),
)

REGISTRY: tuple[SourceTable, ...] = _FACT + _DIMENSION

BY_NAME: dict[str, SourceTable] = {t.name: t for t in REGISTRY}

# --- Пары для проверки доезда движений (FR-021) ----------------------------------------------------
# TRef-значения — из bigsoft5_bi_storage.dbo._tRefObjectKinds (замер 2026-08-04, research §2).
TREF_ZAYAVKA = bytes.fromhex("00002f33")
TREF_PLAN = bytes.fromhex("00002f34")
TREF_RESERVATION = bytes.fromhex("00002f35")
TREF_STORAGE_PLACE_SERIES = bytes.fromhex("00002f36")
TREF_CORRECTION = bytes.fromhex("00002f37")

PROPAGATION_PAIRS: tuple[PropagationPair, ...] = (
    PropagationPair(
        "Документы.Заявка", "РегистрыНакопления.ОстаткиЗаявок", TREF_ZAYAVKA
    ),
    PropagationPair(
        "Документы.РезервированиеТоваровСоСклада",
        "РегистрыНакопления.РезервированиеТоваровСоСклада",
        TREF_RESERVATION,
    ),
    PropagationPair(
        "Документы.УстановкаМестаХраненияСерийНоменклатуры",
        "РегистрыНакопления.РезервированиеТоваровСоСклада",
        TREF_STORAGE_PLACE_SERIES,
    ),
    # У РазмещениеВПланы/ОстаткиПланов базовых таблиц движений в BI нет → Регистратора нет;
    # доезд проверяется по наличию плана в агрегате (колонка «План»).
    PropagationPair(
        "Документы.План", "РегистрыНакопления.РазмещениеВПланы.Обороты", None,
        register_document_column="План",
    ),
    PropagationPair(
        "Документы.План", "РегистрыНакопления.ОстаткиПланов.Итоги", None,
        register_document_column="План",
    ),
)


def fact_tables() -> tuple[SourceTable, ...]:
    return _FACT


def dimension_tables() -> tuple[SourceTable, ...]:
    return _DIMENSION


def cutoff_tables() -> tuple[SourceTable, ...]:
    return tuple(t for t in REGISTRY if t.cutoff)


def snapshot_tables() -> tuple[SourceTable, ...]:
    """Таблицы-снимки: их момент нельзя откатить, отсечка к ним не применяется."""
    return tuple(t for t in REGISTRY if t.load_mode == "snapshot")
