#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if ! command -v tsc >/dev/null 2>&1; then
    echo "[fail] tsc is required for the frontend type check and must be on PATH." >&2
    exit 1
fi

if [[ -x .venv/bin/python ]]; then
    PYTHON_BIN=".venv/bin/python"
else
    PYTHON_BIN="python3"
fi

if [[ -x .venv/bin/ruff ]]; then
    RUFF_BIN=".venv/bin/ruff"
elif command -v ruff >/dev/null 2>&1; then
    RUFF_BIN="ruff"
else
    RUFF_BIN=""
fi

if [[ -x .venv/bin/mypy ]]; then
    MYPY_BIN=".venv/bin/mypy"
elif command -v mypy >/dev/null 2>&1; then
    MYPY_BIN="mypy"
else
    MYPY_BIN=""
fi

if [[ -e .git ]]; then
    echo "[check] Git tracked files"
    git ls-files -z -- \
        ':(glob)**/.env' ':(glob)**/.env.*' ':(exclude,glob)**/.env.example' \
        ':(exclude,top)deploy/.env.production.example' \
        ':(glob)**/*.apk' ':(glob)**/*.aab' ':(glob)**/*.keystore' \
        ':(glob)**/*.jks' ':(glob)**/local.properties' |
        "$PYTHON_BIN" -c '
import os
import sys

paths = sys.stdin.buffer.read().split(b"\0")[:-1]
for path in paths:
    print(f"[fail] Forbidden tracked path: {os.fsdecode(path)!r}", file=sys.stderr)
sys.exit(bool(paths))
'
else
    echo "[skip] Git tracked files (.git not present)"
fi

echo "[check] Bash syntax"
bash -n scripts/verify.sh
bash -n scripts/deploy_aliyun.sh

echo "[check] Python syntax"
"$PYTHON_BIN" -m compileall -q backend/src backend/tests

echo "[check] Backend tests use offline HTTP fixtures"
"$PYTHON_BIN" backend/tests/test_harness_guardrails.py \
    TestSecurityGuardrails.test_backend_tests_do_not_invoke_live_http_clients \
    TestSecurityGuardrails.test_runtime_offline_network_guard_blocks_live_endpoints

echo "[check] Backend unittest"
"$PYTHON_BIN" -m unittest discover -s backend/tests -v

echo "[check] TypeScript contracts"
tsc --noEmit -p frontend/tsconfig.json

if [[ -n "$RUFF_BIN" ]]; then
    echo "[check] ruff"
    "$RUFF_BIN" check backend/src backend/tests
else
    echo "[skip] ruff not found"
fi

if [[ -n "$MYPY_BIN" ]]; then
    echo "[check] mypy"
    "$MYPY_BIN" backend/src backend/tests
else
    echo "[skip] mypy not found"
fi
