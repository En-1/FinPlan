"""Обязательная сверка семантики регистра остатков заявок (REQ-3 / FR-011).

Проверяет: «сумма движений `РегистрыНакопления.ОстаткиЗаявок` на момент снимка `.Итоги` == значения
`.Итоги`». Смысл — не дать переключить источник остатков заявок на движения без доказательства, что
семантика регистра понята верно. Правило спецификации жёсткое: **не совпало → не внедрять**.

Замер 2026-08-04 (docs/data-freshness.md, раздел фичи 003): по общим ключам совпадение 52 929 из
53 719 (98,53 %), но движения содержат +43 762 ключа исторического хвоста, из-за чего нетто по
движениям 483 225 против 233 425 в снимке (2,07 ×). Поэтому источником остаётся `itogi`.

Результат печатается в отчёт о сверке: скрывать неполноту нельзя (принцип V).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import pyodbc

from src.config import onec_conventions
from src.db.connection import fetch_all
from src.db.cutoff import as_of_clause

logger = logging.getLogger("finplan")

_ITOGI = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок.Итоги]"
_MOVES = "bigsoft5_bi_storage.dbo.[РегистрыНакопления.ОстаткиЗаявок]"

_SQL = f"""
WITH mv AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШтЗаказ) AS zakaz, SUM(КоличествоШтКорректировка) AS korr,
           SUM(КоличествоШтСобрано) AS sobr, SUM(КоличествоШтОтправлено) AS otpr
    FROM {_MOVES}
    WHERE Активность = 0x01 AND AdmDeleted IS NULL{{cut}}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
),
it AS (
    SELECT Заявка AS req, Номенклатура AS nom, КлючиАналитики AS ka,
           SUM(КоличествоШтЗаказ) AS zakaz, SUM(КоличествоШтКорректировка) AS korr,
           SUM(КоличествоШтСобрано) AS sobr, SUM(КоличествоШтОтправлено) AS otpr
    FROM {_ITOGI}
    WHERE Период = ? AND AdmDeleted IS NULL
    GROUP BY Заявка, Номенклатура, КлючиАналитики
)
SELECT
    (SELECT COUNT(*) FROM it) AS keys_itogi,
    (SELECT COUNT(*) FROM mv) AS keys_moves,
    SUM(CASE WHEN mv.req IS NULL THEN 1 ELSE 0 END) AS missing_in_moves,
    SUM(CASE WHEN mv.req IS NOT NULL
                  AND mv.zakaz = it.zakaz AND mv.korr = it.korr
                  AND mv.sobr = it.sobr AND mv.otpr = it.otpr
             THEN 1 ELSE 0 END) AS exact,
    SUM(CASE WHEN mv.req IS NOT NULL
                  AND (mv.zakaz <> it.zakaz OR mv.korr <> it.korr
                       OR mv.sobr <> it.sobr OR mv.otpr <> it.otpr)
             THEN 1 ELSE 0 END) AS mismatched,
    CAST(SUM(it.zakaz - it.korr - it.sobr - it.otpr) AS numeric(38,3)) AS netto_itogi
FROM it
LEFT JOIN mv ON mv.req = it.req AND mv.nom = it.nom AND mv.ka = it.ka
"""

# Нетто по движениям — по ВСЕМ ключам, как и `netto_itogi` в запросе выше: сравнивать «положительные
# ключи движений» с «всеми ключами снимка» значило бы считать отношение на разных базах.
_NETTO_MOVES = f"""
SELECT CAST(SUM(netto) AS numeric(38,3)) AS netto_moves,
       SUM(CASE WHEN netto > 0 THEN 1 ELSE 0 END) AS keys_positive
FROM (
    SELECT SUM(КоличествоШтЗаказ - КоличествоШтКорректировка
               - КоличествоШтСобрано - КоличествоШтОтправлено) AS netto
    FROM {_MOVES}
    WHERE Активность = 0x01 AND AdmDeleted IS NULL{{cut}}
    GROUP BY Заявка, Номенклатура, КлючиАналитики
) g
"""


@dataclass(frozen=True)
class RequestBalancesCheck:
    """Результат сверки «движения на момент снимка == снимок»."""

    snapshot_vintage: datetime
    keys_itogi: int
    keys_moves: int
    exact: int
    mismatched: int
    missing_in_moves: int
    netto_itogi: Decimal
    netto_moves: Decimal

    @property
    def extra_in_moves(self) -> int:
        """Ключей, которых нет в снимке.

        Вычитается число ключей снимка, которые ЕСТЬ в движениях (`keys_itogi - missing_in_moves`),
        а не все ключи снимка: иначе величина занижалась бы ровно на `missing_in_moves`.
        """
        return max(0, self.keys_moves - (self.keys_itogi - self.missing_in_moves))

    @property
    def exact_share(self) -> float:
        return self.exact / self.keys_itogi if self.keys_itogi else 0.0

    @property
    def netto_ratio(self) -> float:
        return float(self.netto_moves / self.netto_itogi) if self.netto_itogi else 0.0

    @property
    def moves_are_safe_source(self) -> bool:
        """Можно ли переключать источник на движения (FR-011).

        Требуется совпадение и по значениям, и **по составу**: лишние ключи в движениях означают, что
        нетто вырастет, — именно это и наблюдалось (2,07 ×).
        """
        return self.mismatched == 0 and self.missing_in_moves == 0 and self.extra_in_moves == 0

    def render(self) -> str:
        verdict = (
            "движения можно использовать как источник"
            if self.moves_are_safe_source
            else "движения как источник НЕ применять (правило REQ-3 «не совпало → не внедрять»)"
        )
        return "\n".join(
            [
                "=== Сверка семантики регистра остатков заявок (REQ-3) ===",
                f"момент снимка .Итоги     : {self.snapshot_vintage:%Y-%m-%d %H:%M:%S}",
                f"ключей в .Итоги          : {self.keys_itogi}",
                f"ключей в движениях       : {self.keys_moves} (лишних: {self.extra_in_moves})",
                f"совпало точно            : {self.exact} ({self.exact_share:.2%})",
                f"расходится по значениям  : {self.mismatched}",
                f"нет в движениях          : {self.missing_in_moves}",
                f"нетто .Итоги / движения  : {self.netto_itogi} / {self.netto_moves}"
                f" ({self.netto_ratio:.2f} ×)",
                f"вывод                    : {verdict}",
            ]
        )


def check_request_balances(
    conn: pyodbc.Connection, snapshot_vintage: datetime
) -> RequestBalancesCheck:
    """Сверить агрегат движений на момент снимка `.Итоги` со значениями снимка (FR-011)."""
    row = fetch_all(conn, _SQL.format(cut=as_of_clause(snapshot_vintage, "")), (onec_conventions.SENTINEL_PERIOD_SQL,))[0]
    netto_row = fetch_all(conn, _NETTO_MOVES.format(cut=as_of_clause(snapshot_vintage, "")))[0]
    result = RequestBalancesCheck(
        snapshot_vintage=snapshot_vintage,
        keys_itogi=int(row.keys_itogi or 0),
        keys_moves=int(row.keys_moves or 0),
        exact=int(row.exact or 0),
        mismatched=int(row.mismatched or 0),
        missing_in_moves=int(row.missing_in_moves or 0),
        netto_itogi=Decimal(row.netto_itogi or 0),
        netto_moves=Decimal(netto_row.netto_moves or 0),
    )
    logger.info(
        "Сверка REQ-3: точных %d/%d (%.2f%%), расходится %d, нет в движениях %d, лишних %d, "
        "нетто %s/%s (%.2f×) → движения %s",
        result.exact, result.keys_itogi, result.exact_share * 100, result.mismatched,
        result.missing_in_moves, result.extra_in_moves, result.netto_itogi, result.netto_moves,
        result.netto_ratio, "применимы" if result.moves_are_safe_source else "НЕ применимы",
    )
    return result
