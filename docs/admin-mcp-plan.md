# 管理员 MCP / API 录入方案（调研稿）

目标：把微信群聊记录 → LLM 抽取 → 活动入库 + 卡目录补全，收敛成一套**可审计、可校验、
默认 dry-run** 的管理员接口，让 Pi（或其它 MCP 客户端）安全地写入 `activity` 表。

**已确认的落地范围（2026-11-29）**：活动相关只保留一个 `activity_ingest` 工具，
清洗在调用侧（Pi/LLM）完成；token 先用 `config/mcp_tokens.json` 人工维护；
先走 stdio，需要远程再开 HTTP。下文保留调研过程，最终以本节和 §3–§4 为准。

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

## 3. Token 管理（配置文件，人工分配）

不建表、不做自助创建。token 由管理员写进 **`config/mcp_tokens.json`**（`chmod 600`，
已 gitignore），支持明文或哈希：

```json
{
  "tokens": [
    {
      "name": "pi-local",
      "token": "br_xxxxxxxx",
      "scopes": ["activity:write", "catalog:read", "catalog:write"],
      "enabled": true
    },
    {
      "name": "alice",
      "token": "br_alice_xxx",
      "scopes": ["activity:read"],
      "user_id": "user_xxx"
    }
  ]
}
```

- 默认路径可用 `MCP_TOKENS_FILE` 覆盖；文件 world-readable 时启动会打 warning。
- 生成 token：`python -c "import secrets; print('br_' + secrets.token_urlsafe(32))"`。
- token 可选绑定 `user_id` / `username`：绑定后 `activity_search` 默认只查该用户，
  显式传别的用户会被拒绝；不绑定视为管理员 token（全量检索）。
- HTTP 传输用 `BearerAuthMiddleware`：`Authorization: Bearer <token>` → sha256 查表；
  `enabled:false` / 无 scope 直接跳过；失败 401。
- stdio 传输没有 HTTP 头，安全边界是启动它的进程，因此**不校验 token**；
  工具内 `require_scope()` 在 stdio 下直接放行。
- 权限在工具内检查（`activity:read` / `activity:write` / `catalog:read` / `catalog:write`），
  不在中间件解析 JSON-RPC body。
- 以后要自建/IdP，换成 SDK 的 `TokenVerifier + AuthSettings` 即可，工具代码不动。

## 4. 工具面（7 个）

活动相关只有一个录入工具；卡目录是「读枚举 / 搜索 / 新建 / 更新」四个动作：

```python
activity_search(page=1, page_size=20, keyword=None, bank=None, network=None,
                card_type=None, scenario=None, min_monthly_value=None,
                max_monthly_value=None, include_offline=False,
                user_id=None, username=None) -> dict
catalog_options() -> dict
catalog_list(issuer_code: str | None = None, limit: int = 500) -> dict
catalog_search(query: str, limit: int = 20) -> dict
catalog_create(issuer: dict | None = None, product: dict | None = None, dry_run: bool = True) -> dict
catalog_update(issuer: dict | None = None, product: dict | None = None, dry_run: bool = True) -> dict
activity_ingest(rows: list[dict], dry_run: bool = True, strict_catalog: bool = True) -> dict
```

- `activity_search`：只读。**不传参数 = 分页返回全部在线活动**（按月化价值降序）；
  传 `user_id`/`username` 时只返回该用户持卡可参与的活动（索引匹配）；
  **token 绑定用户时默认自动查该用户**（无需传参），显式查别人会被拒绝；
  支持 keyword / bank / network / card_type / scenario / 月化金额区间 / include_offline。
- `catalog_options`：只读，返回卡组织、卡种、国家与 `levels_by_network` 联动表。
- `catalog_list`：只读，返回完整发卡行/卡产品快照，供本地流水线在没有数据库连接时做匹配。
- `catalog_search`：只读，按 code / 名称 / 别名搜发卡行与卡产品。
- `catalog_create`：新建发卡行/卡产品；**code 已存在会报错，不覆盖**。
- `catalog_update`：更新已有项，只改传入字段，其余保持原值；code 不存在会报错。
- 两个写工具都默认 `dry_run=True`，且 dry-run 也校验 network/level 联动与 issuer 是否存在。
- `activity_ingest`：
  - `rows` 缺 `id` 自动分配（`MAX(id)+1`），`group_id` 默认 `str(id)`；
  - `strict_catalog=True`（默认）：`banks` / `product_ids` 不在目录里会**整批拒绝**并返回
    `unknown_issuers` / `unknown_product_ids`，避免写入永远匹配不到人的活动；
  - `dry_run` 默认 True，确认后传 False；不合格行落 `activity_rejected`；
  - `strict_catalog=False` 只用于历史/调试，会导入但返回未知 code 列表。

刻意不提供：读活动列表、看 rejected、读微信库、任意 SQL、任意文件读取。
这些由调用侧（Pi 脚本/本地只读工具）完成。

### 写入的两个关键约束

1. **默认 dry-run**：`activity_import` 第一次调用只返回 would-import / rejected；
   LLM 必须显式 `dry_run=False` 才落库。
2. **幂等**：建议给 `activity` 加 `source_ref VARCHAR(128) NULL UNIQUE`
   （如 `wechat:<group_id>:<message_id>`）。
   - `source_ref` 已存在 → 更新而不是重复插入；
   - LLM 重试/重复抽取不会产生重复活动；
   - 迁移只需一条 `ALTER TABLE activity ADD source_ref ...` + 唯一索引。
   - ⚠️ 已修正：`source_ref` 只够做「同渠道同消息」的幂等，跨渠道会漏。
     实际判重按活动字段做，见 `app/activity_dedupe.py` 与「本地多群抽取」一节。
   没有 `id` 的行由 server 分配（`MAX(id)+1`，单写者足够），`group_id` 默认 `str(id)`。

### 卡目录补全

补卡目录的顺序：

1. `catalog_options` 看合法 network/level 组合；
2. `catalog_search` 先模糊找（别名/银行/卡种），命中就返回已有 code；
3. 未命中 → `catalog_create(dry_run=True)` 预览；需要改已有项用 `catalog_update`；
4. 再 `dry_run=False` 落库；
5. 返回 `product_code` 给活动行使用（`product_ids` 用大写）。

发卡行不存在时，`issuer` 参数一并创建；网络/等级组合由现有
`CardCatalogService.upsert_card_product` 校验（非法组合直接报错）。

---

## 5. 微信群 → 活动 的数据流

```text
wechat-summary 本地只读脚本（Python + libsqlcipher）
        │  原始消息（group_id, message_id, 时间, 文本）
        ▼
Pi / LLM 抽取（调用侧完成）
        │  {title, banks, product_ids, regions, issue_regions,
        │   threshold_amount, discount_amount, frequency, max_times,
        │   start_time, end_time, confidence, evidence}
        │  地区用 GB/T 2260；卡 code 先用 /api/meta/card-catalog 或
        │  app/regions.py 对照，不确定就交给 catalog 参数补
        ▼
MCP: catalog_search(银行/卡名) → 缺卡则 catalog_create(issuer/product, dry_run)
        ▼
MCP: activity_ingest(rows, dry_run=True)
        │  strict_catalog 默认拒绝未知 bank/product，返回具体 code
        ▼
Pi 复核（可人工看一眼）→ activity_ingest(rows, dry_run=False)
        ▼
索引 ≤30s 追平；需要时 python -m app.main dispatch-pushes
```

抽取侧建议：

- 每条活动保留原文证据（群、消息 id、原句）在 `raw_json`，便于回溯；
- 金额/频率不确定时宁可不填（走派生默认），不要瞎猜；
- 地区必须用 GB/T 2260；卡产品先 `catalog_search`，缺的用 `catalog_create` 创建；
- 一次导入一批（10–50 条），失败行集中返回，避免逐条往返。

### 本地流水线（微信读取 + LLM + 远端 MCP 入库）

入口：`scripts/wechat_activity_ingest.py`。微信数据库只能在本地读，所以这一步**不放进 MCP**；
MCP 只负责确定性的检索/校验/写入能力，本地脚本直接复用同一套 `activity_row` / `activity_ingest`。

```bash
# 多个群一次抽取（--group 可重复）
python scripts/wechat_activity_ingest.py \
  --group "通天马牌VIP服务群" \
  --group "九分Club卡友4-农YYDS" \
  --since 2026-11-21 --until 2026-11-28 \
  --output /tmp/wechat-activities.json      # 默认 dry-run

# 确认无误后落库
python scripts/wechat_activity_ingest.py \
  --group "通天马牌VIP服务群" --group "九分Club卡友4-农YYDS" \
  --since 2026-11-21 --until 2026-11-28 --commit
```

- **发卡行 code**：统一英文缩写（`ccb` / `icbc` / `abc` / `hsbc`）；国家放在独立的
  `country_code`（`CN` / `HK` / `US`），不写进 code，也不再保留 `_cn` / `_hk` 后缀。
- **跨国家银行**：如汇丰、BOC 共用 `hsbc` / `boc`，由 `card_products.country_code`
  区分 CN/HK；`issuers.country_code = NULL` 表示多国家。迁移脚本：
  `python scripts/migrate_issuer_country.py --dry-run` / `--commit`。
- **读取**：复用 `~/.agents/skills/wechat-summary/scripts/wechat_reader.py`，只读、Keychain 取密钥；
  `--account` 默认取 skill `.env` 的 `WECHAT_ACCOUNT`。
- **远端入库**：加 `--remote-url` + `--remote-token`（或 `ACTIVITY_MCP_URL` / `ACTIVITY_MCP_TOKEN`）后，
  本地不再连 MySQL，而是通过 remote MCP 调 `catalog_list` / `catalog_create` /
  `activity_ingest`；适合「本地 Mac 扫微信、网站服务器只存数据」的部署。
- **模型**：`LLM_END_POINT` / `LLM_SECRET_KEY` / `LLM_MODEL`，优先参数，其次环境变量，
  最后读 skill `.env`；只发送群昵称、时间、正文与卡目录，不发送微信 ID/密钥。
- **多个群**：每个群独立读取、独立分批（`--max-chars`）抽取，结果合并后一次性 dry-run/入库。
- **去重**：两层，见 `app/activity_dedupe.py`。
  1. `raw_json.source_ref`（`wechat:<群>:<消息id...>`）只拦「同渠道同消息被重跑」，
     换群/换措辞/换一批消息 id 都拦不住；
  2. 真正判重用**活动字段**：发卡行 / 卡产品 / 国家 / 卡组织 / 卡种 / 门槛 /
     优惠额 / 频次 / 奖励形式 / 场景必须兼容（缺省=通配，两边都写就必须一致），
     窗口要重叠（被兜底过的窗口不参与判断），再用标题相似度分档：
     无冲突 ≥0.55、仅场景类冲突 ≥0.85、仅软字段冲突 ≥0.80；金额或发卡行冲突
     一律不合并，只进 `near_duplicates` 报告交给人看。命中 `identical` /
     `same_activity` 的行不会写库，报告里带命中 id 与相似度，可回溯。
  `--dump-rows` 可把对齐后的字段写进报告，排查误合并/漏合并。
- **默认 dry-run**：输出 `groups / candidates / invalid / duplicates / ingest`，
  `--commit` 才写 `activity`；未知 bank/product 仍走严格校验。
- **自动建卡**：LLM 可以输出「建行 / 龙卡白 / 建行大山白」这类中文名；脚本先按
  简称/全名匹配已有发卡行与卡产品（建行 → ccb，龙卡白 → ccb_platinum），
  匹配不到才生成创建计划。`--no-auto-cards` 可关闭自动创建。
- **创建规则**：新卡的 code 为 `<issuer>_auto_<hash>`，alias/display_name 保留中文名；
  卡组织/卡种/等级从活动行的 networks/card_types/min_level_weight 推导
  （等级必须符合卡组织联动表）。dry-run 只输出 `catalog_plan`，`--commit` 才落库。
- **歧义不猜**：如「汇丰」同时匹配汇丰中国/香港，该行会被**跳过**，并追加一行到
  `log/ambiguous-catalog.jsonl`（`--ambiguous-log` 可改路径）：
  `{group,title,field,value,candidates,source_message_ids,evidence}`；其它行继续入库，
  管理员可定时处理该文件后重跑。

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

| 阶段 | 内容 | 状态 |
|---|---|---|
| P1 | `app/mcp_server.py`（stdio）+ `activity_search/catalog_options/catalog_search/catalog_create/catalog_update/activity_ingest` + 自动 id + token 配置 + 测试 | ✅ |
| P2 | HTTP 传输 + Bearer middleware（同一份 server，`--transport http`） | ✅ |
| P3 | Pi/微信抽取提示词与脚本串联（不放进 MCP） | 下一步 |
| P4 | 活动判重（字段 + 标题分档，见 `app/activity_dedupe.py`） | ✅ |

依赖：`requirements.txt` 增加 `mcp==2.3.0`；HTTP 复用现有 uvicorn/starlette。

## 8. 已确认的决策

1. 活动相关只保留一个录入工具，清洗在调用侧；卡目录由 `catalog_search/catalog_create/catalog_update` 负责。
2. token 用配置文件人工维护，暂不做自助创建/数据库表。
3. 先 stdio；需要远程时 `--transport http` + Bearer token。
4. 默认 `dry_run=True`；活动引用的 bank/product 不存在时整批拒绝，不静默写入。
5. 判重不看渠道：`source_ref` 只做便宜的前置拦截，是否重复由活动字段决定，
   拿不准的进 `near_duplicates` 报告，不自动合并。
