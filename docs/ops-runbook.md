# 运营手册：直接改库

管理后台和 `/api/admin/*` 已整体移除，用户投稿/审核流程也已删除。补卡、发活动（新表导入）、
上下线、卡请求队列全部直接改库或走 CLI。这份文档就是原先那些按钮的 SQL 替代品。

## 0. 约定

**连接数据库**

```bash
mysql -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_USER" -p "$MYSQL_DATABASE"
```

**时间**：库里全部是 UTC。写 `UTC_TIMESTAMP(3)` 或显式 UTC 字面量
（`'2026-01-01 00:00:00.000'`），不要用本地时间。新表 `activity` 的时间是 unix 秒。

**状态码**

| 表.列 | 值 |
|---|---|
| `activity.status` | 1 在线 / 0 下线（不再有审核态） |
| `users.status` | 10 pending_verification / 20 active / 30 suspended / 40 closed / 90 deleted |
| `card_requests.status` | pending / accepted / rejected |

**三条硬规则**（导入 CLI 会校验，手写 SQL 不会）：

1. 集合字段（银行卡/地区/卡种等）用 `["ALL"]` 表示不限，**不允许空数组**。
2. 地区码必须是 GB/T 2260：省 2 位、市 4 位；`start_time < end_time`（unix 秒）。
3. 新活动上线不会自动推送。要推送就按第 8 节手动触发一次。

改完记得跑第 9 节的自检 SQL。

---

## 0.1 从旧版本升级（只需做一次）

旧版本自带一个管理后台。页面和接口删掉后，数据库里还会残留两张东西：

```sql
-- 后台账号表已经没有任何代码引用，可以直接删
DROP TABLE IF EXISTS admin_users;

-- 旧的 `auth_sessions` 后台会话（session_type 可能是 admin / admin_auth）一并作废
UPDATE auth_sessions
SET status = 'revoked', revoked_at = UTC_TIMESTAMP(3)
WHERE session_type <> 'user' AND status = 'active';
```

`admin_users` 里的密码哈希是邮箱 + 口令的 PBKDF2 值，如果那份备份还在，顺手把对应邮箱的
口令也换掉。

## 1. 补卡：发卡行

```sql
INSERT INTO issuers (code, name, country_code, is_active, created_at, updated_at)
VALUES ('cmb_cn', '招商银行', 'CN', 1, UTC_TIMESTAMP(3), UTC_TIMESTAMP(3))
ON DUPLICATE KEY UPDATE
  name = VALUES(name),
  country_code = VALUES(country_code),
  updated_at = UTC_TIMESTAMP(3);
```

`code` 用小写 + 下划线（`cmb_cn`、`hsbc_hk`），一旦被 `user_cards` / `activity_cards` 引用就不要再改。

## 2. 补卡：卡产品

```sql
INSERT INTO card_products
  (code, display_name, issuer_code, network_code, level_code, type_code, is_active, created_at, updated_at)
VALUES
  ('cmb_classic_platinum', '招商银行经典白金卡', 'cmb_cn', 'visa', 'platinum', 'credit', 1, UTC_TIMESTAMP(3), UTC_TIMESTAMP(3))
ON DUPLICATE KEY UPDATE
  display_name = VALUES(display_name),
  issuer_code = VALUES(issuer_code),
  network_code = VALUES(network_code),
  level_code = VALUES(level_code),
  type_code = VALUES(type_code),
  updated_at = UTC_TIMESTAMP(3);
```

枚举（写错前端下拉框会对不上）：

- `network_code`：`unionpay` / `visa` / `mastercard` / `amex`
- `type_code`：`credit` / `debit`
- `level_code` 必须属于对应卡组织：
  - unionpay：`standard` `gold` `platinum` `diamond`
  - visa：`classic` `gold` `platinum` `signature` `infinite`
  - mastercard：`standard` `gold` `platinum` `world` `world_elite`
  - amex：`green` `gold` `platinum` `centurion`

`display_name` 就是用户在绑卡页看到的名称，写全称（"招商银行经典白金卡"），不要写别名。

**想走校验而不是裸 SQL**，用这两行等价于原来的管理接口（会校验 issuer / network / level）：

```bash
.venv/bin/python - <<'PY'
from app.main import build_services, create_repository
catalog = build_services(create_repository())["catalog_service"]
print(catalog.upsert_card_product({
    "code": "cmb_classic_platinum", "display_name": "招商银行经典白金卡",
    "issuer_code": "cmb_cn", "network_code": "visa", "level_code": "platinum", "type_code": "credit",
}))
PY
```

批量灌种子仍是 `python -m app.main seed-catalog`（只 upsert，不会把已停用的卡重新激活）。

停用一张卡（已绑定它的用户保留历史，但新用户选不到）：

```sql
UPDATE card_products SET is_active = 0, updated_at = UTC_TIMESTAMP(3) WHERE code = 'xxx';
```

## 3. 发活动

旧 `wool_activities` 的写入/审核流程已移除，发活动统一走下面的新表导入。

## 3.1 发活动（新 `activity` 表：推荐）

新表是索引和公共活动页的数据源，写入只走 CLI（先校验，不合格行落 `activity_rejected`）：

```bash
# 1) 准备行（JSON 数组或 JSONL 都行）
cat > /tmp/rows.json <<'JSON'
[
  {
    "id": 9001,
    "title": "工行信用卡支付宝满20000随机减30-128",
    "group_id": "icbc-ali-2026q4",
    "banks": ["ICBC"],
    "networks": ["UNIONPAY"],
    "card_types": ["CREDIT"],
    "product_ids": ["icbc_platinum"],
    "countries": ["CN"],
    "regions": ["ALL"],
    "issue_regions": ["ALL"],
    "merchant_regions": ["ALL"],
    "frequency": "monthly",
    "max_times": 1,
    "threshold_amount": 20000,
    "discount_amount": 79,
    "audience": "all",
    "quota_status": "fresh",
    "start_time": 1798732800,
    "end_time": 1799942400,
    "raw_json": {"summary": "支付宝收款满 2 万随机减", "description": "细则见群公告"}
  }
]
JSON

# 2) 先干跑看错误，不落库
python -m app.main import-activities --file /tmp/rows.json --dry-run

# 3) 真写（MySQL 走 DATABASE_BACKEND=mysql）
python -m app.main import-activities --file /tmp/rows.json
```

硬规则（接口不会兜底，写错直接 400 并落 `activity_rejected`）：

* 集合字段用 `["ALL"]` 表示不限，**不允许空数组**；
* 地区用 GB/T 2260：省 2 位（`41`）、市 4 位（`4101`），未知码会被拒；
* `scenario`（还款/加油/境外…）、`risk_level`（low/medium/high）、`stack_group`、
  `need_location_change` 都可选；枚举写错会被拒，`stack_group` 最长 64 字符；
* `audience` / `quota_status` / `frequency` / `reward_form` 枚举拼错会报错，不静默降级；
* `monthly_value` 不填时按 `discount_amount × max_times × 周期系数` 派生。

名额状态由运营独立维护（写完 ≤30s 重载生效，不下发推送）：

```sql
UPDATE activity
SET quota_status = 'fresh',            -- unknown / fresh / tight / gone
    quota_checked_at = UTC_TIMESTAMP(3),
    updated_at = UTC_TIMESTAMP(3)
WHERE id = 9001;
```

排查「活动填了却没上线」：

```sql
SELECT id, source_id, errors, created_at
FROM activity_rejected ORDER BY id DESC LIMIT 20;
```

可见性窗口：写库只改 MySQL，索引按 `ACTIVITY_RELOAD_INTERVAL_SECONDS`（默认 30s）轮询追平；
公共页同理。要立刻看到，单 worker 重启进程即可。

### 从旧表切到新表（一次性）

旧表的写入/审核流程已删除，历史在线活动只能通过下面的回填工具一次性搬进新表
（**复用旧 id**，带 `raw_json.bridge="legacy_wool"` 标记）：

```bash
# 1) 先看会同步多少条、有没有 id 撞车
python -m app.main sync-legacy-activities --dry-run

# 2) 真回填（幂等，可重复跑）
python -m app.main sync-legacy-activities

# 3) 验证公共页已经切到新表（新表有行后 auto 自动切）
curl -s "$APP_BASE_URL/api/activities?page=1&page_size=1" | head -c 300
```

桥接规则（重要）：

* 新表行 id = 旧活动 id，所以旧详情链接不需要改；
* 新表里已有 **非桥接行**（运营用 `import-activities` 导入的）时，同 id 的旧活动
  **跳过并打 `activity.bridge.conflict` 日志**，绝不覆盖运营数据——迁移期请给导入数据
  留出与旧表不重叠的 id 段；
* 回填失败只记日志，不影响其它活动；
* 旧表没有可信地区码，桥接行的 `regions` / `issue_regions` 一律 `["ALL"]`（宁可多匹配），
  需要地区精度就用 `import-activities` 重新录。

公共页数据源开关（`ACTIVITY_PUBLIC_SOURCE`）：

| 值 | 行为 |
|---|---|
| `auto`（默认） | 新表有数据就读新表，否则回退旧 `wool_activities` |
| `activity` | 强制读新表 |
| `legacy` | 强制读旧表（新表出问题时的回滚开关） |

两套 id 空间不同，只按整表切换、不按 id 混读。切到新表后，旧表的详情链接会 404 属于预期。

注意「可见」和「可匹配」是两个开关：公共页看 `ACTIVITY_PUBLIC_SOURCE`；用户匹配还需要
`ACTIVITY_INDEX_ENABLED=1`（否则索引不轮询，`/api/activity-index/matches` 一直 503，前端停留在旧匹配兜底）。

## 6. "我想要这张卡"队列

```sql
SELECT id, user_id, input_text, nickname, note, created_at
FROM card_requests
WHERE status = 'pending'
ORDER BY created_at DESC
LIMIT 50;
```

老库升级由 `ensure_schema()` 在启动时自动完成（`app/mysql_schema.py` 里的
`MYSQL_COLUMN_RENAMES / MYSQL_COLUMN_MIGRATIONS / MYSQL_COLUMN_DROPS`），部署新代码重启即可，
不需要手工跑 DDL。下面只是等价 SQL，排障时对照用：

```sql
ALTER TABLE card_requests ADD COLUMN nickname VARCHAR(64) DEFAULT NULL AFTER input_text;
ALTER TABLE card_products ADD COLUMN alias VARCHAR(64) DEFAULT NULL AFTER display_name;
ALTER TABLE user_cards CHANGE COLUMN user_label nickname VARCHAR(64) DEFAULT NULL;
ALTER TABLE user_cards DROP COLUMN is_primary, DROP COLUMN opened_at;
```

别名（`card_products.alias`）是卡友通用简称，给所有用户看；昵称（`user_cards.nickname`）只给本人看。

**注意**：审核只改状态，不会自动把卡加进目录。接受一个新卡的正确顺序是：

1. 先按第 1、2 节把发卡行和卡产品写入 `issuers` / `card_products`；
2. 再标记请求：

```sql
UPDATE card_requests
SET status = 'accepted', reviewed_by = 'ops', reviewed_at = UTC_TIMESTAMP(3)
WHERE id = 456 AND status = 'pending';
```

拒绝：

```sql
UPDATE card_requests
SET status = 'rejected', reviewed_by = 'ops', reviewed_at = UTC_TIMESTAMP(3)
WHERE id = 456 AND status = 'pending';
```

用户重新绑卡后才能选到这张卡。

## 8. 推送（独立任务，和绑卡请求完全解耦）

绑卡接口只写库，不发任何邮件。推送是离线任务，想发就手动跑（也可挂 cron）：

```bash
# 上线新活动后给命中用户发通知
.venv/bin/python -m app.main dispatch-pushes --activity-id 123

# 不给全量用户发，只补某个人
.venv/bin/python -m app.main dispatch-pushes --user-id user_abc
```

推送只有一条链路：新表 + 索引匹配（卡 ∩ 地区 ∩ 发卡地 ∩ 等级 ∩ 名额），
去重表 `activity_index_push_dispatches`。**旧表的卡交集推送已下线**，相关代码与
`activity_push_dispatches` 表都会在升级时清掉。

命令幂等，输出形如 `dispatched=3 skipped=1 failed=0`，并尊重：

* `users.push_email_enabled` / `push_min_value_amount`（月化价值门槛）；
* 用户省市与卡的 `issue_region`（地区/分行不符不推）；
* `quota_status='gone'`（索引层直接排除）；
* `ACTIVITY_INDEX_ENABLED` **不需要打开**：命令会自己把新表行灌进索引再算。

## 9. 发布后自检

```sql
-- 9.1 在线活动有没有脏字段（返回 0 行才对）
SELECT id, title
FROM activity
WHERE status = 1
  AND (title = '' OR start_time >= end_time);

-- 9.2 卡请求队列水位
SELECT COUNT(*) AS pending_card_requests
FROM card_requests WHERE status = 'pending';

-- 9.3 已经过期但还在线的活动（该下架了）
SELECT id, title, end_time
FROM activity
WHERE status = 1 AND end_time < UNIX_TIMESTAMP();

-- 9.4 导入被拒的原因（活动填了却没上线，先看这里）
SELECT id, source_id, errors, created_at
FROM activity_rejected ORDER BY id DESC LIMIT 20;
```

下架一条新表活动：

```sql
UPDATE activity SET status = 0, updated_at = UTC_TIMESTAMP(3) WHERE id = 9001;
```

## 10. 其它常用

```sql
-- 用户持卡
SELECT u.username, uc.product_code, p.display_name, p.alias, uc.nickname, uc.created_at
FROM user_cards uc
JOIN users u ON u.user_uid = uc.user_id
JOIN card_products p ON p.code = uc.product_code
WHERE u.username = 'alice' AND uc.deleted_at IS NULL;

-- 某张卡命中哪些线上活动
SELECT id, title, end_time
FROM activity
WHERE status = 1
  AND (JSON_CONTAINS(product_ids, JSON_QUOTE('HSBC_HK_PULSE'))
       OR JSON_CONTAINS(product_ids, '"ALL"'))
ORDER BY end_time;

-- 踢掉某个用户的所有会话（改密码/出事时）
UPDATE auth_sessions
SET status = 'revoked', revoked_at = UTC_TIMESTAMP(3)
WHERE user_uid = 'user_alice' AND status = 'active';
```

历史遗留的 `admin:*` 会话（`auth_sessions.session_type='admin'`）服务端已不再识别，可以清掉：

```sql
UPDATE auth_sessions SET status = 'revoked', revoked_at = UTC_TIMESTAMP(3)
WHERE session_type = 'admin' AND status = 'active';
```
