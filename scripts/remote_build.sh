#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env.local"

if [[ -f "${ENV_FILE}" ]]; then
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
fi

REMOTE_HOST="${RATJSON_REMOTE_HOST:?Set RATJSON_REMOTE_HOST in .env.local or environment}"
REMOTE_CONTAINER="${RATJSON_REMOTE_CONTAINER:-ratshade-dev}"
REMOTE_WORKSPACE="${RATJSON_REMOTE_WORKSPACE:-/workspace/ratjson}"

usage() {
  cat <<'EOF'
Usage:
  scripts/remote_build.sh status                 Show container status
  scripts/remote_build.sh exec <cmd...>          Run command inside remote container in /workspace/ratjson
  scripts/remote_build.sh bazel <bazel args...>  Run bazel inside remote container in /workspace/ratjson
EOF
}

if [[ $# -lt 1 ]]; then
  usage >&2
  exit 1
fi

sub="$1"
shift

case "${sub}" in
  status)
    ssh -o BatchMode=yes "${REMOTE_HOST}" "
      echo '=== CONTAINER ==='
      docker ps --filter name=${REMOTE_CONTAINER} --format '{{.Names}} {{.Status}}'
      echo '=== PROCS ==='
      docker exec ${REMOTE_CONTAINER} ps -ef | grep -E 'bazel|rustc|antt|rattle' | grep -v grep || echo '(none running)'
    "
    ;;
  bazel)
    ssh -o BatchMode=yes "${REMOTE_HOST}" \
      "docker exec -w '${REMOTE_WORKSPACE}' '${REMOTE_CONTAINER}' bash -lc 'export PATH=/workspace/.cargo/bin:/usr/local/bin:/usr/bin:/bin; export RUSTUP_HOME=/workspace/.rustup CARGO_HOME=/workspace/.cargo XDG_CACHE_HOME=/workspace/.cache HOME=/workspace/.home; bazel $(printf "%q " "$@")'"
    ;;
  exec)
    if [[ $# -lt 1 ]]; then
      usage >&2
      exit 1
    fi
    ssh -o BatchMode=yes "${REMOTE_HOST}" \
      "docker exec -w '${REMOTE_WORKSPACE}' '${REMOTE_CONTAINER}' bash -lc 'export PATH=/workspace/.cargo/bin:/usr/local/bin:/usr/bin:/bin; export RUSTUP_HOME=/workspace/.rustup CARGO_HOME=/workspace/.cargo XDG_CACHE_HOME=/workspace/.cache HOME=/workspace/.home; $(printf "%q " "$@")'"
    ;;
  *)
    usage >&2
    exit 1
    ;;
esac
