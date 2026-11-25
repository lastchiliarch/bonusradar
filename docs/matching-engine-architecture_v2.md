# Bonusraders 精准匹配与推送引擎技术方案 v2（当前实现版）

## 1. 方案目标

v2 的目标不是一次性做成完整匹配平台，而是优先解决当前最关键的核心问题：

1. 银行活动与用户银行卡基于统一 canonical 值做稳定匹配
2. 硬门槛失败时绝不误推
3. 匹配结果可物化、可解释、可增量重算
4. 页面和推送复用统一匹配结果
5. 避免 raw / normalized 双主表同步复杂度
6. 在只做银行活动的前提下，为未来多活动类型扩展预留空间

本期范围只考虑：

* 银行卡活动
* 用户银行卡

本期不追求：

* 电商活动接入
* 酒店活动接入
* 多活动类型 adapter 落地
* 复杂评分体系
* 实时流式重算
* 完整治理后台
* 历史版本快照
* 高级频控系统

---

## 2. 核心设计原则

### 2.1 胖表模式（推荐）

当前主表统一采用：

> **业务字段 + raw_data + canonical 标准列**

其中：

* `raw_data`：仅保存最后一次原始输入快照
* canonical 标准列：保存当前最新归一化结果

不再维护 normalized 平行主表。

---

### 2.2 Recall → Eligibility → Materialize

本期匹配流程统一为：

1. Normalize
2. Build Recall Keys
3. Recall Candidates（并集召回）
4. Evaluate Eligibility（硬门槛交集）
5. Materialize Matches
6. Push Gate

---

### 2.3 Recall 与 Eligibility 严格分层

#### Recall

职责：

> 高召回候选活动，不漏召回

采用：

> **基于 Recall Keys 的并集召回**

#### Eligibility

职责：

> 对候选活动做真正硬门槛判断

采用：

> **所有约束必须满足的严格交集**

即：

> **Recall 用并集，Eligibility 用交集**

---

### 2.4 当前只做银行活动类型，但 Recall Keys 方案为未来扩展预留空间

本期只落地银行活动与用户银行卡，不提前拆多活动类型子表，也不提前落多活动类型 adapter。

但为了未来扩展：

* 电商活动
* 酒店活动
* 航司活动
* 本地生活活动

本期采用独立的 Recall Keys 表方案，而不是把召回逻辑永久写死在主表联表 SQL 中。

这样未来可以在不推翻当前银行活动实现的前提下，逐步扩展到通用 recall 索引层。

---

## 3. 当前数据模型

## 3.1 bank_activities

银行活动主表采用胖表模式。

### 业务字段

* `id`
* `title`
* `description`
* `lifecycle_status`
* `value_score`
* `urgency_score`
* `created_at`
* `updated_at`

### 原始输入快照

* `raw_data JSON/JSONB`

约束：

> 仅保存最后一次活动原始输入

例如：

* 运营录入原文
* 爬虫抓取 payload
* 来源文本

### Canonical 标准列

* `activity_type`
* `issuer_entity`
* `issuer_group`
* `card_network`
* `card_product`
* `country_code`
* `region_code`
* `card_type_constraint`
* `card_level_min`
* `normalization_status`
* `normalization_confidence`
* `normalization_version`
* `normalized_at`

说明：

* canonical 标准列默认存储的就是标准 key，因此字段名不再额外带 `_key` 后缀

---

## 3.2 user_cards

用户银行卡主表同样采用胖表模式。

### 业务字段

* `id`
* `user_id`
* `display_name`
* `is_active`
* `created_at`
* `updated_at`

### 原始输入快照

* `raw_data JSON/JSONB`

约束：

> 仅保存最后一次用户原始输入

例如：

* 用户录入卡名
* 用户录入银行名称
* OCR 原始结果

### Canonical 标准列

* `activity_type`
* `issuer_entity`
* `issuer_group`
* `card_network`
* `card_product`
* `country_code`
* `region_code`
* `card_type`
* `card_level`
* `normalization_status`
* `normalization_confidence`
* `normalization_version`
* `normalized_at`

说明：

* canonical 标准列默认存储的就是标准 key，因此字段名不再额外带 `_key` 后缀

---

## 3.3 activity_recall_keys

活动 Recall Keys 独立表。

字段：

* `id`
* `activity_id`
* `activity_type`
* `key_type`
* `key_value`
* `created_at`

说明：

* 本期 `activity_type` 固定为 `bank`
* 该字段为活动类型枚举，未来可扩展为 `bank`、`ecommerce`、`hotel`、`airline` 等
* 命名上统一使用 `activity_type`，比 `activity_domain` / `user_entity_domain` 更贴近“银行活动、电商活动、酒店、航司”等业务分类

索引建议：

* `(activity_type, key_type, key_value, activity_id)`

---

## 3.4 user_entity_recall_keys

用户实体 Recall Keys 独立表。

字段：

* `id`
* `user_id`
* `user_entity_id`
* `activity_type`
* `key_type`
* `key_value`
* `created_at`

说明：

* 本期 `activity_type` 固定为 `bank`
* 这里表达的是该用户实体可参与哪一类活动，本质上与活动侧是同一维度
* 因此不再使用 `user_entity_domain`，统一收敛为 `activity_type`

索引建议：

* `(activity_type, key_type, key_value, user_entity_id)`
* `(user_id, activity_type, user_entity_id)`

---

## 3.5 user_activity_matches

匹配结果物化表。

字段：

* `id`
* `user_id`
* `activity_type`
* `source_user_entity_id`
* `activity_id`
* `eligible`
* `match_score`
* `confidence_score`
* `failed_constraint_codes_json`
* `passed_constraint_codes_json`
* `explanation_codes_json`
* `rule_version`
* `computed_at`
* `invalidated_at`

说明：

* 本期 `activity_type = bank`
* `match_score` 首期只用于排序辅助，不承担资格判断

---

## 3.6 push_delivery_decisions（Phase 4）

首期保留轻量版本。

字段：

* `id`
* `user_id`
* `activity_id`
* `match_id`
* `channel`
* `decision`
* `decision_reason_codes_json`
* `dedupe_key`
* `scheduled_at`
* `sent_at`
* `created_at`

---

## 4. Recall Keys 机制

## 4.1 Recall Keys 来源

Recall Keys 必须来自：

> **归一化后的 canonical 标准列**

不能直接从 `raw_data` 生成。

### 银行活动可生成的 Recall Keys

根据 `bank_activities` 的 canonical 字段，可生成：

* `activity_type:{activity_type}`
* `issuer_entity:{issuer_entity}`
* `issuer_group:{issuer_group}`
* `card_network:{card_network}`
* `card_product:{card_product}`
* `country:{country_code}`
* `region:{region_code}`

### 用户银行卡可生成的 Recall Keys

根据 `user_cards` 的 canonical 字段，可生成：

* `activity_type:{activity_type}`
* `issuer_entity:{issuer_entity}`
* `issuer_group:{issuer_group}`
* `card_network:{card_network}`
* `card_product:{card_product}`
* `country:{country_code}`
* `region:{region_code}`

说明：

* Recall Keys 只服务候选召回
* `card_type`、`card_level` 等更适合作为 Eligibility 阶段硬门槛，不强制作为 Recall Key

---

## 4.2 Recall Keys 的存储方式

一条 activity / user entity 会写入多条 Recall Key 记录，这是正常设计。

例如某银行活动归一化后为：

* `activity_type = bank`
* `issuer_entity = hsbc_cn`
* `issuer_group = hsbc`
* `card_network = visa`
* `region_code = CN-SH`

则会写入多条：

* `(activity_id=1001, activity_type='bank', key_type='activity_type', key_value='bank')`
* `(activity_id=1001, activity_type='bank', key_type='issuer_entity', key_value='hsbc_cn')`
* `(activity_id=1001, activity_type='bank', key_type='issuer_group', key_value='hsbc')`
* `(activity_id=1001, activity_type='bank', key_type='card_network', key_value='visa')`
* `(activity_id=1001, activity_type='bank', key_type='region', key_value='CN-SH')`

用户银行卡同理。

说明：

* 一个实体对应多条 Recall Key 是倒排索引式设计的正常形态
* 查询时可能命中同一个 activity 多次，需要在 Recall 阶段去重

---

## 4.3 Recall Keys 更新机制

Recall Keys 不允许人工维护，只允许派生生成。

触发更新场景：

1. 用户银行卡新增 / 编辑 / 删除
2. 银行活动新增 / 编辑 / 下线
3. alias / 主数据规则变化
4. normalization 版本升级

更新策略：

> **delete old + rebuild all**

即：

1. 删除该实体旧 Recall Keys
2. 从 canonical 字段重新生成
3. 批量写入新 Recall Keys
4. 触发增量匹配重算

---

## 4.4 Recall Keys 一致性策略

`activity_recall_keys` 与 `user_entity_recall_keys` 均视为：

> **可重建的派生索引表**

本期推荐采用：

> **主表先写成功 + 变更后立刻触发后台派生更新 + 定时兜底修复**

具体方式：

1. 主表（`bank_activities` / `user_cards`）先更新并提交
2. 写入变更任务或直接触发异步任务
3. 后台任务重建 Recall Keys
4. 后台任务触发对应 Match 重算
5. 定时任务对 stale / failed 记录做兜底修复

说明：

* 不要求 Recall Keys 与主表做超重同步强事务绑定
* Recall Keys 的定位是派生索引层，不是主真相表
* 允许短暂秒级延迟，但必须保证可恢复、可补偿

建议在主表增加以下字段用于派生状态管理：

* `recall_index_status`：`fresh / stale / rebuilding / failed`
* `recall_index_version`

---

## 5. 召回逻辑

## 5.1 召回原则

Recall 阶段的目标是：

> **高召回候选活动，不漏掉可能命中的活动**

因此采用：

> **并集召回**

即：

* 用户银行卡命中任意一个 Recall Key
* 对应活动即可进入候选池

但进入候选池不等于最终具备资格。

最终资格仍然由 Eligibility 判断。

---

## 5.2 Recall SQL 示例

假设某张用户银行卡生成了以下 Recall Query Keys：

* `('card_product', 'hsbc_travel_signature_cn')`
* `('issuer_entity', 'hsbc_cn')`
* `('issuer_group', 'hsbc')`
* `('card_network', 'visa')`
* `('region', 'CN-SH')`

PostgreSQL 示例：

```sql
WITH user_keys(key_type, key_value) AS (
    VALUES
      ('activity_type', :activity_type),
      ('card_product', :card_product),
      ('issuer_entity', :issuer_entity),
      ('issuer_group', :issuer_group),
      ('card_network', :card_network),
      ('region', :region_code)
)
SELECT
    ark.activity_id,
    COUNT(*) AS matched_key_count
FROM activity_recall_keys ark
JOIN user_keys uk
  ON ark.key_type = uk.key_type
 AND ark.key_value = uk.key_value
WHERE ark.activity_type = 'bank'
GROUP BY ark.activity_id
ORDER BY matched_key_count DESC, ark.activity_id DESC;
```

说明：

* `COUNT(*)` 仅表示命中了几个 Recall Key
* 该值可作为 Recall 阶段的粗排序信号
* 该值不能代替 Eligibility 最终资格判断

---

## 5.3 Recall 伪代码

```python

def build_user_card_recall_query_keys(user_card: UserCard) -> list[tuple[str, str]]:
    keys = []

    if user_card.activity_type:
        keys.append(("activity_type", user_card.activity_type))
    if user_card.card_product:
        keys.append(("card_product", user_card.card_product))
    if user_card.issuer_entity:
        keys.append(("issuer_entity", user_card.issuer_entity))
    if user_card.issuer_group:
        keys.append(("issuer_group", user_card.issuer_group))
    if user_card.card_network:
        keys.append(("card_network", user_card.card_network))
    if user_card.region_code:
        keys.append(("region", user_card.region_code))
    elif user_card.country_code:
        keys.append(("country", user_card.country_code))

    return keys


def recall_candidate_activity_ids(user_card: UserCard) -> list[int]:
    query_keys = build_user_card_recall_query_keys(user_card)
    if not query_keys:
        return []

    rows = recall_repo.query_activity_candidates(
        activity_type="bank",
        query_keys=query_keys,
    )
    return [row.activity_id for row in rows]
```

---

## 6. Eligibility 机制

Eligibility 负责真正的硬门槛判断。

### 当前银行活动的典型硬门槛

* issuer 必须匹配；活动同时有 `issuer_entity` 和 `issuer_group` 时，`issuer_entity` 是更精确约束，`issuer_group` 只用于没有精确 issuer 的兜底匹配
* network 必须匹配
* region 必须匹配
* card product 必须匹配（如果活动有要求）
* card type 必须匹配（如果活动有要求）
* card level 必须达标（如果活动有要求）

只有全部满足时：

```text
eligible = true
```

否则：

```text
eligible = false
```

即：

> **真正交集发生在 Eligibility 层**

---

## 6.1 Eligibility 伪代码

```python

def evaluate_eligibility(user_card: UserCard, activity: BankActivity):
    failed = []
    passed = []

    if activity.card_product:
        if user_card.card_product != activity.card_product:
            failed.append("card_product_required")
        else:
            passed.append("card_product_exact")

    if activity.issuer_entity:
        if user_card.issuer_entity != activity.issuer_entity:
            failed.append("issuer_entity_required")
        else:
            passed.append("issuer_entity_exact")

    elif activity.issuer_group:
        if user_card.issuer_group != activity.issuer_group:
            failed.append("issuer_group_required")
        else:
            passed.append("issuer_group_exact")

    if activity.card_network:
        if user_card.card_network != activity.card_network:
            failed.append("card_network_required")
        else:
            passed.append("card_network_exact")

    if activity.region_code:
        if user_card.region_code != activity.region_code:
            failed.append("region_required")
        else:
            passed.append("region_exact")

    if activity.card_type_constraint:
        if user_card.card_type != activity.card_type_constraint:
            failed.append("card_type_required")
        else:
            passed.append("card_type_exact")

    if activity.card_level_min:
        if card_level_rank(user_card.card_level) < card_level_rank(activity.card_level_min):
            failed.append("card_level_min_required")
        else:
            passed.append("card_level_satisfied")

    return (len(failed) == 0, passed, failed)
```

---

## 7. 匹配编排流程

虽然本期只做银行活动，但仍建议代码层采用轻量编排结构，避免逻辑散落。

### 当前最小编排职责

1. 读取 user_card
2. 构建 Recall Query Keys
3. 并集召回候选 bank activities
4. 对候选逐条做 Eligibility
5. 写入 `user_activity_matches`
6. 触发 Push Gate

### 伪代码

```python

def recompute_matches_for_user_card(user_card_id: int) -> None:
    user_card = load_user_card(user_card_id)
    if not user_card or not user_card.is_active:
        return

    candidate_ids = recall_candidate_activity_ids(user_card)
    if not candidate_ids:
        invalidate_old_matches_for_user_card(user_card_id)
        return

    activities = load_bank_activities(candidate_ids)

    results = []
    for activity in activities:
        eligible, passed, failed = evaluate_eligibility(user_card, activity)
        score = None
        if eligible:
            score = compute_match_score(user_card, activity, passed)

        results.append({
            "user_id": user_card.user_id,
            "activity_type": "bank",
            "source_user_entity_id": user_card.id,
            "activity_id": activity.id,
            "eligible": eligible,
            "match_score": score,
            "passed_constraint_codes_json": passed,
            "failed_constraint_codes_json": failed,
            "explanation_codes_json": passed,
        })

    upsert_user_activity_matches(results)
```

---

## 8. Push Gate

推送只依赖：

* `eligible=true`
* 用户有效
* 渠道开启
* 活动在线
* dedupe 生效

首期不引入复杂频控策略。

---

## 9. 分阶段执行计划

## Phase 1：胖表 + Canonical + Recall Keys

目标：

* `bank_activities` / `user_cards` 胖表落地
* `raw_data` 落地
* canonical 字段落地
* `activity_recall_keys` / `user_entity_recall_keys` 落地
* Recall Keys 异步派生更新机制落地

---

## Phase 2：Eligibility

目标：

* 银行卡 Eligibility 落地
* failed / passed explanation 落地
* Recall 并集、Eligibility 交集主流程跑通

---

## Phase 3：Match Result 物化

目标：

* `user_activity_matches` 落地
* 页面统一接入
* 增量重算落地

---

## Phase 4：Push Gate

目标：

* `push_delivery_decisions` 落地
* dedupe 接入
* activity lifecycle gate 接入
* channel gate 接入

---

## Phase 5：未来扩展准备

目标：

* 评估是否接入电商活动
* 评估是否引入活动类型 adapter
* 评估是否扩展统一 Recall 索引层

说明：

* 本期不提前做多活动类型落地
* 只在表结构与字段层预留未来扩展位

---

## 10. 最终结论

本期 v2 最终采用：

> **只做银行活动 + 胖表模式 + 独立 Recall Keys 表 + Recall 并集 + Eligibility 交集 + Match 物化表**

核心原则：

1. `raw_data` 仅保存最后一次原始输入
2. Recall Keys 基于 canonical 字段生成
3. Recall Keys 使用独立表承接，预留未来扩展性
4. Recall 做并集召回
5. Eligibility 做真正交集
6. Recall Keys 视为派生索引层，采用异步更新 + 定时兜底
7. 当前只落银行活动，不提前做多活动类型复杂实现

这样可以在当前范围内保持实现简单、边界清楚，同时为未来活动类型扩展保留合理演进空间。
