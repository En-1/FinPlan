"""A/B на живом BI: `rt.AdmDeleted IS NULL` в `RESERVATIONS_QUERY` — окно 102, REQ-1 и REQ-2.

## Зачем отдельный прогон к БД

Мутационная проверка в наборе кода (`tests/unit/test_admdeleted_gate.py`) доказывает, что снятие
фильтра краснеет. Она НЕ говорит, сколько ключей это меняет и куда двигает публикуемые числа — а
именно этого не было измерено ни разу за всю историю дефекта.

## Почему A/B, а не «сегодня против вчера»

BI переписывает значения фактовых строк на месте, не меняя `AdmInserted`/`AdmUpdated`: вчерашнее
число измеряет дрейф, а не эффект правки. За двое суток замер сдвинулся с 5 722 288 / 1 156 ключей
(Ш10, 03.09) до 5 723 588 / 1 153 (05.09) — механизм тот же, числа другие. Поэтому обе стороны
снимаются в ОДНОМ прогоне, на ОДНОМ `as_of`, из одного соединения, и оба текста — ПРОДУКТИВНЫЕ:
«после» собирается `build_reservations_sql`, «до» получается снятием фильтра из него же.

## Почему сравнение делает сервер, а не Python

Множества здесь по 5,7 млн ключей: вычитывание их в память занимало больше 13 минут и делало набор
данных непрогоняемым. `EXCEPT` сравнивает ПОСТРОЧНО — это не агрегатная сверка, в которой ошибки
могут погасить друг друга: счёт берётся уже от разности множеств, а не от сумм по ним.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from src.config.settings import load_mssql_settings, load_retry_settings
from src.db.connection import fetch_all, get_connection
from src.db.freshness import decide_as_of, snapshot
from src.extract.reservations import (
    RESERVATIONS_QUERY,
    apply_reservations,
    build_reservations_sql,
)
from src.extract.requests import RequestsFilter, extract_requests

pytestmark = pytest.mark.data_dependent

FILTER = " AND rt.AdmDeleted IS NULL"

#: Ключи, у которых ВСЕ строки табличной части мягко удалены, — то есть ровно те, что убирает правка.
#: Считается независимо от обеих сторон A/B: сравнение двух множеств говорит, что они различаются, но
#: не ПОЧЕМУ.
DEAD_ONLY_KEYS = """
SELECT rt.Заявка AS request_ref, rt.Номенклатура AS nomenclature_ref
FROM bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада.Товары] rt
JOIN bigsoft5_bi_storage.dbo.[Документы.РезервированиеТоваровСоСклада] r ON r.Ссылка = rt.Ссылка
WHERE r.Проведен = 0x01
GROUP BY rt.Заявка, rt.Номенклатура
HAVING SUM(CASE WHEN rt.AdmDeleted IS NULL THEN 1 ELSE 0 END) = 0
"""

#: Период сверки — только чтобы у населения заявок была граница; на резерв он не влияет.
PERIOD_DATE1 = date(2026, 6, 1)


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
def sides(as_of: datetime) -> tuple[str, str]:
    """Обе стороны A/B из ОДНОГО продуктивного текста на одном `as_of`."""
    after = build_reservations_sql(as_of)
    before = after.replace(FILTER, "", 1)
    assert before != after, "снятие фильтра не применилось — A/B сравнивал бы текст сам с собой"
    return before, after


def _count(conn, sql: str) -> int:  # type: ignore[no-untyped-def]
    return int(fetch_all(conn, f"SELECT COUNT(*) AS n FROM (\n{sql}\n) x")[0].n)


def _keys(conn, sql: str) -> set[tuple[bytes, bytes]]:  # type: ignore[no-untyped-def]
    return {(bytes(r.request_ref), bytes(r.nomenclature_ref)) for r in fetch_all(conn, sql)}


def test_the_filter_removes_exactly_the_keys_without_live_rows(conn, as_of, sides) -> None:  # type: ignore[no-untyped-def]
    """REQ-1. Разность множеств совпадает с ключами без живых строк — ни лишних, ни недоубранных."""
    before, after = sides

    n_before = _count(conn, before)
    n_after = _count(conn, after)
    added = _count(conn, f"{after}\nEXCEPT\n{before}")
    removed_not_dead = _count(conn, f"({before}\nEXCEPT\n{after})\nEXCEPT\n{DEAD_ONLY_KEYS}")
    dead_not_removed = _count(conn, f"{DEAD_ONLY_KEYS}\nEXCEPT\n({before}\nEXCEPT\n{after})")

    assert added == 0, f"правка обязана только сужать множество ключей, а добавила {added}"

    removed = n_before - n_after
    if removed == 0:
        pytest.skip(
            "ВЫРОЖДЕНИЕ ЖИВОГО СЛУЧАЯ: в BI сейчас нет ни одного ключа, существующего только "
            "мягко удалёнными строками, поэтому A/B нечего показать. Это НЕ «правка не нужна» — "
            "механизм доказан мутацией в наборе кода "
            "(tests/unit/test_admdeleted_gate.py::test_the_reservations_filter_is_proven_red). "
            "Найти замену: выполнить запрос из константы DEAD_ONLY_KEYS этого модуля; непустой "
            "результат означает, что живой случай вернулся."
        )

    # Равенство в обе стороны, а не включение: «убрали не меньше» допускало бы, что вместе с
    # мёртвыми ключами исчезли живые, а «убрали не больше» — что часть мёртвых осталась.
    assert removed_not_dead == 0, f"убрано {removed_not_dead} ключей, у которых живые строки ЕСТЬ"
    assert dead_not_removed == 0, f"{dead_not_removed} ключей без живых строк остались в результате"
    print(
        f"A/B резерва на as_of={as_of.isoformat()}: ключей до {n_before}, после {n_after}, "
        f"убрано {removed}"
    )


def test_the_effect_on_published_numbers_is_named(conn, as_of, sides) -> None:  # type: ignore[no-untyped-def]
    """REQ-2. Эффект на публикуемые числа назван числом — он НУЛЕВОЙ, и это измерено.

    Разбор кода (окно 102): единственный потребитель `has_reservation` — конвейер `RequestLine`, и
    дальше поля не читает никто. Утверждение здесь — не пересказ разбора, а измерение: на ОДНОМ
    населении заявок сравниваются два результата `apply_reservations` с разными множествами ключей.

    ## Что здесь измеряется, а что было бы истинно по построению

    `apply_reservations` не добавляет и не удаляет строк и не трогает количеств — он ставит булев
    признак. Поэтому `rows_delta == 0` и `qty_delta == 0` **истинны по построению** конвейера
    `RequestLine`: их зелёный говорит «функция не сделала того, чего не умеет», а не «эффекта нет».
    Содержательная величина одна — `flipped`, число строк, у которых признак ДЕЙСТВИТЕЛЬНО
    поменялся; до окна 103 она вычислялась, печаталась и не утверждалась (замер окна 102: 26 из
    234 033). Тест был зелёным и при `flipped == 0`, то есть при полностью выродившемся случае.

    Теперь `flipped > 0` утверждается, а ноль даёт ГРОМКИЙ `skip`: разность ключей непуста
    (проверено выше), но ни одна публикуемая строка её не видит — измерять эффект не на чем, и это
    не успех.

    Область измерения объявлена честно: сравниваются два результата `apply_reservations` — конвейер
    `RequestLine`, а НЕ строки `#таб` и не сводная захвата. Про них этот тест не утверждает ничего.
    """
    before, after = sides
    removed = _keys(conn, f"{before}\nEXCEPT\n{after}")
    if not removed:
        pytest.skip("ВЫРОЖДЕНИЕ ЖИВОГО СЛУЧАЯ — тот же случай и та же инструкция, что в тесте выше.")

    requests = extract_requests(conn, RequestsFilter(date1=PERIOD_DATE1), as_of)
    assert requests, "население заявок пусто — измерять эффект не на чем"

    # Две стороны на одном населении: «до» — ключи, которых после правки не будет; «после» — их нет.
    published_before = apply_reservations(requests, removed)
    published_after = apply_reservations(requests, set())

    flipped = sum(
        1 for a, b in zip(published_after, published_before, strict=True)
        if a.has_reservation != b.has_reservation
    )
    rows_delta = len(published_after) - len(published_before)
    qty_delta = sum(r.qty_pcs for r in published_after) - sum(r.qty_pcs for r in published_before)

    if flipped == 0:
        pytest.skip(
            f"ЭФФЕКТ НЕ ИЗМЕРЕН: убрано {len(removed)} ключей резерва, но ни у одной из "
            f"{len(requests)} публикуемых строк заявок признак has_reservation не поменялся. "
            "Это НЕ «эффект нулевой» — это «мерить нечего»: тождества rows_delta/qty_delta ниже "
            "истинны по построению `apply_reservations` и подтвердили бы что угодно. Найти "
            "замену: убранные ключи обязаны пересекаться с населением заявок — расширьте окно "
            "PERIOD_DATE1 этого модуля или проверьте, что extract_requests возвращает те же "
            "заявки, к которым относятся ключи из DEAD_ONLY_KEYS."
        )

    # Тождества, а не измерения: `apply_reservations` строк не добавляет и количеств не трогает.
    # Держатся как страховка от смены контракта функции — но доказательная сила у `flipped` выше.
    assert rows_delta == 0, f"число публикуемых строк изменилось на {rows_delta}"
    assert qty_delta == 0, f"публикуемое количество изменилось на {qty_delta}"
    print(
        f"Эффект на публикуемые числа: дельта строк {rows_delta}, дельта количества {qty_delta}; "
        f"признак has_reservation меняют {flipped} строк заявок из {len(requests)} "
        f"(ключей резерва убрано {len(removed)})"
    )


def test_the_productive_query_carries_the_filter() -> None:
    """Страховка от расхождения: A/B снимает фильтр с ПРОДУКТИВНОГО текста, а не со своей копии."""
    assert FILTER in RESERVATIONS_QUERY
