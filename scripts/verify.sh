#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if ! command -v tsc >/dev/null 2>&1; then
    echo "[fail] tsc is required for the frontend type check and must be on PATH." >&2
    exit 1
fi

if [[ -e .git ]]; then
    echo "[check] Git tracked files"
    git ls-files -z -- \
        ':(glob)**/.env' ':(glob)**/.env.*' ':(exclude,glob)**/.env.example' \
        ':(glob)**/*.apk' ':(glob)**/*.aab' ':(glob)**/*.keystore' \
        ':(glob)**/*.jks' ':(glob)**/local.properties' |
        python3 -c '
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

echo "[check] Python syntax"
python3 -m compileall -q backend/src backend/tests

echo "[check] Backend tests use offline HTTP fixtures"
python3 backend/tests/test_harness_guardrails.py \
    TestSecurityGuardrails.test_backend_tests_do_not_invoke_live_http_clients \
    TestSecurityGuardrails.test_runtime_offline_network_guard_blocks_live_endpoints

echo "[check] Backend unittest"
python3 -m unittest discover -s backend/tests -v

echo "[check] TypeScript contracts"
tsc --noEmit -p frontend/tsconfig.json

if command -v ruff >/dev/null 2>&1; then
    ruff check backend/src backend/tests
else
    echo "[skip] ruff not found on PATH"
fi

if command -v mypy >/dev/null 2>&1; then
    mypy backend/src backend/tests
else
    echo "[skip] mypy not found on PATH"
fi
