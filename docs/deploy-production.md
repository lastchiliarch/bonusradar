# 生产部署：扫群 → 远端入库 → 推送

```
本机 Mac（微信数据库只能在这里读）              生产服务器
┌─────────────────────────────┐        ┌──────────────────────────────────────┐
│ LaunchAgent 每小时           │        │ Caddy (TLS)                          │
│  run_wechat_activity_agent.sh│        │  ├── mail.example.com  → web:8000    │
│   └ wechat_reader.py         │        │  └── ops.example.com/mcp → mcp:8765  │
│   └ LLM 抽取 → 活动行        │──HTTPS→│ mcp    : MCP activity_ingest         │
│   └ 水位 state/*.json        │        │        └ 判重(字段+标题) → MySQL      │
└─────────────────────────────┘        │ web    : 站点 + 公开活动 API          │
                                       │ pusher : dispatch-pushes --loop 300   │
                                       │          └ 命中用户 → 邮件（幂等）     │
                                       └──────────────────────────────────────┘
```

判断原则：**微信只能在本地读，所以 `扫群` 永远在本机；活动数据与推送只在服务器。**

## 1. 服务器一次性准备

```bash
# 装 docker + compose 插件（Debian/Ubuntu）
curl -fsSL https://get.docker.com | sh

# 目录与配置
mkdir -p /opt/bonusradar && cd /opt/bonusradar
# 首次部署：先用 deploy 脚本同步代码（见下），然后：
cp .env.production.example .env.production && chmod 600 .env.production
vi .env.production        # MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD / RESEND_* / APP_BASE_URL / MCP_ALLOWED_HOSTS
cp config/mcp_tokens.example.json config/mcp_tokens.json && chmod 600 config/mcp_tokens.json
```

`config/mcp_tokens.json` 里给本机 Mac 单独一个 token（`name: "pi-mac"`），
scope 至少 `activity:write` + `catalog:read` + `catalog:write`。

Caddy（自动 HTTPS）：

```bash
cp deploy/Caddyfile /etc/caddy/Caddyfile   # 先改域名
systemctl reload caddy
```

## 2. 部署

```bash
scripts/deploy_prod.sh --host root@<server> --domain ops.example.com
scripts/deploy_prod.sh --host root@<server> --dry-run      # 只看会同步什么
```

脚本做的事：rsync 代码 → 远端前置检查（`.env.production` / tokens / docker）→
`docker compose -f docker-compose.prod.yml up -d --build` → 灌卡目录种子 → 健康检查。

对外只暴露 `127.0.0.1:8000`（web）和 `127.0.0.1:8765`（MCP），由 Caddy 反代 + TLS。

## 3. 本机 Mac 的扫群 agent

**读微信走专属 app**（TCC 只授权一次，见第 3.5 节）：

```bash
# 构建/更新 app（只在「账号变了」或「app 代码变了」时需要）
.venv/bin/python deploy/reader-app/build_reader_app.py
# 只同步群白名单（加群/删群用这个，不重建、不用重新授权）
.venv/bin/python deploy/reader-app/build_reader_app.py --sync-only
```

```bash
cp config/wechat_activity_agent.env.example config/wechat_activity_agent.env
chmod 600 config/wechat_activity_agent.env
# 填：WECHAT_ACTIVITY_MODE=remote / ACTIVITY_MCP_URL=https://ops.example.com/mcp
#     ACTIVITY_MCP_TOKEN=<上面那个 pi-mac token> / WECHAT_ACTIVITY_GROUPS=...

# 先空跑一轮验证链路（不入库、不推信）
scripts/run_wechat_activity_agent.sh --dry-run

# 挂 LaunchAgent（每小时；--now 立刻跑一轮）
.venv/bin/python scripts/install_wechat_activity_agent.py --interval 3600 --now
```

日志：`log/wechat-activity-agent.log`（stdout）、`log/wechat-activity-agent.err.log`（stderr）。
水位：`state/wechat_activity_watermark.json`，只有「本轮无 error/invalid/ambiguous 且入库成功」才前进。

> 为什么是 LaunchAgent 不是 cron：cron 起的进程不在用户的 GUI 会话里，
> 读不到登录钥匙串、也打不开微信容器。

## 3.5 专属微信读取 app（`BonusRadarWeChatReader.app`）

目的：macOS 的 TCC 认进程身份，Homebrew python 没有稳定签名，会反复弹
「python3.14 想访问其他 App 的数据」。把读库动作收进一个固定 bundle id 的 app，
**只给这个 app 授权一次**。

| 固化在签名里（改了就重建+重新授权） | 外部配置（随时改，不用重建） |
|---|---|
| 微信账号 wxid、容器目录名 | 群白名单：`~/Library/Application Support/BonusRadar/reader-policy.json` |
| 能力边界：只读消息、三种取数方式、跨度 ≤26h、条数 ≤1500 | —— |
| 只接受 stdin JSON，argv 仅 `--check` | —— |

**授权一次即可永久生效**：TCC 会把「读微信容器」算在**上级进程**头上（
`tccd` 日志里 `responsible=python…`、`accessing=local.bonusradar.wechat-reader`），
而 Homebrew 的 python 路径带版本号（`…/3.14.6/…`），`brew upgrade` 一升级就换二进制、
授权失效 → 又弹窗。所以本仓库把解释器固定在**不会变**的路径：

```
~/Library/Application Support/BonusRadar/runtime/Python.framework/Versions/3.14/
    Resources/Python.app/Contents/MacOS/Python      ← .venv/bin/python 指向它
```

```bash
# 授权（只需一次，之后 brew 升级也不会再问）
# 系统设置 → 隐私与安全性 → 完全磁盘访问权限 → + → 上面这个 Python.app
#                       → + → BonusRadarWeChatReader.app

# 验证
~/Applications/BonusRadarWeChatReader.app/Contents/MacOS/BonusRadarWeChatReader --check

# 加群：改 config/wechat_activity_agent.env 的 WECHAT_ACTIVITY_GROUPS，
#       wrapper 每轮会自动 --sync-only 同步；手动同步：
.venv/bin/python deploy/reader-app/build_reader_app.py --sync-only
```

> 注意：白名单是配置文件，所以**任何能写这个文件的人都能扩大 app 的可读范围**
> （仍然只限群消息、有跨度/条数上限，也读不到单聊）。文件权限 0600。
> 换微信账号或换机器才需要重建 app，重建后要重新授权一次。

## 4. 推送是怎么触发的

`pusher` 容器每 300 秒跑一次 `python -m app.main dispatch-pushes`：

* 用索引匹配「用户持卡 ∩ 地区 ∩ 发卡地 ∩ 等级 ∩ 名额」；
* 写 `activity_index_push_dispatches` 去重，同一 (活动, 用户) 不会重复发信；
* `push_min_value_amount` 是用户侧的金额门槛。

所以链路是「扫群 → MCP 入库 → ≤5 分钟自动推送」，本地不需要等推送结果。

单条重推/补推：

```bash
docker compose -f docker-compose.prod.yml exec web python -m app.main dispatch-pushes --activity-id 123
```

## 5. 验证清单

| 检查 | 命令 | 期望 |
|---|---|---|
| 站点 | `curl -fsS https://mail.example.com/health` | `{"status":"ok"}` |
| QPS/接口 | `curl -fsS https://mail.example.com/api/activities?page_size=3` | 有 items |
| MCP 鉴权 | `curl -s -o /dev/null -w '%{http_code}' https://ops.example.com/mcp` | `401` |
| MCP 入库 | `scripts/run_wechat_activity_agent.sh --dry-run` | 报告里 `ingest.dry_run=true` |
| 判重 | 同一条活动跑两遍 | 第二遍 `duplicates` 有值、`imported=0` |
| 推送 | `docker compose logs -f pusher` | `dispatched=… failed=0` |

## 6. 日常运维

```bash
# 日志
docker compose -f docker-compose.prod.yml logs -f web mcp pusher
tail -f log/bonusradar.log

# 重启单个服务
docker compose -f docker-compose.prod.yml restart mcp

# 备份
docker compose -f docker-compose.prod.yml exec -T mysql \
  mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction bonusradar | gzip > backup-$(date +%F).sql.gz

# 判重队列（重复活动）
.venv/bin/python scripts/activity_dedupe_ops.py list
.venv/bin/python scripts/activity_dedupe_ops.py merge --keep 12 --drop 36 --commit

# 回滚
git checkout <上一个 tag> && scripts/deploy_prod.sh --host root@<server>
```

## 7. 已知注意点

* `MCP_ALLOWED_HOSTS` 必须包含本地 Mac 访问时用的 Host（`ops.example.com`），
  否则 MCP SDK 的 transport security 会直接拒绝请求。
* MySQL 容器用 UTC（`--default-time-zone=+00:00`），活动时间是 unix 秒，展示层负责转 +08。
* 判重以活动字段为准（`app/activity_dedupe.py`）：金额/发卡行冲突绝不自动合并，
  拿不准的进 `near_duplicates`，用 `activity_dedupe_ops.py` 人工确认。
* `EMAIL_PROVIDER=fake` 时推送只写日志、不发信，用于灰度验证。
