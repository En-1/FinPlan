#!/usr/bin/env bash
# unit + contract + integration (docs/process/testing-baseline.md)
# Интеграционные тесты, которым нужна реальная БД, помечены @pytest.mark.integration и
# автоматически скипаются, если MSSQL_HOST не задан (см. tests/conftest.py).
set -euo pipefail
cd "$(dirname "$0")/../.."

pytest tests/unit tests/contract tests/integration -v
