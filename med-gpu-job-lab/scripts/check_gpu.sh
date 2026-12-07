#!/usr/bin/env bash
# Read-only preflight for the unprivileged Job launcher.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -B "$HERE/gpu_job.py" check "$@"
