#!/usr/bin/env bash
# Install the shared med.thu skills into your DSH or Codex skill directory.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -B "$HERE/common/install.py" "$@"
