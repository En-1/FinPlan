"""`.gitlab-ci.yml` (окно 109): правило fork_guard на двух контурах, resource_group, сторож, сигнал 30.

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
    assert job["script"] == ["bash scripts/ci/run-batch.sh"]
    assert (ROOT / "scripts/ci/run-batch.sh").exists() and (ROOT / "scripts/ci/watchdog.sh").exists()


def test_watchdog_is_blocking_red_and_shares_the_journal_cache() -> None:
    assert "allow_failure" not in CI["watchdog"]
    assert CI["watchdog"]["cache"]["key"] == CI["run_batch"]["cache"]["key"]
    # без when: always кэш не сохраняется у job с кодом 30/17 — именно там журнал и нужен (ревью 109, M1)
    assert CI["run_batch"]["cache"]["when"] == "always"


def test_run_batch_timeout_covers_arrival_probe_and_capture() -> None:
    assert CI["run_batch"]["timeout"] == "4h"  # 120 мин ожидания + 45 мин пробы + сборка + запас


def test_schedule_without_kind_runs_nothing() -> None:
    up = {"CI_PROJECT_NAMESPACE": "org", "FINPLAN_UPSTREAM_NAMESPACE": "org"}
    bare = {"CI_PIPELINE_SOURCE": "schedule", "CI_COMMIT_BRANCH": "main"}
    assert not job_runs("watchdog", {**up, **bare})
    scheduled = [r for r in CI["run_batch"]["rules"] if "schedule" in r.get("if", "") and r.get("when") != "never"]
    assert scheduled and all('$SCHEDULE_KIND == "capture"' in r["if"] for r in scheduled)


def test_run_batch_script_fails_before_the_run_on_empty_credentials(tmp_path) -> None:
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash недоступен")
    proc = subprocess.run(  # noqa: S603
        [bash, str(ROOT / "scripts/ci/run-batch.sh")],
        env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=False, timeout=30,
    )
    assert proc.returncode == 1
    assert "MSSQL_HOST" in proc.stderr and "CAPTURE_DATE1" in proc.stderr
    assert "FINPLAN_REGISTER_HOST" in proc.stderr  # читается после ожидания батча — падать надо до него
