#!/usr/bin/env bash
# 生产部署：rsync 代码 → 远端备份 → 安装依赖 → 重启服务 → 自检
#
# 支持两种远端布局（`--mode auto` 自动判断）：
#   native —— systemd + venv（bonusradars.com 现网就是这种）
#   docker —— docker compose（见 docker-compose.prod.yml）
#
#   scripts/deploy_prod.sh --host ubuntu@119.28.129.12                     # 自动判断
#   scripts/deploy_prod.sh --host ubuntu@119.28.129.12 --dry-run           # 只看同步什么
#   scripts/deploy_prod.sh --host ubuntu@119.28.129.12 --mcp-domain ops.bonusradars.com
#   scripts/deploy_prod.sh --host ubuntu@119.28.129.12 --skip-pip --skip-restart
#
# 远端一次性准备（native）：
#   /opt/bonusradar/.env（0600，含 MYSQL_* / RESEND_* / APP_BASE_URL）
#   /opt/bonusradar/config/mcp_tokens.json（0600，MCP token）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE_PATH="/opt/bonusradar"
BACKUP_ROOT="/opt/bonusradar-backups"
HOST=""
MODE="auto"
MCP_DOMAIN=""
SKIP_PIP=0
SKIP_RESTART=0
DRY_RUN=0

usage() {
  sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-1}"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --path) REMOTE_PATH="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --mcp-domain) MCP_DOMAIN="$2"; shift 2 ;;
    --skip-pip) SKIP_PIP=1; shift ;;
    --skip-restart) SKIP_RESTART=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "unknown argument: $1" >&2; usage ;;
  esac
done

[ -n "$HOST" ] || { echo "--host 必填，例如 ubuntu@119.28.129.12" >&2; exit 2; }

RSYNC_ARGS=(-az --human-readable --delete
  --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude='*.pyc'
  --exclude=.pytest_cache --exclude=log --exclude=backups --exclude=state
  --exclude=local.db --exclude='storage/*' --exclude=.claude --exclude=.pi
  --exclude='.env' --exclude='.env.*' --exclude='config/mcp_tokens.json'
  --exclude='config/wechat_activity_agent.env')

if [ "$DRY_RUN" -eq 1 ]; then
  echo "==> dry-run：本地 → $HOST:$REMOTE_PATH"
  rsync "${RSYNC_ARGS[@]}" --dry-run --itemize-changes "$ROOT/" "$HOST:$REMOTE_PATH/" | tail -40
  echo "（dry-run 结束，未改动远端）"
  exit 0
fi

if [ "$MODE" = auto ]; then
  if ssh "$HOST" "test -x '$REMOTE_PATH/.venv/bin/python'"; then MODE=native; else MODE=docker; fi
fi
echo "==> 部署模式：${MODE}（$HOST:${REMOTE_PATH}）"

echo "==> 1/5 远端备份（代码 + 数据库）"
ssh "$HOST" bash -s <<REMOTE
set -euo pipefail
STAMP=\$(date +%Y%m%d-%H%M%S)
DEST="$BACKUP_ROOT/\$STAMP"
sudo mkdir -p "\$DEST"
if [ -d '$REMOTE_PATH' ]; then
  sudo tar czf "\$DEST/code.tar.gz" --exclude='$REMOTE_PATH/.venv' --exclude='$REMOTE_PATH/log' -C "$(dirname "$REMOTE_PATH")" "$(basename "$REMOTE_PATH")"
fi
# root 走 unix socket（sudo mysql），不解析 .env 里的密码，避免引号/特殊字符踩坑
# 重定向要在 sudo 里，否则 ubuntu 写不进制备目录
sudo sh -c "mysqldump --single-transaction --default-character-set=utf8mb4 bonusradar | gzip > '\$DEST/db.sql.gz'" || true
sudo chown -R ubuntu:ubuntu "\$DEST" 2>/dev/null || true
echo "backup: \$DEST"
sudo ls -lh "\$DEST" | tail -3
REMOTE

echo "==> 2/5 同步代码"
rsync "${RSYNC_ARGS[@]}" "$ROOT/" "$HOST:$REMOTE_PATH/"

if [ "$MODE" = native ]; then
  echo "==> 3/5 安装依赖"
  if [ "$SKIP_PIP" -eq 0 ]; then
    ssh "$HOST" "cd '$REMOTE_PATH' && .venv/bin/pip install --quiet -r requirements.txt && .venv/bin/python -c 'import app.main, app.mcp_server, app.activity_dedupe; print(\"imports ok\")'"
  fi

  echo "==> 4/5 更新 systemd 单元并重启"
  ssh "$HOST" bash -s <<REMOTE
set -euo pipefail
cd '$REMOTE_PATH'
sudo install -m 644 deploy/systemd/bonusradar-mcp.service /etc/systemd/system/bonusradar-mcp.service
sudo install -m 644 deploy/systemd/bonusradar-pusher.service /etc/systemd/system/bonusradar-pusher.service
sudo systemctl daemon-reload
if [ "$SKIP_RESTART" -eq 0 ]; then
  sudo systemctl restart bonusradar
  sudo systemctl enable --now bonusradar-mcp bonusradar-pusher >/dev/null 2>&1 || true
  sudo systemctl restart bonusradar-mcp bonusradar-pusher
fi
sudo systemctl is-active bonusradar bonusradar-mcp bonusradar-pusher
REMOTE
else
  echo "==> 3/5 docker compose 重建"
  ssh "$HOST" "cd '$REMOTE_PATH' && sudo docker compose -f docker-compose.prod.yml up -d --build"
fi

echo "==> 5/5 自检"
ssh "$HOST" bash -s <<REMOTE
set -uo pipefail
for i in \$(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    echo "web  : \$(curl -fsS http://127.0.0.1:8000/health)"
    break
  fi
  sleep 2
  [ "\$i" -eq 30 ] && { echo "web 健康检查失败" >&2; exit 4; }
done
echo "api  : total=\$(curl -fsS 'http://127.0.0.1:8000/api/activities?page_size=1' | python3 -c 'import json,sys; print(json.load(sys.stdin)["total"])' 2>/dev/null || echo '?')"
code=\$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/mcp || true)
echo "mcp  : HTTP \${code}（401/406 都说明 Bearer/传输层生效）"
REMOTE

if [ -n "$MCP_DOMAIN" ]; then
  echo "==> 配置 $MCP_DOMAIN 的 nginx + 证书"
  ssh "$HOST" bash -s <<REMOTE
set -euo pipefail
if ! getent hosts "$MCP_DOMAIN" | grep -q '119\.28\.129\.12'; then
  echo "DNS 还没指向本机，跳过 nginx/证书：先加 A 记录 $MCP_DOMAIN -> 119.28.129.12" >&2
  exit 0
fi
sudo install -m 644 '$REMOTE_PATH/deploy/nginx-mcp.conf' /etc/nginx/sites-available/ops-mcp
sudo ln -sf /etc/nginx/sites-available/ops-mcp /etc/nginx/sites-enabled/ops-mcp
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d "$MCP_DOMAIN" --non-interactive --agree-tos -m admin@bonusradars.com --redirect || true
curl -fsS -o /dev/null -w "https mcp: %{http_code}\n" https://"$MCP_DOMAIN"/mcp -k || true
REMOTE
fi

echo "完成。"
