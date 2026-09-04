"""Ш12: блок B2 `ФактБрак` не теряет и не размножает строки `Документы.План.Товары`.

## Что здесь проверяется и почему именно это

Ш12 был заявлен как «B2 теряет строку `План.Товары`»: на ключе `ЗС00374569 / 4 320 521` мы
опубликовали пять браков (16,780 г) против шести у 1С (17,850 г), и тот же вес 1,070 г дал
согласованный след в трёх блоках. Разведка (`docs/task-spec-b12-faktbrak-lost-row.md`) показала, что
**запрос блока строку не терял**: проводка брака по строке 40 плана не успела дойти до реплики BI к
`as_of` прогона 03.09, B2 прочитал `КоличествоШтБрак = 0` и выпустил строку с `qty_pcs = 0`, а
предписанный `.sel` фильтр `КоличествоШт > 0` в `aggregate` законно её отбросил. К 04.09 реплика
догнала источник, и все три знака совпали с эталоном до грамма.

Отсюда предмет проверки. Спорить с 1С здесь нечем — эталон снимается оператором вручную и на другой
момент времени, поэтому равенство «== 1С» ловит возраст данных, а не дефект (тот же вывод, что у
`test_build_report.py`, где порог «< 5 % от golden» снят как измеряющий прирост данных). Проверяемо
другое, и это ровно тот класс, который назвал Ш12: **население блока равно населению источника**.
Ни одна строка `План.Товары` с браком не исчезает по дороге и ни одна не удваивается.

## Почему пересчёт написан заново, а не собран из текста модуля

Сверять предмет, а не его тень: пересчёт, выведенный из `_FROM_WHERE`, совпал бы с блоком при любой
мутации фильтра и не доказывал бы ничего. Условия населения здесь набраны независимо — из `.sel`
(стр. 153-164 / 260-272), тем же составом, что и у блока, но отдельным текстом. Мутация любого
предиката B2 разводит два населения и краснит проверку
(`test_fact_brak_mutations.py`, четыре замеренных мутации).

## Почему сравниваются МУЛЬТИМНОЖЕСТВА строк, а не два числа

Отсечка `as_of` НЕ делает источник неподвижным. BI перезаписывает значения фактовых строк, не меняя
ни одного `Adm*` (конституция 1.3.0, «граница гарантии»), поэтому население при ФИКСИРОВАННОМ
`as_of` шевелится под запросом. Это измерено, а не предположено: 04.09 на `as_of = 09:01:43`
пересчёт дал 7 581 строку / 113 632 шт, часом позже — 7 586 / 113 637, а внутри одного прогона
(пересчёт → чтение блока → пересчёт) — 7 587 и 7 589. Ровно этот механизм и оказался причиной Ш12.

Сравнение двух ЧИСЕЛ в таких условиях бесполезно: они сняты в разные моменты и обязаны разойтись —
проверка либо краснела бы на ровном месте, либо (при вилке «пересчёт до / пересчёт после») почти
всегда скипалась, то есть не проверяла бы ничего. Поэтому пересчёт снимается **построчно** дважды, а
утверждение предъявляется к **устойчивому ядру** — строкам, присутствующим в обоих снимках:

* строка есть в обоих снимках источника, но её нет в публикации → **потеря** (дефект);
* публикация даёт строку чаще, чем самый богатый снимок источника → **размножение** (дефект);
* строка появилась или исчезла между снимками → дрейф загрузки, из утверждения исключается и
  **называется числом** в сообщении.

## Модуль помечен `data_dependent`

Исход зависит от КАЧЕСТВА живых данных (есть ли в населении план с браком, жив ли приёмочный
представитель), а не от кода — правило разметки закрыто задачей Ш15. Набор кода, гейтящий MR, от
этого модуля не зависит.

## Случай живой, а значит смертный

План уйдёт из населения (`ДатаОкончанияОтгрузки` уедет в прошлое), брак сойдёт, строки схлопнутся —
и приёмочный случай выродится. Вырождение обязано давать **громкий `SKIP`** с запросом поиска
замены. Тихий зелёный запрещён (принцип V): он неотличим от работающей проверки.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from decimal import Decimal

import pytest

from src.config.resolved_params import (
    ORG_SILVERLIGHT,
    ORG_ZOLOTO_I_STIL,
    PLAN_TYPE_EXCLUDED_RECUT,
)
from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.db.freshness import decide_as_of, snapshot
from src.extract.sources.fact_plan import fetch_fact_brak
from src.models.run_metadata import PeriodParams

pytestmark = pytest.mark.data_dependent

#: Приёмочный ключ Ш12. Отобран протоколом сверки 03.09 как единственный воспроизводимый носитель
#: согласованного трёхблочного следа одного веса: `ФактБрак` −1, `ОстатокПланов` +1, `Остатки` −1.
CASE_REQUEST = "ЗС00374569"
CASE_PLAN = 4320521

#: Замеренный состав приёмочного случая: шесть строк `План.Товары` с `КоличествоШтБрак > 0`
#: (`НомерСтроки` 1, 2, 3, 4, 5, 40), замер 2026-09-04. Порог-пол, а не утверждение: ниже него
#: равенство населений ничего не говорит о полноте, и тест обязан дать громкий `SKIP`, а не зелёный.
EXPECTED_LINES = 6

#: Параметры периода сверки — при них приёмочный план входит в население блока.
PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 6, 1), date2=date(2026, 7, 1), date3=date(2026, 8, 1),
    today=date(2026, 9, 4), shipping_end1=date(2026, 5, 20), shipping_end2=date(2026, 10, 1),
)

#: Ключ строки, по которому сверяются два населения. Ровно те поля, которые блок проецирует наружу
#: (`fact_plan._to_tab`): `НомерСтроки` и `Размер` в `#таб` не попадают, поэтому две позиции одного
#: плана по одной номенклатуре сравниваются КРАТНОСТЬЮ в мультимножестве, а не по отдельности —
#: этого достаточно и для потери строки, и для её размножения.
LineKey = tuple[bytes, bytes | None, bytes | None, Decimal]


def _hex(value: bytes) -> str:
    """Байты ссылки → SQL-литерал `0x...`, чтобы запрос в подсказке был исполним без связывания."""
    return "0x" + value.hex()


#: Независимый пересчёт населения блока. Набран из `.sel` отдельным текстом (см. докстринг модуля).
#: `{extra}` — сужение до одного плана для приёмочного случая; пусто для проверки всего населения.
_RECOUNT = """
SELECT pt.Ссылка AS plan_ref, pt.Номенклатура AS nom, pt.Заявка AS req,
       CAST(pt.КоличествоШтБрак AS numeric(38,3)) AS brak
FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt
JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = pt.Ссылка
LEFT JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = pt.Заявка
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Склады] ws ON ws.Ссылка = z.КонтрагентСклад
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.Контрагенты] kc ON kc.Ссылка = z.КонтрагентСклад
LEFT JOIN bigsoft5_bi_storage.dbo.[Справочники.КлассификаторВидовПланов] vp ON vp.Ссылка = pl.ВидПлана
WHERE pt.AdmDeleted IS NULL
  AND pt.КоличествоШт > 0
  AND pt.КоличествоШтБрак > 0
  AND pl.Дата > ?
  AND pl.ДатаОкончанияОтгрузки BETWEEN ? AND ?
  AND pl.Проведен = 0x01
  AND pl.ВидПлана <> ?
  AND pl.Возврат <> 0x01
  AND pl.Номер > 10000
  AND pl.Организация IN (?, ?)
  AND COALESCE(ws.Наименование, kc.Наименование) NOT LIKE N'%ТОпаз%'
  AND NOT (vp.Наименование LIKE N'%клейм%' AND vp.Наименование NOT LIKE N'%повтор%')
  AND pt.AdmInserted < DATEADD(microsecond, 1, CONVERT(datetime2, ?, 126))
  AND pl.AdmInserted < DATEADD(microsecond, 1, CONVERT(datetime2, ?, 126))
  AND (z.Ссылка IS NULL OR z.AdmInserted < DATEADD(microsecond, 1, CONVERT(datetime2, ?, 126)))
{extra}
"""

#: Запрос поиска замены — печатается в `SKIP`, чтобы инструкция была под рукой, а не в переписке.
REPLACEMENT_QUERY = f"""
SELECT TOP 20 pl.Номер AS План, COUNT(*) AS строк_с_браком, SUM(pt.КоличествоШтБрак) AS шт_брака
FROM bigsoft5_bi_storage.dbo.[Документы.План.Товары] pt
JOIN bigsoft5_bi_storage.dbo.[Документы.План] pl ON pl.Ссылка = pt.Ссылка
WHERE pt.AdmDeleted IS NULL AND pt.КоличествоШт > 0 AND pt.КоличествоШтБрак > 0
  AND pl.Проведен = 0x01 AND pl.Возврат <> 0x01 AND pl.Номер > 10000
  AND pl.ВидПлана <> {_hex(PLAN_TYPE_EXCLUDED_RECUT)}
  AND pl.Организация IN ({_hex(ORG_ZOLOTO_I_STIL)}, {_hex(ORG_SILVERLIGHT)})
  AND pl.ДатаОкончанияОтгрузки BETWEEN '{PERIOD.shipping_end1.isoformat()}' AND '{PERIOD.shipping_end2.isoformat()}'
GROUP BY pl.Номер
HAVING COUNT(*) >= 5
ORDER BY COUNT(*) DESC
"""


@pytest.fixture(scope="module")
def conn():  # type: ignore[no-untyped-def]
    with get_connection(load_mssql_settings(), load_retry_settings()) as c:
        yield c


@pytest.fixture(scope="module")
def as_of(conn) -> datetime:  # type: ignore[no-untyped-def]
    from src.config.settings import load_as_of_thresholds

    decision = decide_as_of(snapshot(conn), "strict", load_as_of_thresholds())
    if decision.as_of is None:
        pytest.skip(
            "as_of не определён политикой strict — момент данных не установлен, сверять население "
            "не с чем. Это состояние источника, а не результат проверки."
        )
    return decision.as_of


def _opt(value: bytes | bytearray | None) -> bytes | None:
    """Ссылка → `bytes` или `None`: `pyodbc` отдаёт `bytearray`, и он не хешируется."""
    return None if value is None else bytes(value)


def source_lines(  # type: ignore[no-untyped-def]
    conn, as_of: datetime, extra: str = "", extra_params: tuple[object, ...] = ()
) -> Counter[LineKey]:
    """Мультимножество публикуемых строк источника на тот же момент — независимый пересчёт."""
    iso = as_of.strftime("%Y-%m-%dT%H:%M:%S.%f")
    params = (
        PERIOD.date0, PERIOD.shipping_end1, PERIOD.shipping_end2,
        PLAN_TYPE_EXCLUDED_RECUT, ORG_ZOLOTO_I_STIL, ORG_SILVERLIGHT,
        iso, iso, iso,
    ) + extra_params
    rows = fetch_all(conn, _RECOUNT.format(extra=extra), params)
    return Counter(
        (bytes(r.plan_ref), _opt(r.nom), _opt(r.req), Decimal(r.brak)) for r in rows
    )


def fetch_published(conn, as_of) -> Counter[LineKey]:  # type: ignore[no-untyped-def]
    """Строки `#таб` блока B2, ДОШЕДШИЕ до публикации, — те, у которых `qty_pcs > 0`.

    Фильтр `КоличествоШт > 0` предписан `.sel` и применяется в `aggregate`; строки с нулевым браком
    блок выпускает, но публикация их отбрасывает. Сверять с источником нужно именно публикуемое
    подмножество, иначе проверка мерила бы состав плана, а не состав брака.
    """
    # `plan_ref` NULL быть не может (`pt.Ссылка` — ключ соединения с шапкой), проверка стоит
    # только чтобы сузить тип под `bytes(...)`; отбор по существу делает `qty_pcs > 0`.
    return Counter(
        (bytes(r.plan_ref), _opt(r.nomenclature_ref), _opt(r.request_ref), r.qty_pcs)
        for r in fetch_fact_brak(conn, PERIOD, as_of)
        if r.plan_ref is not None and r.qty_pcs > 0
    )


#: Правило REQ-2 одной строкой текста. Мутационное зондирование
#: (`test_fact_brak_mutations.py`) сужает по ней `match=`, чтобы краснело ИМЕННО это правило, а не
#: соседнее: находка ревью Ш9 — мутация, краснеющая не тем правилом, о целевом не доказывает ничего.
POPULATION_MISMATCH = "население блока разошлось с источником"


def assert_population_matches(  # type: ignore[no-untyped-def]
    conn, as_of, extra: str = "", extra_params: tuple[object, ...] = (), scope: str = "всё население"
) -> int:
    """REQ-2 как вызываемое правило: публикуемое население B2 равно населению источника.

    Вынесено из теста, чтобы мутационное зондирование проверяло ТО ЖЕ утверждение, а не свою копию
    его: копия разошлась бы с проверкой молча, и «красный» под мутацией перестал бы что-то говорить
    о работающей проверке. Возвращает размер устойчивого ядра — чтобы вызывающий тест мог
    убедиться, что оно непустое, а не принять вырождение за успех.
    """
    before = source_lines(conn, as_of, extra, extra_params)
    published = fetch_published(conn, as_of)
    after = source_lines(conn, as_of, extra, extra_params)

    core = before & after            # строки, устойчивые в обоих снимках источника
    widest = before | after          # самый богатый снимок: больше него блок давать не вправе
    if extra:                        # приёмочный случай — сравнение сужено тем же условием
        published = Counter({k: v for k, v in published.items() if k in widest})

    lost = core - published
    dupes = published - widest
    drift = sum((widest - core).values())

    assert not lost and not dupes, (
        f"B2 ФактБрак ({scope}): {POPULATION_MISMATCH} — "
        f"строк потеряно {sum(lost.values())}, размножено {sum(dupes.values())} "
        f"(устойчивое ядро {sum(core.values())} строк, дрейф загрузки {drift}). "
        f"Примеры потерянных: {[(k[0].hex()[:12], str(k[3])) for k in list(lost)[:3]]}; "
        f"размноженных: {[(k[0].hex()[:12], str(k[3])) for k in list(dupes)[:3]]}"
    )
    return sum(core.values())


def test_b2_covers_every_brak_line_exactly_once(conn, as_of) -> None:
    """REQ-2: население B2 равно населению источника — ни потери строки, ни размножения."""
    core = assert_population_matches(conn, as_of)
    if core == 0:
        pytest.skip(
            "В населении блока нет ни одной устойчивой строки `План.Товары` с "
            f"`КоличествоШтБрак > 0` на as_of={as_of} и периоде "
            f"{PERIOD.shipping_end1}..{PERIOD.shipping_end2} — сверять нечего, проверка "
            f"выродилась. Подберите период по запросу:\n{REPLACEMENT_QUERY}"
        )


def test_case_zs00374569_publishes_every_brak_line(conn, as_of) -> None:
    """REQ-1, автоматизируемая часть: население приёмочного плана в блоке равно населению источника.

    ## Что этот тест утверждает, а что нет — прямо

    Утверждает: по плану `4 320 521` публикуемое население B2 совпадает с независимым пересчётом
    построчно. **НЕ утверждает** «6 шт / 17,850 г» и не проходит полный путь публикации
    (`aggregate` → `build_report`): здесь вызывается только блок. Замер `6 / 17,850` и совпадение
    с эталоном по трём блокам — **ручные**, артефакт `out/otchet_zapusk_2026-06-01_e25a8fea.xlsx`
    и разведка `docs/task-spec-b12-faktbrak-lost-row.md`, п. 5-6.

    Жёсткое равенство `== 6 шт / 17,850 г` здесь утверждать НЕЛЬЗЯ — это ровно то «== 1С», которое
    докстринг модуля отвергает как измеритель возраста данных, а не дефекта. Живость случая
    закрепляется иначе: **порогом-полом** `EXPECTED_LINES` с громким `SKIP` ниже него (образец —
    `tests/integration/test_zaya_utv_fanout.py::_require_live_case`). Без него тест остался бы
    зелёным и на трёх строках из шести, подтверждая «все браки доходят до публикации» на трёх, —
    тихий зелёный под именем, обещающим шесть (найдено ревью Ш12, `must_fix` M1).

    Три канала вырождения разведены намеренно: плана нет / номер неуникален / случай сузился.
    Иначе умерший представитель, сменившийся номер и просевший состав читались бы одинаково.
    """
    plan = fetch_all(
        conn,
        "SELECT Ссылка AS ref FROM bigsoft5_bi_storage.dbo.[Документы.План] WHERE Номер = ?",
        (CASE_PLAN,),
    )
    if not plan:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ НЕ ПРОВЕРЕН: план {CASE_PLAN} не найден в `Документы.План` — "
            "представитель Ш12 умер. Это НЕ успех: проверка ничего не утверждает. Подберите "
            f"замену — план с несколькими строками брака в населении блока:\n{REPLACEMENT_QUERY}"
        )
    if len(plan) > 1:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ НЕ ПРОВЕРЕН: номер плана {CASE_PLAN} неуникален (строк "
            f"{len(plan)}) — брать `Ссылка` из произвольной строки нельзя, случай перестал "
            f"адресоваться номером. Подберите замену:\n{REPLACEMENT_QUERY}"
        )
    plan_ref = bytes(plan[0].ref)

    core = assert_population_matches(
        conn, as_of, extra="  AND pt.Ссылка = ?", extra_params=(plan_ref,),
        scope=f"приёмочный план {CASE_PLAN} / {CASE_REQUEST}",
    )
    if core < EXPECTED_LINES:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ ВЫРОДИЛСЯ: план {CASE_PLAN} ({CASE_REQUEST}) даёт {core} "
            f"устойчивых строк с браком вместо {EXPECTED_LINES} замеренных 2026-09-04 — план ушёл "
            f"из окна отгрузки, брак сошёл или план закрыт. Это НЕ успех и НЕ регресс: равенство "
            "населений на суженном составе ничего не говорит о полноте. Подберите замену тем же "
            f"признаком (несколько строк брака в одном плане):\n{REPLACEMENT_QUERY}"
        )
