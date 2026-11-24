#!/usr/bin/env bash
# Every test and both coverage reports.
#
# Two reports, because they answer different questions. --yaml-cov says which steps
# of the automations and scripts the config tests executed; --cov says which lines of
# the tooling its own tests executed. Neither is a substitute for the other.
#
# Run from the repo root. Any arguments are passed through to pytest, so
# `tests/coverage.sh -k countdown` works.
set -euo pipefail
cd "$(dirname "$0")/.."
exec .venv-tests/bin/pytest \
    --verbose \
    --all \
    --yaml-cov \
    --cov=yaml_coverage --cov=mutate --cov=harness \
    --cov-report=html:tests/coverage_python \
    --cov-report=term \
    "$@"
