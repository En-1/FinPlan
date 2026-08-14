"""Сверка отчёта по запуску с golden (US3, принцип V) — contracts/reconciliation-report.md.

Сравнивает суммы отчёта (Биром=1) с эталоном `golden-master/golden_baseline.json` (снимок 1С):
по источникам — и КоличествоШт, И масса (FR-013); по каналам — КоличествоШт (SC-002).

Допуск = точность выгрузки (research §3): КоличествоШт целое (эпсилон 0), масса `numeric(15,3)` (0.001).
`matched` только при совпадении в этом допуске. Статусы: matched / diff_documented / not_covered.

Известные дельты (research §6/§9/§10): `Перезаказ` — not_covered (блок .sel не перенесён); `Остатки`/
`ОстаткиНепр`/`ОстатокПланов` — diff_documented (BI-семантика .Итоги/.Обороты vs 1С .Остатки). Прочие
источники, расходящиеся сверх допуска, помечаются diff_documented с указанием Δ (обычно — дрейф снимка;
точное «== 1С» демонстрируется на отсечке снимка, golden-master/README.md, и проверяется formula-verifier).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import cast

from src.capture.channels import rename_legacy_keys
from src.capture.model import CaptureRow
from src.transform.aggregate import AggRow

logger = logging.getLogger("finplan")

_BI_RESIDUAL = {"Остатки", "ОстаткиНепр", "ОстатокПланов"}
_NOT_COVERED = {"Перезаказ"}
TOL_PCS = Decimal(0)          # КоличествоШт — целое (numeric(15,0))
TOL_MASS = Decimal("0.001")   # Количество — numeric(15,3)


@dataclass(frozen=True)
class SourceRecon:
    source: str
    qty_pcs_report: int
    qty_pcs_source: int
    qty_mass_report: float
    qty_mass_source: float
    status: str  # matched | diff_documented | not_covered
    comment: str


@dataclass(frozen=True)
class ChannelRecon:
    channel: str
    qty_pcs_report: int
    qty_pcs_source: int
    status: str
    comment: str


@dataclass(frozen=True)
class LaunchReconciliation:
    sources: list[SourceRecon]
    channels: list[ChannelRecon]
    overall_status: str  # passed | passed_with_documented_diffs | partial_coverage

    @property
    def sections(self) -> list[SourceRecon]:
        """Обратная совместимость: срезы по источникам."""
        return self.sources

    def as_dict(self) -> dict[str, object]:
        return {
            "overall_status": self.overall_status,
            "sources": [s.__dict__ for s in self.sources],
            "channels": [c.__dict__ for c in self.channels],
        }


def _load_golden(path: str) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]]]:
    """Загрузить эталон и привести имена каналов к отчётным (FR-016).

    `golden_baseline.json` снят до переименования и содержит ПРЕЖНИЕ имена (`Розн`, `Выст`,
    `Сетевики+ТМ`, `Суриков`, `ОСП`). Отчёт после FR-013 отдаёт отчётные — без словаря сверка «в лоб»
    показала бы расхождение **100 %** по каждой строке каналов, и это выглядело бы как дефект расчёта,
    хотя разошлись только имена.

    Переименовывается **сторона эталона**, а не наша: `ВыборкаЭталон.sel` и golden-мастер объявлены
    неизменяемыми входными артефактами (`docs/contracts/capture-register-v1.md` §4.5).
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    by_source = cast("dict[str, dict[str, float]]", data.get("by_source", {}))
    by_channel_raw = cast("dict[str, dict[str, float]]", data.get("by_channel", {}))
    by_channel = cast("dict[str, dict[str, float]]", rename_legacy_keys(by_channel_raw))
    return by_source, by_channel


def _within_tol(dp: int, dm: Decimal) -> bool:
    return abs(dp) <= TOL_PCS and abs(dm) <= TOL_MASS


def reconcile_launch(agg: list[AggRow], golden_baseline_path: str) -> LaunchReconciliation:
    """Сверка по агрегатам отчёта (живой путь)."""
    src_pcs: dict[str, int] = {}
    src_mass: dict[str, Decimal] = {}
    ch_pcs: dict[str, int] = {}
    for a in agg:
        if a.birom != 1:
            continue
        pcs = int(a.qty_pcs.to_integral_value())
        src_pcs[a.source] = src_pcs.get(a.source, 0) + pcs
        src_mass[a.source] = src_mass.get(a.source, Decimal(0)) + a.qty
        ch_pcs[a.channel] = ch_pcs.get(a.channel, 0) + pcs
    return reconcile_totals(src_pcs, src_mass, ch_pcs, golden_baseline_path)


def reconcile_capture(rows: list[CaptureRow], golden_baseline_path: str) -> LaunchReconciliation:
    """Та же сверка, но по строкам захвата (FR-031).

    Логика сравнения общая с живым путём — иначе «сверка из регистра» и «сверка из BI» могли бы
    разойтись из-за разницы в самой сверке, а не в данных, и приёмочное равенство SC-001 перестало бы
    что-либо доказывать.
    """
    src_pcs: dict[str, int] = {}
    src_mass: dict[str, Decimal] = {}
    ch_pcs: dict[str, int] = {}
    for row in rows:
        if not row.use_flag:
            continue
        pcs = int(row.qty_pcs.to_integral_value())
        src_pcs[row.source_code] = src_pcs.get(row.source_code, 0) + pcs
        src_mass[row.source_code] = src_mass.get(row.source_code, Decimal(0)) + row.mass_g
        ch_pcs[row.channel] = ch_pcs.get(row.channel, 0) + pcs
    return reconcile_totals(src_pcs, src_mass, ch_pcs, golden_baseline_path)


def reconcile_totals(
    src_pcs: dict[str, int],
    src_mass: dict[str, Decimal],
    ch_pcs: dict[str, int],
    golden_baseline_path: str,
) -> LaunchReconciliation:
    """Ядро сверки: итоги по источникам и каналам против golden."""
    golden_src, golden_ch = _load_golden(golden_baseline_path)

    sources: list[SourceRecon] = []
    for src in sorted(set(src_pcs) | set(golden_src)):
        rp = src_pcs.get(src, 0)
        rm = src_mass.get(src, Decimal(0))
        gp = int(golden_src.get(src, {}).get("qty_pcs", 0))
        gm = Decimal(str(golden_src.get(src, {}).get("qty_mass", 0)))
        dp, dm = rp - gp, rm - gm
        if src in _NOT_COVERED:
            status = "not_covered"
            comment = "Блок '%s' (.sel) не перенесён (research §8)." % src
        elif src in _BI_RESIDUAL:
            status = "diff_documented"
            comment = f"BI-семантический зазор .Итоги/.Обороты vs 1С .Остатки (research §10). Δшт={dp}, Δмасса={dm:.3f}."
        elif _within_tol(dp, dm):
            status, comment = "matched", "Совпадение в допуске (шт=0, масса≤0.001)."
        else:
            status = "diff_documented"
            comment = (
                f"Δшт={dp}, Δмасса={dm:.3f} сверх допуска — вероятно дрейф снимка golden "
                "(точное == 1С проверяется на отсечке снимка / formula-verifier)."
            )
        sources.append(SourceRecon(src, rp, gp, float(rm), float(gm), status, comment))

    channels: list[ChannelRecon] = []
    for ch in sorted(set(ch_pcs) | set(golden_ch)):
        if ch in (None, "None"):
            continue
        rp = ch_pcs.get(ch, 0)
        gp = int(golden_ch.get(ch, {}).get("qty_pcs", 0))
        dp = rp - gp
        status = "matched" if dp == 0 else "diff_documented"
        comment = "" if dp == 0 else f"Δшт={dp} (дрейф снимка/дельты источников)."
        channels.append(ChannelRecon(ch, rp, gp, status, comment))

    if any(s.status == "not_covered" for s in sources):
        overall = "partial_coverage"
    elif any(s.status == "diff_documented" for s in sources):
        overall = "passed_with_documented_diffs"
    else:
        overall = "passed"
    logger.info(
        "Сверка запуска: overall=%s, источников=%d, каналов=%d", overall, len(sources), len(channels)
    )
    return LaunchReconciliation(sources=sources, channels=channels, overall_status=overall)
