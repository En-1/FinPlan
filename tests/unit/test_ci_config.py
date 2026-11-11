"""`.gitlab-ci.yml` (окно 109): правило fork_guard на двух контурах, resource_group, сторож, сигнал 30.
Окно 123: образ job'ов — у каждого job'а с bash-скриптом эффективный `image: python:*-slim`.
Окно 125: ODBC — job'ы с pyodbc ставят unixodbc+msodbcsql18 (`install-odbc.sh`) в before_script.
Окно 130: проброс кода 30 — строка script run_batch завершается `|| exit $?` (eval-обёртка раннера
схлопывает коды дочерних процессов в 1), run-batch.sh печатает фактический код в stderr.

Правила GitLab вычисляет сам GitLab; здесь — минимальный вычислитель подмножества синтаксиса, которое
реально использует файл (`$VAR`, `null`, строки, `==`, `!=`, `&&`, `||`). Он даёт основание утверждению
«в форке выключено, в upstream включено» без запуска пайплайна. Незнакомый синтаксис — падение теста, а не
молчаливое «истина».
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = yaml.safe_load((ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8"))

_TOKEN = re.compile(r'\s*(\|\||&&|==|!=|\$[A-Z_]+|"[^"]*"|null)')


def _eval_atom(tokens: list[str], env: dict[str, str]) -> object:
    tok = tokens.pop(0)
    if tok.startswith("$"):
        return env.get(tok[1:])  # None, если не задана
    if tok == "null":
        return None
    return tok.strip('"')


def evaluate(expr: str, env: dict[str, str]) -> bool:
    tokens = _TOKEN.findall(expr)
    assert "".join(tokens).replace(" ", "") == re.sub(r"\s+", "", expr), f"незнакомый синтаксис: {expr}"
    result = _clause(tokens, env)
    while tokens:
        assert tokens.pop(0) == "||"
        result = _clause(tokens, env) or result
    return bool(result)


def _clause(tokens: list[str], env: dict[str, str]) -> bool:
    result = _cmp(tokens, env)
    while tokens and tokens[0] == "&&":
        tokens.pop(0)
        result = _cmp(tokens, env) and result
    return result


def _cmp(tokens: list[str], env: dict[str, str]) -> bool:
    left = _eval_atom(tokens, env)
    if tokens and tokens[0] in ("==", "!="):
        op = tokens.pop(0)
        right = _eval_atom(tokens, env)
        return (left == right) if op == "==" else (left != right)
    return bool(left)


def job_runs(job: str, env: dict[str, str]) -> bool:
    """Первое сработавшее правило решает; `when: never` — job не идёт."""
    for rule in CI[job]["rules"]:
        if "if" in rule and not evaluate(rule["if"], env):
            continue
        if "exists" in rule:
            continue
        return rule.get("when", "on_success") != "never"
    return False


SCHEDULE_CAPTURE = {"CI_PIPELINE_SOURCE": "schedule", "CI_COMMIT_BRANCH": "main", "SCHEDULE_KIND": "capture"}
SCHEDULE_WATCH = {"CI_PIPELINE_SOURCE": "schedule", "CI_COMMIT_BRANCH": "main", "SCHEDULE_KIND": "watchdog"}


def test_no_placeholder_left() -> None:
    assert "CHANGE_ME" not in (ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8")


# ── Окно 123: образ job'ов (bash + python) ───────────────────────────────────────────────────
# Первый прогон включённого расписания 03.11 упал exit 127 (`/bin/sh: bash: not found`): без image:
# раннер подставляет свой дефолт docker:27 (alpine, без bash). Регресс ловится статически: у каждого
# job'а, исполняющего scripts/ci/*.sh, обязан быть эффективный образ python:*-slim (debian — bash по
# построению). Проверяется распарсенный YAML, а не текст файла — форматирование тест не ломает.

SCRIPT_JOBS = ("check", "test", "run_batch", "watchdog", "observe")


def _image_ref(image: object) -> str:
    """`image:` как строка `repo[:tag]` без digest; dict-форма (`{name: ...}`) сводится к ней."""
    if isinstance(image, dict):
        image = image.get("name", "")
    return str(image or "").split("@", 1)[0].strip()


def _effective_image(job: str) -> object:
    """Job-level `image` перебивает default; нет ни того, ни другого — None: раннер подставит свой."""
    return CI[job].get("image", (CI.get("default") or {}).get("image"))


@pytest.mark.parametrize("job", SCRIPT_JOBS)
def test_script_jobs_have_bash_python_image(job: str) -> None:
    """У каждого job'а с bash-скриптом — эффективный image: python:<minor>-slim (окно 123).

    Не None (иначе раннер подставит docker:27/alpine без bash), базовый образ — python, тег — slim,
    без alpine: bash присутствует по построению образа (debian). Registry-префикс и digest допускаются;
    форматирование yaml не влияет — проверка идёт по распарсенным значениям.
    """
    ref = _image_ref(_effective_image(job))
    assert ref, (
        f"у job {job} нет image: (job или default) — раннер подставит свой дефолт docker:27 "
        "(alpine, без bash): скрипт упадёт `bash: not found` (окно 123)"
    )
    repo, _, tag = ref.rpartition(":")
    if "/" in tag:  # `host:5000/img` без тега: rpartition взял порт реестра, тега нет
        repo, tag = ref, ""
    name = repo.rsplit("/", 1)[-1].lower()  # без registry-префикса: docker.io/library/python -> python
    assert name == "python", (
        f"{ref}: базовый образ не python (docker:*/alpine — регресс инцидента 03.11, окно 123) — "
        "bash и python не гарантированы"
    )
    assert "alpine" not in ref.lower(), f"{ref}: alpine — без bash (регресс инцидента 03.11, окно 123)"
    assert "slim" in tag, f"{ref}: тег без -slim — нужен debian-slim (bash присутствует по построению)"


@pytest.mark.parametrize("job", ["run_batch", "watchdog", "observe"])
def test_fork_contour_is_off(job: str) -> None:
    fork = {"CI_PROJECT_NAMESPACE": "eslavyaninov"}  # переменной FINPLAN_UPSTREAM_NAMESPACE в форке нет
    assert not job_runs(job, {**fork, **SCHEDULE_CAPTURE})
    assert not job_runs(job, {**fork, **SCHEDULE_WATCH})


def test_upstream_contour_runs_scheduled_capture_and_watchdog() -> None:
    up = {"CI_PROJECT_NAMESPACE": "org", "FINPLAN_UPSTREAM_NAMESPACE": "org"}
    assert job_runs("run_batch", {**up, **SCHEDULE_CAPTURE})
    assert job_runs("watchdog", {**up, **SCHEDULE_WATCH})
    assert not job_runs("run_batch", {**up, **SCHEDULE_WATCH})  # сторожевое расписание выгрузку не зовёт
    assert not job_runs("watchdog", {**up, **SCHEDULE_CAPTURE})
    assert job_runs("observe", {**up, "CI_COMMIT_BRANCH": "main"})


def test_wrong_or_empty_upstream_variable_keeps_job_off() -> None:
    other = {"CI_PROJECT_NAMESPACE": "eslavyaninov", "FINPLAN_UPSTREAM_NAMESPACE": "org"}
    assert not job_runs("run_batch", {**other, **SCHEDULE_CAPTURE})
    empty = {"CI_PROJECT_NAMESPACE": "org", "FINPLAN_UPSTREAM_NAMESPACE": ""}
    assert not job_runs("run_batch", {**empty, **SCHEDULE_CAPTURE})


def test_run_batch_cannot_overlap_and_moment_signal_is_not_red() -> None:
    job = CI["run_batch"]
    assert job["resource_group"] == "finplan_capture"
    assert job["allow_failure"] == {"exit_codes": 30}
    assert job["script"] == ["bash scripts/ci/run-batch.sh || exit $?"]
    assert (ROOT / "scripts/ci/run-batch.sh").exists() and (ROOT / "scripts/ci/watchdog.sh").exists()


# ── Окно 130: проброс сигнального кода 30 через обёртку раннера ──────────────────────────────
# gitlab-runner 18.11 (docker/bash) исполняет каждую строку script внутри `: | eval '…'` под
# `set -o errexit`: падение ДОЧЕРНЕГО процесса в этой обёртке теряет код — любой ≠0 становится 1
# (факт 03.11: 30→1 в job 106252, 18→1 в 105994; на /bin/sh без bash — dash — код шёл дословно,
# 127 в 105502). Builtin `exit $?` в конце строки обёртка пробрасывает дословно. Без `|| exit $?`
# `allow_failure: exit_codes: 30` мёртв: GitLab видит 1 и красит job красным.


def test_run_batch_script_line_propagates_child_exit_code() -> None:
    """Строка script у run_batch обязана завершаться `|| exit $?` (окно 130).

    Раннер оборачивает строку в `: | eval '…'` с errexit: прямой вызов дочернего bash схлопывает
    его код в 1 — код 30 не доходит до `allow_failure: exit_codes: 30`, job красный. Регресс —
    точное совпадение строки: любое «упрощение» до голого `bash …` возвращает баг.
    """
    script = CI["run_batch"]["script"]
    assert script == ["bash scripts/ci/run-batch.sh || exit $?"], (
        "строка script run_batch обязана быть `bash scripts/ci/run-batch.sh || exit $?` — "
        "иначе код 30 теряется в eval-обёртке раннера и job выходит красным (окно 130)"
    )


def test_run_batch_shell_prints_exit_code_to_stderr() -> None:
    """run-batch.sh печатает фактический код в stderr и выходит им (телеметрия шага А, окно 130).

    Печать `run-batch: exit=$rc` — единственная телеметрия звена «python → CI»: по ней живой ▶
    показывает, каким кодом вышел батч, ещё до того, как GitLab покрасит job.
    """
    text = (ROOT / "scripts/ci/run-batch.sh").read_text(encoding="utf-8")
    assert 'python -m src.capture.scheduled run || rc=$?' in text
    assert 'echo "run-batch: exit=$rc" >&2' in text
    assert "exit $rc" in text
    assert "exec python -m src.capture.scheduled run" not in text  # голый exec терял телеметрию


def test_watchdog_is_blocking_red_and_shares_the_journal_cache() -> None:
    assert "allow_failure" not in CI["watchdog"]
    assert CI["watchdog"]["cache"]["key"] == CI["run_batch"]["cache"]["key"]
    # без when: always кэш не сохраняется у job с кодом 30/17 — именно там журнал и нужен (ревью 109, M1)
    assert CI["run_batch"]["cache"]["when"] == "always"


def test_run_batch_timeout_covers_arrival_probe_and_capture() -> None:
    """Потолок job'а — 6h (окно 138, решение владельца 11.11): 120 мин ожидания + 45 мин пробы +
    сборка захвата и публикация, с запасом на деградацию SQL: 11.11 шаг остатков отменялся по
    таймауту 4h при замеренной деградации 2ч15м — потолок поднят, состав job'а не менялся."""
    assert CI["run_batch"]["timeout"] == "6h"


def test_schedule_without_kind_runs_nothing() -> None:
    up = {"CI_PROJECT_NAMESPACE": "org", "FINPLAN_UPSTREAM_NAMESPACE": "org"}
    bare = {"CI_PIPELINE_SOURCE": "schedule", "CI_COMMIT_BRANCH": "main"}
    assert not job_runs("watchdog", {**up, **bare})
    # Расписание без SCHEDULE_KIND не проваливается в manual-правило run_batch: ни кнопки, ни job'а
    # (should-fix ревью 109, круг 2; раньше здесь была только проверка schedule-правил).
    assert not job_runs("run_batch", {**up, **bare})
    scheduled = [r for r in CI["run_batch"]["rules"] if "schedule" in r.get("if", "") and r.get("when") != "never"]
    assert scheduled and all('$SCHEDULE_KIND == "capture"' in r["if"] for r in scheduled)


def test_manual_run_batch_is_non_blocking_button() -> None:
    """Ручной run_batch не держит пайплайн push в ожидании нажатия (окно 120, N6)."""
    manual = [r for r in CI["run_batch"]["rules"] if r.get("when") == "manual"]
    assert manual and all(r.get("allow_failure") is True for r in manual)


def test_quality_jobs_do_not_run_in_schedules() -> None:
    """test/check в расписании не идут и не блокируют run_batch (окно 120, N7): гейты кода и
    прод-прогон независимы — красный или медленный test не должен срывать утреннюю выгрузку."""
    up = {"CI_PROJECT_NAMESPACE": "org", "FINPLAN_UPSTREAM_NAMESPACE": "org"}
    for job in ("test", "check"):
        assert not job_runs(job, {**up, **SCHEDULE_CAPTURE})
        assert not job_runs(job, {**up, **SCHEDULE_WATCH})


def test_run_batch_script_fails_before_the_run_on_empty_credentials(tmp_path) -> None:
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash недоступен")
    # WSL-лаунчер (C:\Windows\system32\bash.exe) без установленного дистрибутива отвечает
    # диагностикой в stdout и кодом 1 — это «bash недоступен», а не провал скрипта (станционный
    # провал окна 115→118, backlog). Проверяем работоспособность до запуска скрипта.
    probe = subprocess.run(  # noqa: S603
        [bash, "-c", "echo finplan_bash_ok"], capture_output=True, text=True, check=False, timeout=30,
    )
    if probe.returncode != 0 or "finplan_bash_ok" not in probe.stdout:
        pytest.skip(f"bash найден ({bash}), но не исполняет команды: rc={probe.returncode}")
    proc = subprocess.run(  # noqa: S603
        [bash, str(ROOT / "scripts/ci/run-batch.sh")],
        env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=False, timeout=30,
    )
    assert proc.returncode == 1
    assert "MSSQL_HOST" in proc.stderr and "FINPLAN_REGISTER_HOST" in proc.stderr
    # Даты периода с окна 120 выводятся кодом (derive_period), а не переменными CI.
    assert "CAPTURE_DATE1" not in proc.stderr


# ── Окно 125: ODBC-драйвер для pyodbc в CI ──────────────────────────────────────────────────
# python:3.13-slim не содержит ни unixODBC, ни MS-драйвера: `import pyodbc` падает
# `ImportError: libodbc.so.2` (job 105699, пайплайн 13452). Job'ы, исполняющие pyodbc, ставят
# драйвер скриптом install-odbc.sh. Job-level before_script заменяет default целиком, поэтому
# проверяется эффективный список (job или default). Отрицательных утверждений про check/observe
# намеренно нет: оброс ли job pyodbc — факт живого кода, а не конфигурации.

PYODBC_JOBS = ("test", "run_batch", "watchdog")


def _effective_before_script(job: str) -> list[str]:
    return CI[job].get("before_script", (CI.get("default") or {}).get("before_script", []))


@pytest.mark.parametrize("job", PYODBC_JOBS)
def test_pyodbc_jobs_install_odbc_driver(job: str) -> None:
    """test/run_batch/watchdog ставят unixODBC+msodbcsql18: без драйвера pyodbc не импортируется
    в slim-образе (окно 125). Статическая проверка распарсенного YAML, не текста файла."""
    assert any("install-odbc.sh" in str(step) for step in _effective_before_script(job)), (
        f"{job}: before_script не вызывает scripts/ci/install-odbc.sh — pyodbc упадёт "
        "ImportError: libodbc.so.2 (окно 125)"
    )


def test_install_odbc_script_exists() -> None:
    """Носитель установки ODBC есть в репозитории (окно 125)."""
    assert (ROOT / "scripts/ci/install-odbc.sh").exists()
