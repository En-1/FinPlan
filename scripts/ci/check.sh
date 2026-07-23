#!/usr/bin/env bash
# lint + typecheck:strict — Definition of Done (docs/process/testing-baseline.md)
set -euo pipefail
cd "$(dirname "$0")/../.."

echo "== ruff (lint) =="
ruff check src tests

echo "== mypy --strict (typecheck:strict) =="
mypy --strict src
