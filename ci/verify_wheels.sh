#!/usr/bin/env bash
# Verify an init-only install before exposing optional readers to the tests.
set -euo pipefail
wheels="$1"
python3 -m venv "$RUNNER_TEMP/check-env"
source "$RUNNER_TEMP/check-env/bin/activate"
python -m pip install --no-index --no-deps "$wheels"/rattle_init-*.whl
(
  cd "$RUNNER_TEMP"
  rattle-pack --version
  rattle-stack --version
  rattle-init init_only
  cd init_only
  rattle-add binary --dry-run
  rattle-add binary
  rattle-stack why bytes --json
  rattle-stack doctor --project . --json
  rattle-add --check --json
  rattle-lock --check --json
  rattle-check --dry-run --json
  rattle-stack check --dry-run --json
  rattle-stack lock --check
)
python -m pip install --no-index --no-deps "$wheels"/*.whl
python ci/check_installed.py
python ci/machine_consumer.py
python ci/upgrade_consumer.py
python ci/native.py
