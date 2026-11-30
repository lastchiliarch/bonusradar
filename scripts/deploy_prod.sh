#!/usr/bin/env bash
# 一键部署到生产服务器：rsync 代码 → 远端 docker compose 重建 → 自检
#
#   scripts/deploy_prod.sh --host root@1.2.3.4                       # 全流程
#   scripts/deploy_prod.sh --host root@1.2.3.4 --dry-run              # 只看 rsync 会同步什么
#   scripts/deploy_prod.sh --host root@1.2.3.4 --skip-build           # 只重启
#
# 前置（服务器上一次性做好，脚本会检查）：
#   <remote>/  .env.production（0600）、config/mcp_tokens.json（0600）、docker + compose
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE_PATH="/opt/bonusradar"
HOST=""
DOMAIN=""
SKIP_BUILD=0
DRY_RUN=0

usage() {
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-1}"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --path) REMOTE_PATH="$2"; shift 2 ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    --skip-build) SKIP_BUILD=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "unknown argument: $1" >&2; usage ;;
  esac
done

[ -n "$HOST" ] || { echo "--host 必填，例如 root@1.2.3.4" >&2; exit 2; }

RSYNC_ARGS=(-az --human-readable
  --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude='*.pyc'
  --exclude=.pytest_cache --exclude=log --exclude=backups --exclude=state
  --exclude=local.db --exclude=.env --exclude='.env.backup-*' --exclude=.env.production
  --exclude=config/mcp_tokens.json --exclude=storage)

echo "==> 1/4 同步代码到 $HOST:$REMOTE_PATH"
if [ "$DRY_RUN" -eq 1 ]; then
  rsync "${RSYNC_ARGS[@]}" --dry-run --itemize-changes --delete "$ROOT/" "$HOST:$REMOTE_PATH/"
  echo "（dry-run 结束，未改动远端）"
  exit 0
fi
ssh "$HOST" "mkdir -p '$REMOTE_PATH'"
rsync "${RSYNC_ARGS[@]}" --delete "$ROOT/" "$HOST:$REMOTE_PATH/"

echo "==> 2/4 检查远端前置文件"
ssh "$HOST" bash -s <<REMOTE
set -euo pipefail
cd '$REMOTE_PATH'
for f in .env.production config/mcp_tokens.json; do
  [ -f "\$f" ] || { echo "缺少 \$f（见 .env.production.example / config/mcp_tokens.example.json）" >&2; exit 3; }
done
command -v docker >/dev/null || { echo "远端没有 docker" >&2; exit 3; }
docker compose version >/dev/null || { echo "远端没有 docker compose 插件" >&2; exit 3; }
chmod 600 .env.production config/mcp_tokens.json
mkdir -p log
echo "前置检查通过"
REMOTE

echo "==> 3/4 重建并启动"
if [ "$SKIP_BUILD" -eq 1 ]; then
  ssh "$HOST" "cd '$REMOTE_PATH' && docker compose -f docker-compose.prod.yml up -d"
else
  ssh "$HOST" "cd '$REMOTE_PATH' && docker compose -f docker-compose.prod.yml up -d --build"
fi

echo "==> 4/4 灌卡目录种子 + 健康检查"
ssh "$HOST" "cd '$REMOTE_PATH' && docker compose -f docker-compose.prod.yml exec -T web python -m app.main seed-catalog"
ssh "$HOST" bash -s <<REMOTE
set -euo pipefail
for i in \$(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    echo "health: \$(curl -fsS http://127.0.0.1:8000/health)"
    break
  fi
  sleep 2
  [ "\$i" -eq 30 ] && { echo "web 健康检查失败，看 log/ 与 docker compose logs" >&2; exit 4; }
done
echo "mcp:     \$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/mcp || true)（401 说明 Bearer 生效）"
docker compose -f '$REMOTE_PATH/docker-compose.prod.yml' ps 2>/dev/null || true
REMOTE

if [ -n "$DOMAIN" ]; then
  echo
  echo "公网自检："
  echo "  https://$DOMAIN/health"
  echo "  https://$DOMAIN/activities"
fi
echo "完成。"
