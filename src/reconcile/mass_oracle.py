"""Оракул массы B1 — независимое подтверждение ВЕЛИЧИНЫ, а не текста (окно 105, предмет 1).

## Зачем он существует

Этап 3 записывает в `plan_output_fact` **массу** и только массу: штук в выходе нет по дизайну. До
этого окна масса не была защищена ни одной падающей проверкой:

* структурный гейт (`reconcile/granularity_gate`) сумм не считает по построению — он сверяет ТЕКСТ
  запроса с allow-list, поэтому `* 2` во внешнем `SELECT` он ловит как изменение текста, а
  арифметику не проверяет вовсе;
* инварианты баланса (`reconcile/invariants`) считают **штуки**;
* контрольные суммы захвата (`INV-5`) сверяют объявленную массу с фактической по тем же строкам —
  удвоение массы проходит их насквозь.

Замер планирующего чата: мутация «масса ×2» **зелёная**. Закрывать это дешевле до write-этапа: после
него та же ошибка живёт в БД.

## Почему именно `Документы.План.Товары.Количество`

Масса штучной номенклатуры в B1 **вычисляется**: `КоличествоШт × СредняяМасса` (по размеру, с
откатом на карточку номенклатуры). При этом 1С хранит массу той же строки **сама** — в реквизите
`Количество`, и продуктивный путь его для штучных строк **не читает** (он стоит в ветке `ELSE`, то
есть у НЕштучных строк). Это и есть независимый источник той же физической величины: не вторая
запись нашей формулы, а чужое измерение.

Заведомо слабый вариант — пересчитать `КоличествоШт × СредняяМасса` вторым запросом — отвергнут
сознательно: это была бы **вторая копия формулы**, её пришлось бы объявить в
`tests/support/mutations.LOGIC_COPIES`, симметричная мутация легла бы в обе стороны и сократилась
бы. Ровно тот случай, против которого написан принцип X конституции («Симметрия мутации»), и ровно
та тавтология, которую уже находили гейтом в фиче 003 (тождество баланса).

## Пределы, измеренные до написания кода (2026-09-07, живая BI)

| Что | Число |
|---|---|
| Штучных строк населения B1 | **143 797** |
| Из них с заполненным `Количество` | **143 797** (100 %) |
| Наша масса / масса 1С, итог | 1 515 749,12 / 1 528 513,62 → отклонение **0,835 %** |
| Худший месяц (2026-05) | 0,98292 → отклонение **1,71 %** |
| Построчно: в пределах 10 % | 128 121 из 143 797 (**89,1 %**) |
| Построчно: расхождение > 50 % | 341 (0,24 %), максимум **648 %** |

Отсюда две вещи, и обе названы, а не подразумеваются:

1. **Проверка — итоговая, а не построчная.** Построчно средняя масса карточки и фактическая масса
   партии расходятся законно (размерный ряд, довеска); строить на этом гейт значило бы получить
   красный по качеству мастер-данных, а не по дефекту формулы.
2. **Допуск — 5 %**, то есть втрое больше худшего наблюдённого месячного отклонения (1,71 %) и в
   двадцать раз меньше того, что даёт удвоение массы (≈ 100 %). Порог существует в ОДНОЙ копии —
   `MASS_TOLERANCE` ниже.

## Что оракул НЕ покрывает (объявленный предел)

Только блок **B1 `ФактПлан`** и только его **штучные** строки. У B9a/B9b (`ОстатокПланов`) масса
считается от регистра размещений, где 1С своей массы не хранит вовсе, а у B6 `Остатки` средняя масса
уже берётся из `Заявка.Товары` (`Количество/КоличествоШт`), то есть независимого измерения рядом нет.
Симметричная мутация массы (единица `qty-mass-product`) вносится тем не менее во **все шесть** мест
вывода `qty_mass` — иначе «красный» доказывал бы лишь то, что копии разошлись (принцип X).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import pyodbc

from src.config.resolved_params import (
    NOMENCLATURE_TYPE_ITEM,
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_TYPE_EXCLUDED_RECUT,
    PROP_PLAN_DATE_MARK,
)
from src.config.onec_conventions import min_real_date_sql
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause
# Модуль, а не его константы: `from … import _CTE, _FROM_WHERE` связал бы текст ПО ЗНАЧЕНИЮ на
# импорте, и оснастка симметричных мутаций до оракула не доехала бы. `_CTE` объявлен копией единицы
# `period-plan-date-attribute` (`tests/support/mutations.py`), а `monkeypatch.setattr` правит атрибут
# МОДУЛЯ: при связывании по значению здесь осталась бы третья, принципиально немутируемая копия
# объявленного текста. Сегодня это численно безвредно (`fdp` даёт только `period`), но тот же
# механизм сработал бы на любой мутации населения (найдено гейтом `review`, круг 1).
from src.extract.sources import fact_plan
from src.models.errors import InvariantError
from src.models.run_metadata import PeriodParams
from src.models.tab_row import TabRow

logger = logging.getLogger("finplan")

#: Допуск итогового расхождения «наша масса ↔ масса 1С» по блоку B1. **Одна копия.**
#:
#: Обоснование — числом, а не на глаз: худшее наблюдённое месячное отклонение 1,71 % (2026-05),
#: итоговое 0,835 %; удвоение массы даёт ≈ 100 %. 5 % — втрое выше наблюдённого разброса и на
#: порядок ниже величины дефекта, ради которого проверка существует.
MASS_TOLERANCE = Decimal("0.05")

#: Правило оракула — имя, по которому его отличают от соседних проверок в узком `match=` мутации.
MASS_RULE = "MASS-1"

#: НЕЗАВИСИМАЯ сторона: масса, которую хранит сама 1С у тех же строк плана.
#:
#: Копия объявлена в `tests/support/mutations.LOGIC_COPIES` как единица `qty-mass-oracle-stored`
#: отдельно от продуктивной единицы `qty-mass-product` — и это не небрежность, а предмет `REQ-2`:
#: две стороны обязаны мутироваться ПОРОЗНЬ. Если бы величина и её оракул выводились из одного
#: промежуточного результата одним путём, мутация одной стороны была бы невыразима.
_STORED_MASS_SELECT = """
SELECT pt.Номенклатура AS nom_ref,
       CAST(SUM(pt.Количество) AS numeric(38,3)) AS stored_mass,
       COUNT(*) AS line_count
"""

#: Ограничение выборки штучной номенклатурой + свёртка. Ветка `THEN` продуктивного `SELECT` считает
#: массу именно у этих строк, а `Количество` у них не читает — на этом и стоит независимость.
_ITEM_ONLY_TAIL = """
  AND nom.ТипНоменклатуры = ?
GROUP BY pt.Номенклатура
"""


@dataclass(frozen=True)
class MassOracleResult:
    """Итог сверки массы блока B1 с массой, хранимой 1С.

    `checked = False` означает «оракул не выполнялся» (население пусто) — это НЕ успех, и говорится
    об этом вслух: молчаливый зелёный на пустом населении был бы дырой того же класса, что и сам
    незащищённый расчёт массы.
    """

    checked: bool
    lines: int
    computed_mass: Decimal
    stored_mass: Decimal

    @property
    def deviation(self) -> Decimal:
        if self.stored_mass == 0:
            return Decimal(0) if self.computed_mass == 0 else Decimal(1)
        return abs(self.computed_mass - self.stored_mass) / self.stored_mass

    @property
    def stored_side_is_empty(self) -> bool:
        """Сторона 1С пуста при непустом населении — это дефект СВЕРКИ, а не формулы.

        Различать обязательно: при `stored_mass = 0` относительное отклонение вырождается в 100 %,
        и сообщение «масса не подтверждается, отклонение 100 %» читалось бы как удвоение или потеря
        множителя, тогда как на деле независимого измерения просто нет — например колонка
        `Количество` перестала заполняться. Лечится это на стороне источника, а не правкой формулы
        (найдено гейтом `review`, круг 1).
        """
        return self.checked and self.stored_mass == 0

    @property
    def is_violation(self) -> bool:
        return self.checked and self.deviation > MASS_TOLERANCE


def _stored_mass_sql(as_of: datetime | None) -> str:
    """Собрать запрос независимой стороны на ТОМ ЖЕ населении и той же отсечке, что и блок B1.

    Население переиспользуется дословно (`fact_plan._FROM_WHERE`) намеренно: предмет оракула —
    ФОРМУЛА массы, а не состав строк. Свой второй вариант населения означал бы, что расхождение
    состава читается как расхождение массы.
    """
    return (
        fact_plan._CTE.format(
            cut_fdp=as_of_clause(as_of, "tp", "dr", "pl0"),
            min_real_date=min_real_date_sql(),
        )
        + _STORED_MASS_SELECT
        + fact_plan._FROM_WHERE.format(
            cut_main=as_of_clause(as_of, "pt", "pl"), cut_z=as_of_clause(as_of, "z")
        )
        + _ITEM_ONLY_TAIL
    )


def _stored_mass_params(period: PeriodParams) -> tuple[object, ...]:
    """Порядок `?`: fdp(@Дата1, @СвойствоДМ) → WHERE(@Дата0, @ДОО1, @ДОО2, @ВидПлана, орг, орг2) → @ТипНом."""
    return (
        period.date1, PROP_PLAN_DATE_MARK,
        period.date0, period.shipping_end1, period.shipping_end2,
        PLAN_TYPE_EXCLUDED_RECUT, ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT,
        NOMENCLATURE_TYPE_ITEM,
    )


def check_mass(
    conn: pyodbc.Connection,
    tab: list[TabRow],
    period: PeriodParams,
    as_of: datetime | None,
) -> MassOracleResult:
    """Сверить массу штучных строк B1 с массой, которую 1С хранит у тех же строк."""
    rows = fetch_all(conn, _stored_mass_sql(as_of), _stored_mass_params(period))
    # Строки с неразрешённой номенклатурой отбрасываются ЦЕЛИКОМ — и из ключей, и из суммы, и из
    # счёта строк. Иначе `lines` считал бы строки, которых нет ни на одной стороне сверки, а число
    # в сообщении об отклонении описывало бы не то население, на котором отклонение посчитано.
    usable = [r for r in rows if r.nom_ref is not None]
    item_refs = {bytes(r.nom_ref) for r in usable}
    stored = sum(
        (Decimal(r.stored_mass) for r in usable if r.stored_mass is not None), Decimal(0)
    )
    lines = sum(int(r.line_count) for r in usable)

    # `bytes(...)` на ОБЕИХ сторонах: драйвер отдаёт `bytes`, но `bytearray`/`memoryview` от него
    # тоже возможны, и тогда сырое членство дало бы либо `TypeError: unhashable`, либо пустое
    # пересечение — то есть ложный красный «отклонение 100 %» вместо ошибки оснастки. Проект
    # нормализует обе стороны и в `capture/grains.py` (найдено гейтом `review`, круг 1).
    computed = sum(
        (
            row.qty
            for row in tab
            if row.source == "ФактПлан"
            and row.nomenclature_ref is not None
            and bytes(row.nomenclature_ref) in item_refs
        ),
        Decimal(0),
    )
    result = MassOracleResult(
        checked=lines > 0, lines=lines, computed_mass=computed, stored_mass=stored
    )
    if not result.checked:
        logger.warning(
            "Оракул массы НЕ выполнялся: штучных строк населения B1 нет (as_of=%s). Это не успех — "
            "масса блока в этом прогоне независимо не подтверждена",
            as_of,
        )
        return result
    logger.info(
        "Оракул массы B1: наша %s г против %s г у 1С на %d строках, отклонение %.3f %% "
        "(допуск %.1f %%)",
        result.computed_mass, result.stored_mass, result.lines,
        float(result.deviation * 100), float(MASS_TOLERANCE * 100),
    )
    return result


def assert_mass(
    conn: pyodbc.Connection,
    tab: list[TabRow],
    period: PeriodParams,
    as_of: datetime | None,
) -> MassOracleResult:
    """Уронить прогон, если масса B1 разошлась с массой 1С сверх допуска (код возврата 13)."""
    result = check_mass(conn, tab, period, as_of)
    if result.stored_side_is_empty:
        raise InvariantError(
            f"{MASS_RULE}: независимая сторона оракула пуста — 1С не вернула массы ни по одной из "
            f"{result.lines} штучных строк B1, при том что наша масса {result.computed_mass} г. "
            "Это дефект СВЕРКИ, а не формулы: подтверждать величину нечем, и относительное "
            "отклонение здесь вырождено. Проверьте заполнение `Документы.План.Товары.Количество`"
        )
    if result.is_violation:
        raise InvariantError(
            f"{MASS_RULE}: масса штучных строк B1 не подтверждается массой, которую хранит 1С: "
            f"наша {result.computed_mass} г против {result.stored_mass} г на {result.lines} строках, "
            f"отклонение {result.deviation * 100:.3f} % при допуске {MASS_TOLERANCE * 100:.1f} %. "
            "Величина, а не текст: удвоение или потеря множителя массы проходит структурный гейт и "
            "контрольные суммы захвата насквозь, а на этапе 3 уезжает в plan_output_fact"
        )
    return result
