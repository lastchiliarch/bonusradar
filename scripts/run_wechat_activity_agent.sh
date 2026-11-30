#!/bin/bash
# 定期任务入口：读本地微信 → 远端 MCP（生产）或本地 MySQL（调试）入库。
#
# 配置：config/wechat_activity_agent.env（0600，gitignore）
#   WECHAT_ACTIVITY_MODE=remote|local   # 默认：配了 ACTIVITY_MCP_URL 就是 remote
#   ACTIVITY_MCP_URL / ACTIVITY_MCP_TOKEN
#
# 用法：
#   scripts/run_wechat_activity_agent.sh              # 正常一轮（按配置 commit）
#   scripts/run_wechat_activity_agent.sh --dry-run    # 只抽取不入库，用来验证链路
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

DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

: "${WECHAT_ACTIVITY_GROUPS:?WECHAT_ACTIVITY_GROUPS is required}"

MODE="${WECHAT_ACTIVITY_MODE:-}"
if [ -z "$MODE" ]; then
  if [ -n "${ACTIVITY_MCP_URL:-}" ]; then MODE=remote; else MODE=local; fi
fi

case "$MODE" in
  remote)
    : "${ACTIVITY_MCP_URL:?remote 模式需要 ACTIVITY_MCP_URL}"
    : "${ACTIVITY_MCP_TOKEN:?remote 模式需要 ACTIVITY_MCP_TOKEN}"
    ;;
  local)
    echo "[$(date '+%F %T')] 注意：local 模式直接写本机 MySQL，生产环境应配 ACTIVITY_MCP_URL" >&2
    ;;
  *) echo "WECHAT_ACTIVITY_MODE 只能是 remote 或 local" >&2; exit 2 ;;
esac

# 群白名单是 app 的外部配置：每轮从 WECHAT_ACTIVITY_GROUPS 同步一次，
# 加群/删群只改这里，不用重建 app、不用重新授权（失败不阻塞本轮）
if [ -n "${WECHAT_READER_APP:-}" ]; then
  .venv/bin/python deploy/reader-app/build_reader_app.py --sync-only >/dev/null 2>&1 || \
    echo "[$(date '+%F %T')] 警告：群白名单同步失败，沿用 app 里的旧配置" >&2
fi

LOCK="log/.wechat-activity.lock"
mkdir -p log
if ! mkdir "$LOCK" 2>/dev/null; then
  if find "$LOCK" -maxdepth 0 -mmin +30 | grep -q .; then
    echo "[$(date '+%F %T')] 清理超过 30 分钟的僵尸锁" >&2
    rmdir "$LOCK" 2>/dev/null || true
  fi
  if ! mkdir "$LOCK" 2>/dev/null; then
    echo "[$(date '+%F %T')] another run is in progress" >&2
    exit 0
  fi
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

args+=(--latest "${WECHAT_ACTIVITY_LATEST:-300}"
       --context-messages "${WECHAT_ACTIVITY_CONTEXT_MESSAGES:-10}")

if [ "$DRY_RUN" -eq 0 ]; then
  args+=(--commit)
fi
if [ "$MODE" = remote ]; then
  # token 走环境变量（脚本默认读 ACTIVITY_MCP_TOKEN），不要放命令行：
  # ps / /proc/<pid>/cmdline 对同机其他用户可见
  args+=(--remote-url "$ACTIVITY_MCP_URL")
fi
[ -n "${WECHAT_READER_APP:-}" ] && args+=(--reader-app "$WECHAT_READER_APP")
[ -n "${WECHAT_ACTIVITY_AMBIGUOUS_LOG:-}" ] && args+=(--ambiguous-log "$WECHAT_ACTIVITY_AMBIGUOUS_LOG")
[ -n "${WECHAT_ACTIVITY_STATE:-}" ] && args+=(--state-file "$WECHAT_ACTIVITY_STATE")
[ -n "${WECHAT_ACTIVITY_OUTPUT:-}" ] && args+=(--output "$WECHAT_ACTIVITY_OUTPUT")

echo "[$(date '+%F %T')] mode=$MODE dry_run=$DRY_RUN reader=${WECHAT_READER_APP:-python} groups=${WECHAT_ACTIVITY_GROUPS}"
# 不能用 exec：exec 会把 shell 换成 python，EXIT trap 不再执行 → 锁目录永远残留
.venv/bin/python scripts/wechat_activity_ingest.py "${args[@]}"
