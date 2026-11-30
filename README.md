# Bonusraders

信用卡活动情报服务。当前仓库只保留一套卡数据模型与两个存储实现：

- **卡目录即真相**：用户和活动都只能绑定 `card_products` 里已有的卡；不在目录里的卡走人工审核队列（`card_requests`）。
- **匹配走索引检索**：卡 ∩ 人所在地区 ∩ 发卡地，tantivy 内存索引（`app/activity_matcher.py`）。
- **两个存储实现**：MySQL（生产）+ 内存 Mock（测试）。旧活动表、投稿/审核、领奖提醒、文件上传均已删除。

## 安装

```bash
.venv/bin/pip install -r requirements.txt
```

## 配置

```bash
cp .env.example .env
```

关键变量：

```env
DATABASE_BACKEND=mysql            # mysql | memory
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_DATABASE=bonusradar
MYSQL_USER=bonusradar_app
MYSQL_PASSWORD=xxx
VERIFICATION_CODE_STORE=mysql     # mysql | memory
```

`DATABASE_BACKEND=memory` 是进程内存储，重启即清空，只用于本地冒烟，会自动灌入卡目录种子。

日志位置三种写法（相对路径一律相对项目根目录，不依赖启动时的工作目录）：

```env
LOG_FILE=/var/log/bonusradar/app.log   # 直接指定文件
LOG_DIR=./log                          # 只指定目录，文件名取 LOG_FILE_NAME
# 都不填 -> 只输出 stdout
```

日志目录不可写时不会让服务挂掉，会降级到 stdout 并打一条 `logging.file.unavailable`。

## 初始化

表结构由 `app/mysql_schema.py` 定义，启动时自动 `CREATE TABLE IF NOT EXISTS`。首次部署先灌入卡目录种子数据：

```bash
.venv/bin/python -m app.main seed-catalog
```

种子数据在 `app/card_catalog_seed.py`（25 家发卡行、45 张常见卡）。上线前请按目标用户持卡情况继续补充。

**没有管理后台，也没有管理接口**：补卡、发活动、上下线和卡请求都直接改库（或走导入 CLI），
常用 SQL 模板见 `docs/ops-runbook.md`。

## 启动

```bash
.venv/bin/python -m app.main serve --host 127.0.0.1 --port 8000
.venv/bin/python -m app.main serve --backend memory --port 8001   # 本地冒烟，无持久化
```

## 推送（独立任务）

绑卡这类用户操作只写库，不发邮件。命中推送是离线任务，按需手动跑或挂 cron：

```bash
.venv/bin/python -m app.main dispatch-pushes --activity-id 123   # 上线活动后推给命中用户
```

命令幂等（`activity_index_push_dispatches` 挡重复），走新表索引匹配。
旧表的卡交集推送已下线，明细见 `docs/ops-runbook.md` 第 8 节。

## 主要接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查 |
| GET | `/api/meta/activity-options` | 活动枚举 |
| GET | `/api/meta/card-catalog` | 发卡行 + 卡产品 + 枚举 |
| POST | `/api/auth/register` | 用户名 + 密码注册（邮箱可选），注册即登录 |
| POST | `/api/auth/login` | 用户名 + 密码登录 |
| POST | `/api/account/email/request-bind` / `confirm-bind` | 可选：绑定邮箱（验证码） |
| POST | `/api/account/password` | 修改密码 |
| GET | `/api/account/profile` | 会话自省（前端据此判断登录态），不接受 `user_id` |
| GET | `/api/user/cards` | 我的卡（只能出现目录里的卡） |
| POST | `/api/user/cards` | 绑卡 `{product_code, nickname?}` |
| PUT | `/api/user/cards/{id}` | 改昵称 `{nickname}`（其他字段只读） |
| POST | `/api/user/card-requests` | 提交"我想要这张卡"给运营 |
| GET | `/api/activity-index/matches` | 按索引匹配活动（游标分页） |
| GET | `/api/activity-index/matches/{id}` | 单条活动是否命中 |
| GET | `/api/activities` | 公开活动列表（新表） |
| GET | `/api/activities/{id}` | 公开活动详情（新表） |

完整路由见 `app/http_app.py`。

## 测试

```bash
./scripts/run_acceptance_tests.sh          # 全部
.venv/bin/python -m unittest tests.test_auth_password_flow -v   # 只跑登录注册
```

测试全部跑在 `MemoryRepository` 上，不需要数据库，也不需要关闭鉴权——每个用例走真实
`POST /api/auth/login` 拿 cookie（`tests/support.py` 的 `Harness.login_as`）。

接口级冒烟（需先起服务）：

```bash
.venv/bin/python -m app.main serve --backend memory &
./scripts/dev-smoke.sh                     # 注册 → me → 绑卡 → 匹配 → 登出
```

## 鉴权模型

身份只来自会话 cookie（`bonusraders_session`，HttpOnly、SameSite=Lax、30 天）：

- 未登录访问用户接口 → 401 `AUTH_REQUIRED`，请求里的 `user_id` 一律被忽略。
- 传别人的 `user_id` 一律 403 `AUTH_USER_MISMATCH`。
- 唯一的"我是谁"接口是 `GET /api/account/profile`，只读会话。
- 不提供自助关闭/注销账户接口（`close` / `reactivate` / `DELETE /api/account` 均已删除）。

## 文档

- `docs/ops-runbook.md` — 运营手册：直接改库的 SQL 模板（补卡、发新表活动、上下线、自检）
- `docs/card-and-activity-model.md` — 卡与活动数据模型（当前实现）
- `docs/mysql-schema.sql` — MySQL DDL
- `docs/auth.md` — 账号与登录（用户名/密码、可选邮箱）
- `docs/resend-integration-guide.md`
- `docs/admin-mcp-plan.md` — 管理员 MCP：单工具活动录入、token 配置文件、stdio/HTTP

## 已知遗留

- 管理后台已整体移除（页面、`/api/admin/*`、`admin_users` 表）。运营维护改为直接改库。
- "我想要这张卡"仍会入库排队，时效取决于人工处理（见 `docs/ops-runbook.md`）。
- 活动截图 LLM 解析（原 `app/activity_parser.py`）已删除，`ACTIVITY_PARSE_*` 配置与 `openai` 依赖同步移除。
- Magic Link 登录已移除：注册/登录改为用户名 + 密码，邮箱改为可选并可用于推送。

## 本地活动抽取

```bash
.venv/bin/python scripts/wechat_activity_ingest.py --group "群名" --since 2026-11-21 --until 2026-11-28
```

默认 dry-run，`--commit` 才写库；加 `--remote-url` / `--remote-token` 可让本地 Mac 调远端 MCP。
定时任务：`python scripts/install_wechat_activity_agent.py --interval 7200`。详见 `docs/admin-mcp-plan.md`。
