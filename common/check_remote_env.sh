#!/usr/bin/env bash
# Check identity, shared mounts and write paths without changing cluster files.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/lab_config.sh"
exec python3 -B "$LAB_RUNTIME_DIR/lab_runtime.py" check
