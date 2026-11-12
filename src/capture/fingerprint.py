"""Отпечаток захвата и контрольные суммы по источникам (FR-019, FR-024).

Отпечаток решает две задачи сразу:

1. **Идемпотентность публикации** (контракт §7). Ключ версии — (`as_of`, `grain`, отпечаток). Повтор
   после таймаута обязан вернуть существующий `capture_id`, а не создать вторую версию, поэтому
   отпечаток обязан зависеть **только от содержимого** — ни от порядка строк, ни от формы записи
   чисел, ни от момента вычисления.
2. **Отличить «данные молча переписаны» от «ошибка расчёта»** (конституция 1.3.0). BI переписывает
   значения фактовых строк, не меняя ни один `Adm*` — измерено на `Документы.План.Товары`
   (2026-09-07: ось касания пуста у всех 44 389 823 строк); без отпечатка расхождение двух прогонов
   на одном `as_of` необъяснимо. Отпечаток именно **отличает** такое расхождение, а не устраняет
   его: воспроизводимость по `as_of` из него не следует. Этим закрывается REQ-F1 из
   `docs/task-spec-audit-hardening.md`.

## Канонизация

* строки сортируются по полному ключу гранулярности (`grains.sort_canonically`);
* `Decimal` → строка ровно с тремя знаками после запятой: `Decimal('1.0')` и `Decimal('1.00')` равны
  по значению, но дают разные байты, и без нормализации отпечаток менялся бы от формы записи;
* `bytes` → hex в нижнем регистре, `date` → ISO, `bool` → `0`/`1`, `None` → пустая строка;
* поля соединяются `\\x1f`, строки — `\\x1e`: эти разделители не встречаются в наименованиях 1С,
  поэтому «склейка» соседних полей невозможна (иначе `a|b` и `ab|` дали бы один отпечаток).
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from src.capture.grains import by_source, sort_canonically
from src.capture.model import CaptureRow, Checksum, Grain

_FIELD_SEP = "\x1f"
_ROW_SEP = "\x1e"
_SCALE = Decimal("0.001")

#: Порядок полей канонического представления. Он же — **источник** состава колонок провода:
#: `publisher.SUMMARY_COLUMNS`/`DETAIL_COLUMNS` выведены отсюда срезами, а не переписаны рядом,
#: иначе тело уехало бы в одном порядке, а отпечаток был бы посчитан в другом.
_FIELDS: tuple[str, ...] = (
    "period",
    "channel",
    "analytic_group_code",
    "analytic_group_name",
    "source_code",
    "contract_type_d",
    "use_flag",
    "qty_pcs",
    "mass_g",
    "mass_fine_g",
    "request_ref",
    "request_name",
    "plan_ref",
    "plan_name",
    "cw_ref",
    "cw_name",
    "nomenclature_ref",
    "plan_type_name",
)

#: Поля grain `balances` (фича 007, контракт §4.6). Отдельный набор, а не хвост `_FIELDS`:
#: добавление полей в общий кортеж удлинило бы каноническую строку существующих grain пятью
#: пустыми значениями и молча изменило бы их отпечатки (идемпотентность переиздания старых
#: версий рушится). `channel`/`analytic_group_*` в набор не входят: на этой гранулярности
#: измерений нет (§4.4), и пустые колонки в проводе balances не едут вовсе.
BALANCES_FIELDS: tuple[str, ...] = (
    "period",
    "source_code",
    "series_ref",
    "nomenclature_ref",
    "warehouse_ref",
    "warehouse_rest_ref",
    "wh_type",
    "wh_type_rest",
    "contract_type_d",
    "use_flag",
    "qty_pcs",
    "mass_g",
    "mass_fine_g",
)


def fields_for(grain: Grain) -> tuple[str, ...]:
    """Канонический набор полей гранулярности — единый источник для отпечатка и провода."""
    if grain == "balances":
        return BALANCES_FIELDS
    return _FIELDS


def normalize(value: object) -> str:
    """Значение поля → каноническая строка."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, Decimal):
        # Шкала источника несёт хвостовые нули: Decimal('2.120000') (Вес справочника
        # СерииНоменклатуры, живой прогон 12.11) имеет exponent −6 при ЗНАЧЕНИИ 2.12 — это масштаб
        # декларации, а не четвёртая значащая цифра. Значение, представимое в numeric(18,3) без
        # изменения, приводится к канонической шкале до проверки точности (2.120000 → 2.120).
        if value == value.quantize(_SCALE, rounding=ROUND_HALF_UP):
            value = value.quantize(_SCALE, rounding=ROUND_HALF_UP)
            return str(value)
        exponent = value.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -3:
            # Меры объявлены как numeric(18,3) (контракт §4.1). Значение с четвёртым знаком означает,
            # что где-то выше по потоку появилась незадекларированная точность; молча округлить его —
            # то самое «тихое преобразование», которое запрещает принцип I: в отпечаток и в файл ушло бы
            # одно число, а в расчёт другое.
            raise ValueError(
                f"мера {value} точнее numeric(18,3) — округление меры не может быть неявным"
            )
        return str(value.quantize(_SCALE, rounding=ROUND_HALF_UP))
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def row_to_line(row: CaptureRow, fields: tuple[str, ...] | None = None) -> str:
    """Каноническое представление строки захвата (`fields=None` — все поля `_FIELDS`)."""
    names = fields if fields is not None else _FIELDS
    return _FIELD_SEP.join(normalize(getattr(row, name)) for name in names)


def fingerprint(rows: list[CaptureRow], grain: Grain) -> str:
    """SHA-256 канонического представления захвата.

    Гранулярность участвует в сортировке, но не в хеше: она уже входит в ключ идемпотентности
    отдельным полем (`CaptureMeta.idempotency_key`), и дублировать её внутри хеша незачем.
    """
    digest = hashlib.sha256()
    for row in sort_canonically(rows, grain):
        digest.update(row_to_line(row, fields_for(grain)).encode("utf-8"))
        digest.update(_ROW_SEP.encode("utf-8"))
    return digest.hexdigest()


def checksums(rows: list[CaptureRow]) -> dict[str, Checksum]:
    """Контрольные суммы по каждому источнику: число строк и суммы обеих мер.

    Считаются по источникам, а не только итогом: итог скрывает компенсирующие расхождения (один
    источник вырос, другой упал на столько же), а именно их и нужно видеть при сравнении версий.
    """
    return {
        source: Checksum(
            row_count=len(source_rows),
            sum_qty_pcs=sum((r.qty_pcs for r in source_rows), Decimal(0)),
            sum_mass_g=sum((r.mass_g for r in source_rows), Decimal(0)),
            sum_mass_fine_g=sum((r.mass_fine_g for r in source_rows), Decimal(0)),
        )
        for source, source_rows in sorted(by_source(rows).items())
    }
