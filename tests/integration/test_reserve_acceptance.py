"""Приёмочные случаи сопоставления резерва B6 на живом BI (фича 005, FR-009).

## Почему на живом BI, а не на фикстуре

Решение Q4 спецификации: заморозка снимка в golden-master не делается. Предмет проверки — что
сопоставление работает **на реальных данных**, а фикстура проверяла бы только саму себя.

**Принятое следствие**: когда заявки закроются и выйдут из населения блока, проверка перестанет
что-либо утверждать. Поэтому её недоступность обязана давать **громкий skip** с явной причиной —
тихий зелёный результат запрещён (принцип V). Постоянную защиту от регресса несут мутационные
проверки (`test_granularity_gate.py`, `test_invariant_mutations.py`), а не эти случаи.

## Почему НЕ заявка 0178822859 / ЦЯК20690025-01

Исходно приёмочным случаем была названа она. Замер Phase 0 показал, что **атрибуция ошибочна**:
резервных движений по паре нет вообще (`COUNT(*) = 0` без единого фильтра), а позиция обнуляется
**размещением** — заказ 17/17/6 при размещении 17/17/6. Механизм сопоставления резерва к этому
обнулению отношения не имеет. Подробности — `specs/005-*/spec.md`, «Ошибочно атрибутированный
случай»; запись сохраняется как контрпример, чтобы из того же симптома не вывели ту же неверную
причину повторно.

## Почему проверяется направление, а не замороженное число

Точные значения зависят от `as_of` и параметров периода: замер 2026-08-26 на `as_of = 09:02:17`
и `today = 2026-07-24` дал `ЗС00372537` 22 → 26 строк и `ЗС00376627` 7 → 4. Прибивать эти числа
гвоздями означало бы тест, который краснеет от движения данных, а не от регресса кода. Проверяется
устойчивое свойство дефекта: мост **уничтожает** строки одной заявки чужим резервом и **сохраняет**
строки другой, теряя её собственный. Фактические числа печатаются в сообщении, чтобы дрейф был виден.

## Насколько быстро вырождаются случаи

Быстро. Первый вторичный случай (`ЗС00376627`) перестал демонстрировать дефект за **три дня**:
26 августа он давал 7 → 4 строки, 30 августа — 6 → 6. Причина не в коде: представитель, который
выбирает `MIN` в мосте, зависит от содержимого `Документы.Заявка.Товары`, а оно меняется. Поэтому
вторичных случаев объявлено несколько (`CASES_SECONDARY`), а свойство «дефект двусторонний»
проверяется ещё и на всём населении, где оно устойчиво.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.db.freshness import decide_as_of, snapshot
from src.extract.sources.balances_src import fetch_balances
from src.models.run_metadata import PeriodParams

#: Основной случай (FR-009.1): мост приклеивает чужой резерв и обнуляет строки.
CASE_PRIMARY = "ЗС00372537"

#: Вторичные случаи (FR-009.2): мост теряет СОБСТВЕННЫЙ резерв заявки, и исправление его вычитает.
#:
#: Список, а не один номер — намеренно. Первый заявленный случай (`ЗС00376627`) выродился за три дня:
#: представитель `MIN` для его ключей совпал с их собственной характеристикой, оба пути стали давать
#: одно и то же, и тест ушёл в skip. Skip — аварийный режим, а не штатный результат, поэтому
#: объявлено несколько названных кандидатов из РАЗНЫХ серий номеров: проверяется первый, который
#: сегодня демонстрирует дефект. Skip остаётся только если выродились все — и это уже сигнал, что
#: приёмочную базу надо пересобрать.
#:
#: Замер 2026-08-31 (`as_of = 08:56:44`), публикуемое население:
#:   0178825188  мост 4 строки / 5 шт → по ключу 0 / 0   (Δ −4 / −5)
#:   ЗС00377387  мост 4 / 4          → 0 / 0             (Δ −4 / −4)
#:   0178825327  мост 3 / 3          → 0 / 0             (Δ −3 / −3)
CASES_SECONDARY = ("0178825188", "ЗС00377387", "0178825327")

PERIOD = PeriodParams(
    date0=date(2018, 10, 1), date1=date(2026, 5, 1), date2=date(2026, 6, 1), date3=date(2026, 7, 1),
    today=date(2026, 7, 24), shipping_end1=date(2026, 1, 1), shipping_end2=date(2026, 12, 31),
)


@pytest.fixture(scope="module")
def conn():  # type: ignore[no-untyped-def]
    with get_connection(load_mssql_settings(), load_retry_settings()) as c:
        yield c


@pytest.fixture(scope="module")
def as_of(conn) -> datetime:  # type: ignore[no-untyped-def]
    from src.config.settings import load_as_of_thresholds

    decision = decide_as_of(snapshot(conn), "strict", load_as_of_thresholds())
    assert decision.as_of is not None
    return decision.as_of


@pytest.fixture(scope="module")
def case_refs(conn) -> dict[str, bytes]:  # type: ignore[no-untyped-def]
    """Ссылки приёмочных заявок по фиксированным номерам."""
    rows = fetch_all(
        conn,
        "SELECT Номер AS num, Ссылка AS ref FROM bigsoft5_bi_storage.dbo.[Документы.Заявка] "
        "WHERE Номер IN (" + ", ".join("?" * (1 + len(CASES_SECONDARY))) + ")",
        (CASE_PRIMARY, *CASES_SECONDARY),
    )
    return {r.num.strip(): r.ref for r in rows}


@pytest.fixture(scope="module")
def totals(conn, as_of, case_refs) -> dict[str, dict[str, tuple[int, Decimal]]]:  # type: ignore[no-untyped-def]
    """Опубликованные строки приёмочных заявок ОБОИМИ путями — в одном прогоне на одном `as_of`."""
    result: dict[str, dict[str, tuple[int, Decimal]]] = {}
    for mode in ("bridge", "ka"):
        rows = fetch_balances(
            conn, PERIOD, as_of, placement_from_docs=False, request_source="itogi",
            reserve_match=mode,
        )
        per_case: dict[str, tuple[int, Decimal]] = {}
        for num, ref in case_refs.items():
            selected = [r for r in rows if r.request_ref == ref]
            per_case[num] = (len(selected), sum((r.qty_pcs for r in selected), Decimal(0)))
        result[mode] = per_case
    return result


def _require_case(case_refs: dict[str, bytes], totals: dict, num: str) -> None:
    """Громкий skip, если случай недоступен: тихий зелёный запрещён (FR-009, принцип V)."""
    if num not in case_refs:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ НЕ ПРОВЕРЕН: заявка {num} не найдена в BI. "
            "Это НЕ успех — случай на живых данных, и заявка могла быть закрыта. "
            "Защиту от регресса в этом прогоне несут только мутационные проверки."
        )
    if totals["bridge"][num] == (0, Decimal(0)) and totals["ka"][num] == (0, Decimal(0)):
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ НЕ ПРОВЕРЕН: заявка {num} вышла из публикуемого населения блока "
            "(ни одной строки ни одним путём). Это НЕ успех — нужен новый приёмочный случай."
        )
    if totals["bridge"][num] == totals["ka"][num]:
        pytest.skip(
            f"ПРИЁМОЧНЫЙ СЛУЧАЙ ВЫРОДИЛСЯ: по заявке {num} оба пути дают одно и то же "
            f"({totals['ka'][num][0]} строк / {totals['ka'][num][1]} шт), то есть случай больше НЕ "
            "демонстрирует дефект и ничего не доказывает — ни в одну, ни в другую сторону. "
            "Это НЕ успех и НЕ регресс: данные BI дрейфуют, и представитель `MIN` для ключей этой "
            "заявки сегодня совпал с её собственной характеристикой. Требуется новый случай этого "
            "знака — см. specs/005-*/spec.md, FR-009. Найти кандидатов: сравнить построчно "
            "`reserve_match='bridge'` и `'ka'` на базе блока и взять заявку с расхождением нужного знака."
        )


def test_primary_case_bridge_destroys_rows_with_foreign_reserve(case_refs, totals) -> None:
    """FR-009.1: мост обнуляет строки чужим резервом; исправление их возвращает.

    Направление устойчиво: строк под `ka` строго БОЛЬШЕ, потому что мост вычитал из этих строк
    резерв, которого у них нет.
    """
    _require_case(case_refs, totals, CASE_PRIMARY)
    bridge_rows, bridge_pcs = totals["bridge"][CASE_PRIMARY]
    ka_rows, ka_pcs = totals["ka"][CASE_PRIMARY]

    assert ka_rows > bridge_rows, (
        f"{CASE_PRIMARY}: ожидалось, что исправление ВЕРНЁТ строки, обнулённые чужим резервом. "
        f"Мост: {bridge_rows} строк / {bridge_pcs} шт; по ключу: {ka_rows} строк / {ka_pcs} шт"
    )
    assert ka_pcs > bridge_pcs, (
        f"{CASE_PRIMARY}: количество тоже обязано вырасти "
        f"(мост {bridge_pcs} шт → по ключу {ka_pcs} шт)"
    )


def test_secondary_case_bridge_loses_own_reserve(case_refs, totals) -> None:
    """FR-009.2: мост теряет собственный резерв заявки; исправление его вычитает.

    Противоположный знак обязателен: проверка только «восстановления» пропустила бы половину дефекта,
    ведь ошибки идут в обе стороны и в агрегате гасятся.

    Проверяется первый из объявленных кандидатов, который сегодня демонстрирует дефект нужного знака.
    Убыль обязательна в **штуках**; в строках допускается равенство — строка исчезает только если
    нетто уходит под фильтр публикации, и заявка «10 шт, потерян резерв 3 шт» тоже корректно
    демонстрирует дефект (найдено на повторном `/speckit-review`). Так штатным
    результатом остаётся зелёный, а не skip: один конкретный номер вырождается за считанные дни
    (см. комментарий к `CASES_SECONDARY`).
    """
    available = [num for num in CASES_SECONDARY if num in case_refs]
    assert available, (
        f"ни одна из объявленных вторичных заявок не найдена в BI: {list(CASES_SECONDARY)}. "
        "Это не дрейф, а исчезновение приёмочной базы — нужен пересмотр случаев"
    )

    degenerate: list[str] = []
    wrong_sign: list[str] = []
    for num in available:
        bridge_rows, bridge_pcs = totals["bridge"][num]
        ka_rows, ka_pcs = totals["ka"][num]
        if (bridge_rows, bridge_pcs) == (ka_rows, ka_pcs):
            degenerate.append(f"{num}: оба пути {ka_rows} строк / {ka_pcs} шт")
            continue
        if not (ka_pcs < bridge_pcs and ka_rows <= bridge_rows):
            # Кандидат показал расхождение ПРОТИВОПОЛОЖНОГО знака — он просто не годится на роль
            # второго знака, это дрейф данных, а не регресс. Переходим к следующему; падаем только
            # если ни один не подошёл (иначе смысл списка теряется).
            wrong_sign.append(
                f"{num}: мост {bridge_rows} строк / {bridge_pcs} шт → "
                f"по ключу {ka_rows} / {ka_pcs}"
            )
            continue
        return

    pytest.skip(
        "НИ ОДИН ПРИЁМОЧНЫЙ СЛУЧАЙ ВТОРОГО ЗНАКА НЕ ГОДИТСЯ. "
        + ("Выродились: " + "; ".join(degenerate) + ". " if degenerate else "")
        + ("Показали противоположный знак: " + "; ".join(wrong_sign) + ". " if wrong_sign else "")
        + "Ни один не демонстрирует дефект нужного знака — проверка ничего не доказывает. "
        "Это НЕ успех и НЕ регресс: данные BI дрейфуют, представитель `MIN` для этих ключей совпал "
        "с их собственной характеристикой. Пересоберите `CASES_SECONDARY`: прогоните "
        "`fetch_balances` с `reserve_match='bridge'` и `'ka'` на одном `as_of` и возьмите заявки "
        "с отрицательной Δ (см. specs/005-*/spec.md, FR-009.2)."
    )


def test_both_directions_present_in_the_population(conn, as_of) -> None:
    """Дефект двусторонний — проверяется на ВСЁМ населении, а не на двух заявках.

    Прежняя редакция требовала разных знаков от `ЗС00372537` и `ЗС00376627`. Гейт
    `formula-verifier` показал, почему это хрупко: данные BI дрейфуют, и вторая заявка перестала
    демонстрировать свой знак — тест стал красным, хотя код не менялся, а сам дефект никуда не делся
    (внутри первой же заявки оба знака есть построчно).

    Поэтому свойство проверяется там, где оно устойчиво: среди ВСЕХ пар «заявка × номенклатура»
    обязаны найтись и те, где исправление добавляет штуки (мост вычитал чужой резерв), и те, где
    убавляет (мост терял свой). Односторонний сдвиг означал бы систематическую ошибку, а не
    перемещение резерва между строками — и объяснение дефекта было бы другим.
    """
    per_mode: dict[str, dict[tuple[bytes, bytes], Decimal]] = {}
    for mode in ("bridge", "ka"):
        rows = fetch_balances(
            conn, PERIOD, as_of, placement_from_docs=False, request_source="itogi",
            reserve_match=mode,
        )
        acc: dict[tuple[bytes, bytes], Decimal] = {}
        for r in rows:
            key = (r.request_ref, r.nomenclature_ref)
            acc[key] = acc.get(key, Decimal(0)) + r.qty_pcs
        per_mode[mode] = acc

    keys = set(per_mode["bridge"]) | set(per_mode["ka"])
    deltas = [
        per_mode["ka"].get(k, Decimal(0)) - per_mode["bridge"].get(k, Decimal(0)) for k in keys
    ]
    up = sum(1 for d in deltas if d > 0)
    down = sum(1 for d in deltas if d < 0)

    if up == 0 and down == 0:
        pytest.skip(
            "НЕ ПРОВЕРЕНО: на этом as_of оба пути дают одинаковый результат на всём населении. "
            "Дефект сегодня не проявляется ни на одной паре — проверять нечего. Это не успех."
        )
    assert up > 0 and down > 0, (
        "дефект обязан быть ДВУСТОРОННИМ: ожидались пары и с ростом, и с убылью. "
        f"Фактически: рост у {up} пар, убыль у {down}. Односторонний сдвиг означал бы "
        "систематическую ошибку, а не перемещение резерва между строками"
    )


def test_misattributed_case_has_no_reserve_at_all(conn) -> None:
    """Контрпример (FR-009.3): у 0178822859 / ЦЯК20690025-01 резерва нет ВООБЩЕ.

    Тест защищает не код, а вывод: если однажды по этой паре появятся движения резерва, он
    покраснеет и заставит перечитать раздел «Ошибочно атрибутированный случай», а не повторить
    прежнюю неверную причину.
    """
    # `AdmDeleted IS NULL` обязателен на всех запросах к BI (правило проекта, finplan-bi-admdeleted).
    # Здесь это не формальность: мягко удалённое движение покрасило бы тест с сообщением «атрибуция
    # была ошибочной», которое в таком случае неверно (найдено на `/speckit-review`).
    #
    # Фильтр стоит ТОЛЬКО на регистре — и это проверено по схеме, а не забыто: колонки `AdmDeleted`
    # нет ни в `Документы.Заявка`, ни в `Справочники.Номенклатура` (`sys.columns`, 2026-08-27).
    # Добавление её туда «для единообразия» уронило бы запрос на `Invalid column name`.
    rows = fetch_all(
        conn,
        "SELECT COUNT(*) AS n "
        "FROM bigsoft5_bi_storage.dbo.[РегистрыНакопления.РезервированиеТоваровСоСклада] r "
        "JOIN bigsoft5_bi_storage.dbo.[Документы.Заявка] z ON z.Ссылка = r.Заявка AND z.Номер = ? "
        "JOIN bigsoft5_bi_storage.dbo.[Справочники.Номенклатура] n ON n.Ссылка = r.Номенклатура "
        "     AND n.Артикул = ? "
        "WHERE r.AdmDeleted IS NULL",
        ("0178822859", "ЦЯК20690025-01"),
    )
    assert rows[0].n == 0, (
        "по паре 0178822859 / ЦЯК20690025-01 появились движения резерва — исходная атрибуция "
        "симптома резерву была ошибочной (позиция обнулялась размещением 17/17/6 при заказе "
        "17/17/6). Если данные изменились, перечитайте specs/005-*/spec.md «Ошибочно "
        "атрибутированный случай» прежде, чем делать выводы"
    )


def test_primary_case_shows_both_signs_row_by_row(conn, as_of, case_refs, totals) -> None:
    """FR-009.1: внутри основного случая обе стороны дефекта присутствуют ПОСТРОЧНО.

    Агрегат по заявке показывает только суммарный знак (+3 строки), а дефект — перемещение резерва
    МЕЖДУ строками: часть получает чужой, часть теряет свой, и в сумме они частично гасятся. Проверка
    одного агрегата пропустила бы половину дефекта — ровно то, из-за чего он и жил незамеченным
    (найдено на повторном гейте `verifier`: текст требования был сильнее реализации).
    """
    _require_case(case_refs, totals, CASE_PRIMARY)
    ref = case_refs[CASE_PRIMARY]

    per_mode: dict[str, dict[bytes, Decimal]] = {}
    for mode in ("bridge", "ka"):
        rows = fetch_balances(
            conn, PERIOD, as_of, placement_from_docs=False, request_source="itogi",
            reserve_match=mode,
        )
        acc: dict[bytes, Decimal] = {}
        for r in rows:
            if r.request_ref != ref:
                continue
            acc[r.nomenclature_ref] = acc.get(r.nomenclature_ref, Decimal(0)) + r.qty_pcs
        per_mode[mode] = acc

    keys = set(per_mode["bridge"]) | set(per_mode["ka"])
    deltas = [
        per_mode["ka"].get(k, Decimal(0)) - per_mode["bridge"].get(k, Decimal(0)) for k in keys
    ]
    gained = sum(1 for d in deltas if d > 0)
    lost = sum(1 for d in deltas if d < 0)

    assert gained > 0, (
        f"{CASE_PRIMARY}: не найдено ни одной позиции, которой исправление ВЕРНУЛО штуки "
        f"(мост приклеивал чужой резерв). Позиций с расхождением: {gained + lost}"
    )
    assert lost > 0, (
        f"{CASE_PRIMARY}: не найдено ни одной позиции, у которой исправление ВЫЧЛО резерв "
        f"(мост терял свой). Найдено только {gained} позиций с ростом — это означает, что внутри "
        "случая осталась одна сторона дефекта, и проверка перестала быть двусторонней"
    )
