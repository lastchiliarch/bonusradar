# 卡与活动数据模型

本文件描述当前实现的唯一数据模型。历史上存在过的"归一化 + 召回 + 匹配物化"三件套已经全部删除。

## 1. 设计原则

1. **目录即真相。** 卡产品只存在于 `card_products`。用户能绑的卡、活动能绑的卡，都必须先出现在目录里。
2. **匹配即集合交集。** 用户持有 `product_code` 集合，活动声明 `product_code` 集合，有交集就命中。没有维度匹配、没有打分、没有归一化。
3. **不支持的卡走人工。** 用户在目录里找不到自己的卡时提交 `card_requests`，由运营补齐目录，而不是由代码猜。
4. **只存事实。** `user_cards` 不复制目录字段（发卡行、卡组织、等级一律 join 出来）。
5. **昵称与别名分开。** `card_products.alias` 是卡友通用简称（如 `Pulse`、`经典白`），公共展示用它，运营维护；`user_cards.nickname` 是用户自己的叫法，只在"我的卡"里出现，不进邮件、不进匹配。
6. **用户只能改昵称。** 卡模板、卡组织、等级完全由目录决定；`PUT /api/user/cards/{id}` 只接受 `nickname`，换卡请删除后重新添加。

## 2. 表结构

```
issuers(code PK, name, country_code, is_active, created_at, updated_at)

card_products(code PK, display_name, alias, issuer_code FK, network_code,
              level_code, type_code, is_active, created_at, updated_at)

user_cards(id PK, user_id, product_code FK NOT NULL, nickname,
           created_at, updated_at, deleted_at)
  UNIQUE(user_id, product_code, deleted_at)

card_requests(id PK, user_id, input_text, nickname, note, status, reviewed_by,
              reviewed_at, created_at)

wool_activities(... , issuer_bank_code, ...)   -- 不含任何卡维度字段

activity_cards(activity_id FK, product_code FK, PRIMARY KEY(activity_id, product_code))
```

辅助表：账号/鉴权/邮件相关表。完整 DDL 见 `docs/mysql-schema.sql`（源码在 `app/mysql_schema.py`）。

## 3. 匹配（历史说明）

> 下面这段 SQL 描述的是旧 `wool_activities` 的卡交集匹配，**已不再用于线上匹配**：
> 匹配改走 `activity` 表 + tantivy 索引（`app/activity_matcher.py`），旧链路已删除。
> 旧活动表 `wool_activities` / `activity_cards` 已整体删除；本文的旧模型部分只作历史参考。

```sql
SELECT DISTINCT a.*
FROM wool_activities a
JOIN activity_cards ac ON ac.activity_id = a.id
JOIN user_cards uc ON uc.product_code = ac.product_code
                  AND uc.user_id = :user_id
                  AND uc.deleted_at IS NULL
WHERE a.lifecycle_status = 130          -- online
ORDER BY a.end_at ASC, a.value_score DESC;
```

- 活动必须绑定至少一张卡，否则无法匹配任何人（创建时校验）。
- 推送幂等由 `activity_index_push_dispatches(activity_id, user_id)` 主键保证（旧表推送已下线）。

## 4. 枚举约束

目录写入时校验（`CardCatalogService.upsert_card_product`）：

- `network_code ∈ {unionpay, visa, mastercard, amex}`
- `type_code ∈ {credit, debit}`
- `level_code` 必须属于该卡组织的等级集合（见 `app/models.py` 的 `CARD_LEVEL_OPTIONS_BY_NETWORK`）

## 5. 时间

- 领域层和 API 全部使用带时区的 UTC `datetime`。
- MySQL 落盘为 `DATETIME(3)`；序列化为 ISO8601（`Z` 结尾）。
- 比较一律在 `datetime` 上进行，不再做字符串比较。

## 6. 存储实现

只有两个实现，接口在 `app/repository.py`：

- `app/mysql_repository.py`：生产实现。
- `app/memory_repository.py`：测试与本地冒烟实现。

SQLite 实现与"用于测试的第三套 schema"已删除。两者行为必须保持一致，新增方法时请同时补齐并跑测试。

## 7. 已知遗留

- 管理后台与 `/api/admin/*` 已移除；运营维护直接改库，SQL 模板见 `docs/ops-runbook.md`。
- `seed-catalog` 只 upsert 目录数据，不会改动已存在行的 `is_active`，运营手动停用的卡不会被重跑种子重新激活。
- `app/activity_parser.py`（截图 LLM 解析）已删除，`ACTIVITY_PARSE_*` 配置与 `openai` 依赖同步移除。
