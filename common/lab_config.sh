#!/usr/bin/env bash
# Source this file. Configuration values are loaded as literal data.
LAB_RUNTIME_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || return 1
if [[ ! -f "$LAB_RUNTIME_DIR/lab_runtime.py" ]]; then
  LAB_RUNTIME_DIR="$(cd "$LAB_RUNTIME_DIR/../../common" && pwd)" || return 1
fi
LAB_CONFIG="${LAB_CONFIG:-$HOME/.config/med-lab/config.env}"
export LAB_CONFIG
_lab_settings="$(python3 -B "$LAB_RUNTIME_DIR/lab_runtime.py" config)" || return 1
while IFS= read -r _lab_assignment; do
  export "$_lab_assignment"
done <<< "$_lab_settings"
unset _lab_settings _lab_assignment LAB_EXEC_SU

lab_pod() {
  python3 -B "$LAB_RUNTIME_DIR/lab_runtime.py" pod
}

lab_exec() { # lab_exec [pod] -- 'command'
  local pod=""
  if [[ "${1:-}" != "--" ]]; then
    pod="${1:-}"
    shift || return 2
  fi
  if [[ "$#" != 2 || "$1" != "--" || -z "$2" ]]; then
    echo "usage: lab_exec [pod] -- 'command'" >&2
    return 2
  fi
  python3 -B "$LAB_RUNTIME_DIR/lab_runtime.py" exec --pod "$pod" -- "$2"
}

lab_exec_stdin() { # lab_exec_stdin --project "$directory" --confirm "$id" < script.sh
  python3 -B "$LAB_RUNTIME_DIR/lab_runtime.py" exec --stdin "$@"
}

lab_plan_exec() {
  python3 -B "$LAB_RUNTIME_DIR/lab_runtime.py" plan-exec "$@"
}

lab_run_exec() {
  python3 -B "$LAB_RUNTIME_DIR/lab_runtime.py" exec "$@"
}
