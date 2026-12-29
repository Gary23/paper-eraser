#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if [[ $# -ne 1 ]]; then
    echo "Usage: $0 <NNN-feature-slug>  (e.g. $0 001-mirror-button)" >&2
    exit 1
fi

FEATURE_ID="$1"
if [[ ! "$FEATURE_ID" =~ ^[0-9]{3}-[a-z0-9-]+$ ]]; then
    echo "[fail] Feature id must match ^[0-9]{3}-[a-z0-9-]+$ (e.g. 001-mirror-button)" >&2
    exit 1
fi

TARGET_DIR="docs/features/${FEATURE_ID}"
TEMPLATE_DIR="docs/features/_template"

if [[ -e "$TARGET_DIR" ]]; then
    echo "[fail] Target already exists: ${TARGET_DIR}" >&2
    exit 1
fi

mkdir -p "$TARGET_DIR"
cp "${TEMPLATE_DIR}/requirement.md" "${TARGET_DIR}/requirement.md"
cp "${TEMPLATE_DIR}/design.md" "${TARGET_DIR}/design.md"
cp "${TEMPLATE_DIR}/harness-state.md" "${TARGET_DIR}/harness-state.md"

python3 - "$TARGET_DIR" "$FEATURE_ID" <<'PY'
from pathlib import Path
import sys

target_dir = Path(sys.argv[1])
feature_id = sys.argv[2]
for filename in ("requirement.md", "design.md", "harness-state.md"):
    path = target_dir / filename
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("<NNN-feature-slug>", feature_id), encoding="utf-8")
PY

echo "[ok] Created feature harness workspace: ${TARGET_DIR}"
