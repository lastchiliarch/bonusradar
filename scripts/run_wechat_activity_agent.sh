#!/bin/bash
# 定期任务入口：读取本地微信 → 远端 MCP 入库。
# 配置：config/wechat_activity_agent.env（0600，gitignore）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
ENV_FILE="${WECHAT_ACTIVITY_ENV_FILE:-config/wechat_activity_agent.env}"
if [ ! -f "$ENV_FILE" ]; then
  echo "missing $ENV_FILE" >&2
  exit 1
fi
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

: "${WECHAT_ACTIVITY_GROUPS:?WECHAT_ACTIVITY_GROUPS is required}"
: "${ACTIVITY_MCP_URL:?ACTIVITY_MCP_URL is required}"
: "${ACTIVITY_MCP_TOKEN:?ACTIVITY_MCP_TOKEN is required}"

LOCK="log/.wechat-activity.lock"
mkdir -p log
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "another run is in progress" >&2
  exit 0
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT

args=()
IFS=',' read -ra groups <<< "$WECHAT_ACTIVITY_GROUPS"
for group in "${groups[@]}"; do
  group="$(echo "$group" | xargs)"
  [ -n "$group" ] && args+=(--group "$group")
done
if [ "${#args[@]}" -eq 0 ]; then
  echo "no groups configured" >&2
  exit 1
fi

args+=(--latest "${WECHAT_ACTIVITY_LATEST:-300}" --commit
       --context-messages "${WECHAT_ACTIVITY_CONTEXT_MESSAGES:-10}"
       --remote-url "$ACTIVITY_MCP_URL" --remote-token "$ACTIVITY_MCP_TOKEN")
[ -n "${WECHAT_ACTIVITY_AMBIGUOUS_LOG:-}" ] && args+=(--ambiguous-log "$WECHAT_ACTIVITY_AMBIGUOUS_LOG")
[ -n "${WECHAT_ACTIVITY_STATE:-}" ] && args+=(--state-file "$WECHAT_ACTIVITY_STATE")

exec .venv/bin/python scripts/wechat_activity_ingest.py "${args[@]}"
