#!/usr/bin/env bash
# CI гонит набор КОДА (канон окна 119, docs/process/testing-baseline.md):
#   pytest -m "not data_dependent" -n auto --durations=20
# каталоги unit+contract+integration, xdist-параллель, без -v (форма — по канону).
# Набор ДАННЫХ (pytest -m data_dependent: test_reserve_acceptance, test_capture_live и др.)
# в CI не идёт: его гонит станция по надобности, MR он не гейтит.
# Окно 127: приведение к канону — docs/handoff/127-freeze.md, мандат docs/task-spec-ci-test-suite.md.
set -euo pipefail
cd "$(dirname "$0")/../.."

pytest tests/unit tests/contract tests/integration -m "not data_dependent" -n auto --durations=20
