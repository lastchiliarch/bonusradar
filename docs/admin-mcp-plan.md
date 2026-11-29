# 管理员 MCP / API 录入方案（调研稿）

目标：把微信群聊记录 → LLM 抽取 → 活动入库 + 卡目录补全，收敛成一套**可审计、可校验、
默认 dry-run** 的管理员接口，让 Pi（或其它 MCP 客户端）安全地写入 `activity` 表。

结论先说：

1. **用官方 MCP Python SDK（`mcp==2.3.0`）做 MCP server**，比自建 JSON-RPC 省事，依赖可控。
2. **先做 stdio 本地 server**（Pi 直接拉起进程，无网络面），需要远程时同一份代码加
   `--transport streamable-http` + Bearer token。
3. **不要用 SDK 的 OAuth 资源服务器那一套**（要求 issuer/discovery），内部运营用
   **数据库 PAT + Authorization: Bearer** 更轻；SDK 的 `TokenVerifier` 可以以后接 IdP 再上。
4. 写入接口全部**默认 `dry_run=True`**，校验/落库复用现有 `activity_row` 契约与
   `activity_import`，卡目录复用 `CardCatalogService.upsert_issuer/upsert_card_product`。

---

## 1. MCP Python SDK 事实（已在 Python 3.14 venv 验证）

```bash
pip install "mcp==2.3.0"          # 需要 Python >= 3.10
```

- 入口：`from mcp.server import MCPServer`（v2 不再叫 `FastMCP`；没有 `from mcp import MCPServer`）。
- 工具：`@mcp.tool()`，名称/描述/参数 schema 从函数签名与 docstring 生成。
- 传输：
  - `mcp.run()` → stdio（默认）；
  - `mcp.run(transport="streamable-http")` → `http://127.0.0.1:8000/mcp`；
  - `mcp.streamable_http_app()` → 返回 Starlette app，可挂到现有 FastAPI；**挂载时必须由宿主
    lifespan 进入 `mcp.session_manager.run()`**，否则首个请求报
    `RuntimeError: Task group is not initialized`。
- HTTP 安全默认只接受 localhost；部署到真实域名要传
  `transport_security=TransportSecuritySettings(allowed_hosts=[...], allowed_origins=[...])`，
  否则全部 `421 Misdirected Request`。
- 官方鉴权模型是 OAuth 2.1 resource server：
  `TokenVerifier`（`verify_token(token) -> AccessToken | None`）+ `AuthSettings(issuer_url=...,
  resource_server_url=..., required_scopes=[...])`；会额外暴露
  `/.well-known/oauth-protected-resource/...`。
  **stdio 和内存测试根本不经过鉴权**，安全边界是启动它的进程。
- 依赖增量（`mcp==2.3.0`）：`mcp-types`、`httpx2`、`sse-starlette`、`pyjwt[crypto]`、
  `opentelemetry-api`、`jsonschema`、`starlette`、`pydantic`、`uvicorn`。
  现有环境 `fastapi 0.135.3 / starlette 1.10.0 / pydantic 2.14.4` 满足要求；`httpx2` 与现有
  `httpx==0.28.1` 是不同包，可共存。

### Pi 侧配置

stdio（推荐第一步，项目级 `.pi/mcp.json`，需要 project trust）：

```json
{
  "mcpServers": {
    "bonusradar": {
      "command": ".venv/bin/python",
      "args": ["-m", "app.mcp_server"],
      "cwd": "/Users/siconghuang/src/bonusradar",
      "description": "Bonusradar 活动录入、校验与卡目录维护",
      "exposure": "deferred"
    }
  }
}
```

HTTP（远程/多机）：

```json
{
  "mcpServers": {
    "bonusradar": {
      "url": "https://ops.example.com/mcp",
      "headers": { "Authorization": "Bearer ${BONUSRADAR_MCP_TOKEN}" },
      "description": "Bonusradar 活动录入（管理员 token）",
      "exposure": "deferred"
    }
  }
}
```

Pi 带 `Authorization` 头时不会走 OAuth；未带且服务端 401 才会尝试登录。

---

## 2. 传输选择

| 方案 | 鉴权 | 优点 | 代价 |
|---|---|---|---|
| **A. 独立 stdio 进程** | 进程边界（env） | 最少代码、无网络暴露、本地 Pi 即用 | 只能本机 |
| **B. 独立 HTTP 进程** | Bearer PAT | 远程 Pi/多机；与 API 解耦 | 要管端口、TLS、allowlist |
| C. 挂进现有 FastAPI | Bearer PAT | 复用 8000 端口 | lifespan/session_manager、transport_security、CORS 都要处理 |

推荐顺序：**A → B**。C 等确实需要单端口时再做。

`app/mcp_server.py` 骨架：

```python
from mcp.server import MCPServer

mcp = MCPServer("bonusradar-ops", instructions="活动录入前先 validate，默认 dry_run。")

@mcp.tool()
def activity_validate(rows: list[dict]) -> dict:
    """只校验不写库：返回每行的错误与规范化预览。"""
    ...

if __name__ == "__main__":
    mcp.run()  # stdio；远程时改 run(transport="streamable-http")
```

---

## 3. Token 管理（轻量方案）

### 数据表 `admin_tokens`

```sql
CREATE TABLE admin_tokens (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(64) NOT NULL,
  token_hash CHAR(64) NOT NULL,        -- sha256(token)，只存哈希
  token_prefix VARCHAR(16) NOT NULL,   -- 便于识别，如 "br_" + 前 6 位
  scopes JSON NOT NULL,                -- ["activity:write","catalog:write"]
  created_by VARCHAR(64) NOT NULL,
  expires_at DATETIME(3) DEFAULT NULL,
  revoked_at DATETIME(3) DEFAULT NULL,
  last_used_at DATETIME(3) DEFAULT NULL,
  created_at DATETIME(3) NOT NULL,
  UNIQUE KEY uniq_admin_tokens_hash (token_hash),
  KEY idx_admin_tokens_name (name)
);
```

复用现有 `app/auth_support.py`：

- `generate_auth_token()` = `secrets.token_urlsafe(32)`；
- `hash_auth_token()` = `sha256`；查询按哈希走唯一索引，无需逐条 compare。

### CLI（沿用 `python -m app.main`）

```bash
python -m app.main admin-token create --name pi-local \
  --scope activity:write --scope catalog:write --expires-days 90
# 只打印一次明文 token（形如 br_xxx）

python -m app.main admin-token list
python -m app.main admin-token revoke --name pi-local
```

### 校验中间件（HTTP 传输）

自己写一个 Starlette middleware，而不是 SDK 的 OAuth：

1. 取 `Authorization: Bearer <token>`；
2. `sha256` 查 `admin_tokens`，检查 revoked/expires；
3. 把 token 记录放进 `contextvars.ContextVar`，供工具内 `require_scope()` 使用；
4. 按 token 复用现有 `SlidingWindowRateLimiter`（如 60 次/分钟）；
5. `last_used_at` 最多每 60s 更新一次，避免每个请求写库；
6. 401 时返回 `WWW-Authenticate: Bearer`，不暴露 token 是否存在。

工具内做 scope 检查（比在 middleware 里解析 JSON-RPC body 简单、可靠）：

```python
def require_scope(scope: str) -> None:
    token = current_admin_token()
    if token is None or scope not in token.scopes:
        raise PermissionError(f"missing scope: {scope}")
```

### 为什么不用 OAuth / JWT

- 现在只有一个内部使用方（Pi），没有第三方授权需求；
- SDK 的 `AuthSettings` 必须配置 `issuer_url`，等于凭空多一个授权服务器；
- 以后真要接企业 IdP，只需把 middleware 换成 SDK 的 `TokenVerifier` + `AuthSettings`，
  工具代码不用动。

---

## 4. 工具面（建议 10 个以内）

| 工具 | scope | 作用 |
|---|---|---|
| `activity_contract` | read | 返回合法字段、枚举、示例（模型先读这个） |
| `region_resolve(names)` | read | 中文省市名 → GB/T 2260 码（复用 `app/regions.py`） |
| `catalog_search(query)` | read | 按 code/名称/别名/银行搜卡目录 |
| `catalog_ensure_product(product, issuer?, dry_run=True)` | catalog:write | 缺卡时补发卡行/卡产品（复用 upsert 校验） |
| `activity_validate(rows)` | read | 只校验，返回每行 errors + 规范化预览 |
| `activity_import(rows, dry_run=True)` | activity:write | 写 `activity` / `activity_rejected`，默认 dry-run |
| `activity_get(id)` / `activity_list(status?, keyword?)` | read | 查已入库活动 |
| `activity_rejections(limit=20)` | read | 看最近被拒原因 |
| `push_dispatch(activity_id?)` | push:write | 可选：导入后触发新表推送 |

刻意**不**提供的：读微信数据库、任意 SQL、任意文件读取。微信读取继续走现有
`wechat-summary` skill 的本地只读脚本，MCP 只接收结构化候选。

### 写入的两个关键约束

1. **默认 dry-run**：`activity_import` 第一次调用只返回 would-import / rejected；
   LLM 必须显式 `dry_run=False` 才落库。
2. **幂等**：建议给 `activity` 加 `source_ref VARCHAR(128) NULL UNIQUE`
   （如 `wechat:<group_id>:<message_id>`）。
   - `source_ref` 已存在 → 更新而不是重复插入；
   - LLM 重试/重复抽取不会产生重复活动；
   - 迁移只需一条 `ALTER TABLE activity ADD source_ref ...` + 唯一索引。
   没有 `id` 的行由 server 分配（`MAX(id)+1`，单写者足够），`group_id` 默认 `str(id)`。

### 卡目录补全

`catalog_ensure_product` 的顺序：

1. `catalog_search` 先模糊找（别名/银行/卡种），命中就返回已有 code；
2. 未命中 → `catalog_ensure_product(dry_run=True)` 预览要创建的 issuer/product；
3. 再 `dry_run=False` 落库；
4. 返回 `product_code` 给活动行使用（`product_ids` 用大写）。

发卡行不存在时，`issuer` 参数一并创建；网络/等级组合由现有
`CardCatalogService.upsert_card_product` 校验（非法组合直接报错）。

---

## 5. 微信群 → 活动 的数据流

```text
wechat-summary 本地只读脚本（Python + libsqlcipher）
        │  原始消息（group_id, message_id, 时间, 文本）
        ▼
Pi / LLM 抽取（半结构化）
        │  {source_ref, title, banks, product_ids, regions, issue_regions,
        │   threshold_amount, discount_amount, frequency, max_times,
        │   start_time, end_time, confidence, evidence}
        ▼
MCP: region_resolve → catalog_search → catalog_ensure_product(dry_run)
        ▼
MCP: activity_validate（迭代修错）
        ▼
MCP: activity_import(dry_run=True) → 人工/Pi 复核
        ▼
MCP: activity_import(dry_run=False)
        ▼
索引 ≤30s 追平；需要时 push_dispatch
```

抽取侧建议：

- 每条活动必须带 `source_ref` 与原文证据（群、消息 id、原句），便于回溯；
- 金额/频率不确定时宁可不填（走派生默认），不要瞎猜；
- 地区必须经 `region_resolve`，不要让模型直接写 `41`；
- 卡产品必须经 `catalog_search`/`catalog_ensure_product`，不要直接造 code；
- 一次导入一批（10–50 条），失败行集中返回，避免逐条往返。

---

## 6. 安全与运维

- **最小权限**：token 只给需要写的人/进程；`activity:write` 与 `catalog:write` 分开授权。
- **审计**：每个写工具记录 `token_id / tool / activity_ids / dry_run / result`；
  初期写 JSON 日志即可，量大再加 `admin_audit_logs` 表。
- **限流**：按 token 复用 `SlidingWindowRateLimiter`。
- **不进公网明文**：HTTP 只走 TLS；`transport_security` 明确 allowlist；必要时加 IP 白名单。
- **备份**：破坏性操作前照旧 `mysqldump`。
- **版本钉住**：`mcp==2.3.0`；升级前跑一遍 Inspector（`mcp dev`）和契约测试。

---

## 7. 实施阶段与工作量

| 阶段 | 内容 | 估时 |
|---|---|---|
| P1 | `app/mcp_server.py`（stdio）+ 只读/校验/导入 + 卡目录 + region + contract；`admin_tokens` 表与 CLI；测试 | 0.5–1 天 |
| P2 | HTTP 传输 + Bearer middleware + 限流 + 审计日志 | 0.5 天 |
| P3 | `source_ref` 幂等迁移 + 重导入/更新语义 | 0.5 天 |
| P4 | 微信抽取提示词/脚本串起来（Pi skill 或独立脚本） | 0.5–1 天 |
| P5 | 可选：`push_dispatch`、运营页面、OAuth/IdP | 按需 |

依赖改动：`requirements.txt` 增加 `mcp==2.3.0`；其余复用现有 FastAPI/Pydantic/MySQL 组件。

---

## 8. 需要确认的决策

1. **先 stdio 还是直接 HTTP？**（建议 stdio）
2. **token 权限粒度**：一个全能 token，还是 `activity:write` / `catalog:write` 分开？（建议分开）
3. 是否接受给 `activity` 加 `source_ref`（幂等键）？
4. 卡产品创建是否允许 MCP 自动落库，还是必须 `dry_run=False` 二次确认？（建议二次确认）
