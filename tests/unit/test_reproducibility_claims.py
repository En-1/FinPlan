"""Утверждение «захват воспроизводим по `as_of`» нигде не стоит без оговорки. Окно 105, `REQ-4`.

## Что защищается и почему это не косметика

`as_of` — отсечка по `AdmInserted`, то есть по оси **создания** строки. Она фиксирует **состав**
строк и только его. Значения `Документы.План.Товары` переписываются на месте **без изменения любого
`Adm*`**: замер 2026-09-07 — во всей таблице 44 389 823 строки, у **нуля** заполнен `AdmUpdated` или
`AdmUpdatedEx`, при этом 16 616 строк с браком вставлены в BI в день своего плана (самая старая —
2025-07-02). То есть брак дописан в строки, лежавшие в реплике до четырнадцати месяцев, и ни одна
метка касания об этом не знает.

Колонку фиксации значений в BI завести нельзя — это чужой контур. Поэтому требование здесь не
«починить `as_of`», а более узкое и выполнимое: **утверждение о воспроизводимости не должно стоять
там, где оно неверно.** Это тот же класс, что закрывало окно 103: объявление шире проверки.

## Как устроена проверка

Предмет — не «в файле есть нужное слово», а «у каждого утверждения есть оговорка». Поэтому единица
сверки — **структурный блок текста**, а не файл и не строка:

* для `.py` — каждый докстринг (модуля, класса, функции) и каждый непрерывный блок `#`-комментариев;
* для контракта — каждый раздел `#`.

Правил два, и порядок между ними важен — второе доказывает полноту первого:

* **`CLAIM-1` (оговорка):** объявленный блок-утверждение обязан называть `Документы.План.Товары`.
  Общей оговорки «BI переписывает значения» недостаточно: она уже стояла во всех этих местах и
  таблицу **не называла**, из-за чего конкретика жила только в плановых документах, которых
  фиче-чат не читает.
* **`CLAIM-2` (полнота):** блок, в котором слово о воспроизводимости встречается вместе с `as_of`,
  обязан быть объявлен — либо как утверждение (`CLAIM_SITES`), либо как НЕ утверждение
  (`NOT_A_CLAIM`, с причиной). Незаявленный блок роняет тест: иначе новое место с прежней ошибкой
  просто не попало бы в поле зрения, и «оговорка есть везде» держалось бы на памяти автора.

Разделение на два списка — не лазейка, а честность: `balances_src` говорит о «воспроизведении
известного дефекта» диагностическим режимом `bridge`, и требовать там оговорки про перезапись
значений значило бы сверять тень предмета, а не предмет.

**Зонды.** `CLAIM-1` краснеет, если из объявленного блока убрать имя таблицы; `CLAIM-2` — если
удалить запись из любого из двух списков. Второй зонд проверяет именно полноту, и проверяется он
удалением записи, а не рассуждением о том, что список полон.
"""

from __future__ import annotations

import ast
import io
import pathlib
import tokenize
from dataclasses import dataclass

import pytest

from src.db.cutoff import GUARANTEE_BOUNDARY_TABLE

#: Слова, которыми в проекте говорят о воспроизводимости. Взяты замером по репозиторию, а не на глаз.
_CLAIM_WORDS = ("воспроизводим", "воспроизвест", "воспроизведени")

#: Корень проекта — от этого файла: `tests/unit/x.py` → `..`/`..`.
_ROOT = pathlib.Path(__file__).resolve().parents[2]

_CONTRACT = pathlib.Path("docs/contracts/capture-register-v1.md")


@dataclass(frozen=True)
class TextBlock:
    """Структурный блок текста: докстринг, блок комментариев или раздел контракта."""

    unit: str
    body: str

    @property
    def names_the_table(self) -> bool:
        return GUARANTEE_BOUNDARY_TABLE in self.body

    @property
    def is_claim_shaped(self) -> bool:
        return any(w in self.body for w in _CLAIM_WORDS) and "as_of" in self.body


#: Блоки, которые УТВЕРЖДАЮТ воспроизводимость (и потому обязаны называть таблицу).
CLAIM_SITES: tuple[str, ...] = (
    "src/capture/__init__.py::docstring:<module>",
    "src/capture/fingerprint.py::docstring:<module>",
    "src/cli.py::docstring:_as_of_options",
    "src/db/cutoff.py::docstring:<module>",
    "src/db/cutoff.py::comment:GUARANTEE_BOUNDARY_TABLE",
    "src/db/freshness.py::docstring:recheck",
    "docs/contracts/capture-register-v1.md::2. Место в архитектуре",
    "docs/contracts/capture-register-v1.md::2.1. Что гарантирует `capture_id`, а что нет",
)

#: Блоки, где слова встречаются рядом, но утверждения о воспроизводимости захвата НЕТ. Причина —
#: обязательна: без неё список превратился бы в глушитель находок.
NOT_A_CLAIM: dict[str, str] = {
    "src/extract/sources/balances_src.py::comment:_REZ_BRIDGE": (
        "речь о «воспроизведении известного дефекта» диагностическим режимом `bridge` (фича 005, "
        "FR-013), а не о воспроизводимости захвата по `as_of`"
    ),
}


def _py_blocks(path: pathlib.Path) -> list[TextBlock]:
    """Докстринги (через `ast`) и непрерывные блоки `#`-комментариев (через `tokenize`).

    Комментарии разбираются токенизатором, а не регулярным выражением: `#` внутри строкового
    литерала комментарием не является, и разбор «по решётке» объявил бы блоки, которых нет.
    """
    text = path.read_text(encoding="utf-8")
    rel = path.relative_to(_ROOT).as_posix()
    blocks: list[TextBlock] = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            doc = ast.get_docstring(node, clean=False)
            if doc:
                name = "<module>" if isinstance(node, ast.Module) else node.name
                blocks.append(TextBlock(f"{rel}::docstring:{name}", doc))

    lines = text.splitlines()
    run: list[str] = []
    first_line = 0
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            if not run:
                first_line = token.start[0]
            run.append(token.string)
            continue
        if token.type in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT):
            continue
        if run:
            blocks.append(TextBlock(f"{rel}::comment:{_anchor(lines, first_line)}", "\n".join(run)))
            run = []
    if run:
        blocks.append(TextBlock(f"{rel}::comment:{_anchor(lines, first_line)}", "\n".join(run)))
    return blocks


def _anchor(lines: list[str], comment_start: int) -> str:
    """Имя блока комментариев — по первому осмысленному слову, а не по номеру строки.

    Номер строки был бы худшим из возможных ключей: он меняется от любой правки выше, и тогда
    `CLAIM-2` краснел бы на каждой несвязанной правке, то есть его перестали бы читать. Берётся имя
    следующего за блоком объявления, иначе — первое слово самого комментария.
    """
    for line in lines[comment_start - 1 :]:
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            head = stripped.split("=")[0].split("(")[0].split(":")[0].strip()
            if head:
                return head
    words = lines[comment_start - 1].lstrip("# ").split()
    return words[0] if words else f"line{comment_start}"


def _md_blocks(path: pathlib.Path) -> list[TextBlock]:
    rel = path.relative_to(_ROOT).as_posix()
    blocks: list[TextBlock] = []
    name, buf = "<head>", []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            blocks.append(TextBlock(f"{rel}::{name}", "\n".join(buf)))
            name, buf = line.strip("# ").strip(), []
        else:
            buf.append(line)
    blocks.append(TextBlock(f"{rel}::{name}", "\n".join(buf)))
    return blocks


def _all_blocks() -> list[TextBlock]:
    blocks: list[TextBlock] = []
    for path in sorted((_ROOT / "src").rglob("*.py")):
        blocks += _py_blocks(path)
    blocks += _md_blocks(_ROOT / _CONTRACT)
    return blocks


@pytest.fixture(scope="module")
def claim_blocks() -> dict[str, TextBlock]:
    """Блоки, где слово о воспроизводимости стоит рядом с `as_of`."""
    return {b.unit: b for b in _all_blocks() if b.is_claim_shaped}


# --- CLAIM-1: у каждого утверждения есть оговорка, и она называет таблицу --------------------------

def test_every_declared_claim_names_the_table(claim_blocks: dict[str, TextBlock]) -> None:
    """`CLAIM-1`: объявленное утверждение обязано называть `Документы.План.Товары`."""
    missing = [
        unit for unit in CLAIM_SITES
        if unit in claim_blocks and not claim_blocks[unit].names_the_table
    ]
    assert not missing, (
        f"утверждение о воспроизводимости по `as_of` стоит без оговорки о "
        f"{GUARANTEE_BOUNDARY_TABLE}: {', '.join(missing)}. Общей оговорки «BI переписывает "
        "значения» недостаточно — она уже стояла во всех этих местах и таблицу не называла"
    )


def test_declared_claims_still_exist(claim_blocks: dict[str, TextBlock]) -> None:
    """Объявленный блок обязан существовать: иначе список сторожит текст, которого больше нет.

    Это не педантизм. Блок мог быть переписан или удалён, и тогда `CLAIM-1` по нему проходит
    ВАКУУМНО — «нарушений нет, потому что проверять нечего», — а список продолжает выглядеть полным.
    """
    gone = [unit for unit in CLAIM_SITES if unit not in claim_blocks]
    assert not gone, (
        f"объявленные утверждения не найдены в тексте: {', '.join(gone)}. Либо блок переименован — "
        "поправьте запись, либо утверждение снято — уберите её, но не оставляйте сторожить пустоту"
    )


# --- CLAIM-2: полнота списка ----------------------------------------------------------------------

def test_no_undeclared_claim_shaped_block(claim_blocks: dict[str, TextBlock]) -> None:
    """`CLAIM-2`: незаявленных блоков нет — ни утверждений, ни «похоже на утверждение».

    Зонд полноты — удалить запись из `CLAIM_SITES` или `NOT_A_CLAIM`: тест обязан покраснеть. Без
    этого правила «оговорка есть везде» держалось бы на памяти автора, а новое место с прежней
    ошибкой просто не попало бы в поле зрения.
    """
    declared = set(CLAIM_SITES) | set(NOT_A_CLAIM)
    undeclared = sorted(set(claim_blocks) - declared)
    assert not undeclared, (
        "о воспроизводимости рядом с `as_of` говорится в необъявленных местах: "
        f"{', '.join(undeclared)}. Объявите каждое — как утверждение (`CLAIM_SITES`, тогда оно "
        f"обязано назвать {GUARANTEE_BOUNDARY_TABLE}) или как НЕ утверждение (`NOT_A_CLAIM`, с "
        "причиной)"
    )


def test_not_a_claim_entries_carry_a_reason() -> None:
    """У каждой записи «это не утверждение» есть причина — иначе список глушит находки."""
    for unit, reason in NOT_A_CLAIM.items():
        assert len(reason) > 30, f"{unit}: причина не написана, а обозначена"


def test_the_two_lists_do_not_overlap() -> None:
    """Один блок не может быть одновременно утверждением и не утверждением.

    Пересечение сделало бы результат зависящим от порядка правил — того самого свойства, из-за
    которого мутация в прошлый раз доказывала не то, что от неё ждали (урок гейта окна 101).
    """
    overlap = set(CLAIM_SITES) & set(NOT_A_CLAIM)
    assert not overlap, f"объявлены дважды: {', '.join(sorted(overlap))}"


# --- Оговорка опирается на ИМЯ в одной копии ------------------------------------------------------

def test_the_table_name_lives_in_one_copy() -> None:
    """Имя таблицы-границы существует как одна названная копия, а не как литерал в каждом тесте."""
    assert GUARANTEE_BOUNDARY_TABLE == "Документы.План.Товары"
