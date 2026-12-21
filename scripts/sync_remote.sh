#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env.local"

if [[ -f "${ENV_FILE}" ]]; then
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
fi

REMOTE_HOST="${RATJSON_REMOTE_HOST:?Set RATJSON_REMOTE_HOST in .env.local or environment}"
REMOTE_DIR="${RATJSON_REMOTE_DIR:?Set RATJSON_REMOTE_DIR in .env.local or environment}"

ssh -o BatchMode=yes "${REMOTE_HOST}" "mkdir -p '${REMOTE_DIR}'"
rsync -avz --delete \
  --exclude '.git' \
  --exclude 'bazel-*' \
  --exclude '.env.local' \
  --exclude 'bench/corpora' \
  --exclude 'bench/JSONTestSuite' \
  --exclude 'bench/results' \
  --exclude 'out' \
  --exclude 'target' \
  --exclude 'build' \
  --exclude 'dist' \
  --exclude '*.egg-info' \
  --exclude '__pycache__' \
  --exclude '.DS_Store' \
  "${REPO_ROOT}/" "${REMOTE_HOST}:${REMOTE_DIR}/"
