# 撸毛助手 Demo 版 Push 数据库表结构设计

## 1. 文档目标

这份文档把 [demo-push-architecture.md](/Users/siconghuang/src/cardwool/demo-push-architecture.md) 进一步落成数据库设计，重点解决以下问题：

- 新活动上线后，如何快速算出适合推送的用户
- 如何把活动、用户持卡、用户兴趣、匹配画像、推送任务串起来
- 如何支持审核后上线、超阈值降级 Discord、队列限速和自动下线

Demo 阶段建议使用 `MySQL 8.0`。

## 2. 设计原则

- 活动、用户、推送任务分层建模，不把所有逻辑塞进一张表
- 匹配计算优先用标准化字段和索引，不做每次全表扫描
- 推送发送一定要通过任务表和 delivery 表解耦
- 活动审核和活动推送分离
- 失效核验和活动状态联动，但保留管理员复核空间

## 2.1 MySQL 类型映射说明

为避免和 PostgreSQL 语法混淆，后续实现建议统一按 MySQL 8.0 理解：

- `bigserial PK` 对应 `bigint unsigned primary key auto_increment`
- `timestamptz` 对应 `datetime(3)` 或 `timestamp(3)`
- `jsonb` 对应 `json`
- 复杂 `check` 约束建议放到应用层校验，必要时再补触发器
- 索引里涉及超长 `varchar` 时，注意字符集和索引长度限制

## 3. 实体关系总览

```mermaid
erDiagram
    card_products ||--o{ user_cards : typed_as
    card_products ||--o{ activities : targeted_by
    users ||--o{ user_cards : has
    users ||--o{ user_interests : has
    users ||--o{ user_push_channels : has
    users ||--o{ user_match_profiles : has
    users ||--o{ activity_verifications : submits
    users ||--o{ push_deliveries : receives

    activities ||--o{ activity_match_keys : has
    activities ||--o{ activity_verifications : receives
    activities ||--o{ push_jobs : creates

    push_jobs ||--o{ push_deliveries : contains
```

## 4. 枚举建议

为了后续实现简单，建议部分字段使用字符串枚举：

### 4.1 活动状态 `activity_status`

- `draft`
- `pending_review`
- `published`
- `suspended`
- `offline`
- `expired`

### 4.2 活动审核状态 `review_status`

- `pending`
- `approved`
- `rejected`

### 4.3 推送渠道 `push_channel`

- `discord`
- `email`
- `bark`

### 4.4 推送任务状态 `push_job_status`

- `pending`
- `queued`
- `processing`
- `completed`
- `cancelled`
- `failed`

### 4.5 推送投递状态 `push_delivery_status`

- `pending`
- `scheduled`
- `sending`
- `sent`
- `skipped`
- `failed`
- `cancelled`

### 4.6 核验结果 `verification_result`

- `valid`
- `invalid`
- `expired`

## 5. 核心表设计

## 5.1 `card_products`

作用：

- 卡产品标准字典
- 支持“具体卡产品”和“业务昵称”建模

示例：

- 官方名称：`香港汇丰银联双币卡`
- 标准码：`hsbc_hk_unionpay_dual_currency`
- 昵称：`pulse`

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 卡产品 ID |
| issuer_bank_code | varchar(64) | 发卡行标准码 |
| country_code | varchar(16) | 发卡国家 |
| region_code | varchar(32) | 发卡地区 |
| card_network_code | varchar(32) | 卡组织标准码 |
| product_code | varchar(64) unique | 卡产品标准码 |
| product_name | varchar(128) | 官方卡产品名称 |
| product_nickname | varchar(64) nullable | 业务昵称，如 `pulse` |
| aliases | json nullable | 别名列表 |
| is_active | boolean | 是否启用 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

索引建议：

- `unique(product_code)`
- `index(issuer_bank_code, country_code, region_code, card_network_code)`
- `index(product_nickname)`

设计说明：

- 内部匹配建议使用 `product_code`
- 前台展示、运营沟通和录入搜索可使用 `product_nickname`

## 5.2 `users`

作用：

- 用户主表

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 用户 ID |
| email | varchar(255) unique | 登录邮箱 |
| username | varchar(64) unique | 用户名 |
| password_hash | varchar(255) | 密码哈希 |
| status | varchar(32) | `active` / `disabled` |
| timezone | varchar(64) | 时区 |
| last_login_at | datetime(3) | 最近登录时间 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

索引建议：

- `unique(email)`
- `unique(username)`
- `index(status, created_at)`

## 5.3 `user_cards`

作用：

- 用户持卡信息
- 这是精准匹配最重要的数据来源之一

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 持卡记录 ID |
| user_id | bigint FK -> users.id | 用户 ID |
| country_code | varchar(16) | 发卡国家 |
| region_code | varchar(32) | 发卡地区 |
| issuer_bank_code | varchar(64) | 发卡行标准码 |
| card_network_code | varchar(32) | 卡组织标准码 |
| card_product_id | bigint nullable FK -> card_products.id | 卡产品 ID |
| card_product_code | varchar(64) nullable | 卡产品标准码 |
| card_product_name | varchar(128) nullable | 卡产品名称 |
| card_product_nickname | varchar(64) nullable | 卡昵称快照 |
| is_active | boolean | 是否有效 |
| deleted_at | datetime(3) nullable | 逻辑删除时间 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

约束建议：

- `check(country_code <> '')`
- `check(region_code <> '')`
- `check(issuer_bank_code <> '')`

索引建议：

- `index(user_id, is_active)`
- `index(country_code, region_code, issuer_bank_code, card_network_code)`
- `index(card_product_id, is_active)`
- `index(card_product_code)`

设计说明：

- 保留 `card_product_name` 和 `card_product_nickname` 快照，避免字典改名影响历史显示
- 用户删除卡建议采用逻辑删除：`is_active = false` 且写入 `deleted_at`

## 5.4 `user_interests`

作用：

- 用户主动维护的关注兴趣
- 这张表偏“想看什么”

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 关注条件 ID |
| user_id | bigint FK -> users.id | 用户 ID |
| country_code | varchar(16) nullable | 感兴趣国家 |
| region_code | varchar(32) nullable | 感兴趣地区 |
| issuer_bank_code | varchar(64) nullable | 感兴趣发卡行 |
| card_network_code | varchar(32) nullable | 感兴趣卡组织 |
| card_product_id | bigint nullable FK -> card_products.id | 感兴趣卡产品 |
| card_product_code | varchar(64) nullable | 感兴趣卡产品标准码 |
| event_type_code | varchar(32) nullable | 感兴趣活动类型 |
| enabled | boolean | 是否启用 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

说明：

- 允许部分字段为空，表示用户不限制该维度
- 例如用户只关注 `cashback`，不关心具体银行

索引建议：

- `index(user_id, enabled)`
- `index(country_code, region_code, issuer_bank_code, card_network_code, card_product_code, event_type_code)`

## 5.5 `user_push_channels`

作用：

- 用户推送渠道配置
- 决定用户是否可被某个渠道触达

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 记录 ID |
| user_id | bigint FK -> users.id | 用户 ID |
| channel | varchar(32) | `email` / `bark` |
| target_value | varchar(255) | Email 地址或 Bark Key |
| is_enabled | boolean | 是否启用 |
| is_verified | boolean | 是否校验通过 |
| last_success_at | datetime(3) nullable | 最近发送成功时间 |
| last_failure_at | datetime(3) nullable | 最近失败时间 |
| last_error_code | varchar(64) nullable | 最近失败码 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

约束建议：

- `unique(user_id, channel)`

索引建议：

- `index(user_id, channel, is_enabled, is_verified)`

## 5.6 `activities`

作用：

- 活动主表
- 承载审核、上线、下线和推送决策的核心字段

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 活动 ID |
| title | varchar(255) | 标题 |
| summary | text | 摘要 |
| content | text | 正文 |
| source_url | text nullable | 来源地址 |
| deep_link | text nullable | 跳转地址 |
| event_type_code | varchar(32) | 活动类型 |
| country_code | varchar(16) nullable | 适用国家 |
| region_code | varchar(32) nullable | 适用地区 |
| issuer_bank_code | varchar(64) nullable | 发卡行 |
| card_network_code | varchar(32) nullable | 卡组织 |
| card_product_id | bigint nullable FK -> card_products.id | 指定卡产品 |
| card_product_code | varchar(64) nullable | 卡产品 |
| card_product_nickname | varchar(64) nullable | 卡昵称快照 |
| start_at | datetime(3) | 开始时间 |
| end_at | datetime(3) | 结束时间 |
| status | varchar(32) | 活动状态 |
| review_status | varchar(32) | 审核状态 |
| review_note | text nullable | 审核备注 |
| submitted_by_user_id | bigint nullable FK -> users.id | 上报者 |
| reviewed_by_user_id | bigint nullable FK -> users.id | 审核人 |
| reviewed_at | datetime(3) nullable | 审核时间 |
| published_at | datetime(3) nullable | 上线时间 |
| candidate_user_count | integer default 0 | 最近一次候选用户数 |
| precise_target_count | integer default 0 | 最近一次精准可推送人数 |
| push_scope | varchar(32) nullable | `precise` / `discord_only` / `none` |
| invalid_vote_count | integer default 0 | 当前无效去重人数 |
| expired_vote_count | integer default 0 | 当前已结束去重人数 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

约束建议：

- `end_at > start_at` 建议在应用层校验
- `end_at <= start_at + 1 year` 建议在应用层校验

索引建议：

- `index(status, review_status, published_at)`
- `index(country_code, region_code, issuer_bank_code, card_network_code, card_product_code, event_type_code)`
- `index(end_at)`
- `index(submitted_by_user_id)`

设计说明：

- `activities` 保留结构化匹配字段，便于快速生成匹配键
- `candidate_user_count` 和 `precise_target_count` 方便做推送决策和后台展示

## 5.7 `activity_match_keys`

作用：

- 保存活动审核上线后抽取出的标准化匹配键
- 供后续匹配任务和调试排查使用

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 记录 ID |
| activity_id | bigint FK -> activities.id | 活动 ID |
| key_type | varchar(32) | 如 `country` / `region` / `issuer_bank` / `card_product` |
| key_value | varchar(128) | 标准化值 |
| created_at | datetime(3) | 创建时间 |

约束建议：

- `unique(activity_id, key_type, key_value)`

索引建议：

- `index(activity_id)`
- `index(key_type, key_value)`

## 5.8 `user_match_profiles`

作用：

- 用户标准化匹配画像
- 用于把 `user_cards` 和 `user_interests` 预处理成更容易查询的结构

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 画像 ID |
| user_id | bigint FK -> users.id | 用户 ID |
| country_code | varchar(16) nullable | 国家 |
| region_code | varchar(32) nullable | 地区 |
| issuer_bank_code | varchar(64) nullable | 发卡行 |
| card_network_code | varchar(32) nullable | 卡组织 |
| card_product_id | bigint nullable FK -> card_products.id | 卡产品 ID |
| card_product_code | varchar(64) nullable | 卡产品 |
| card_product_nickname | varchar(64) nullable | 卡昵称 |
| event_type_code | varchar(32) nullable | 偏好活动类型 |
| email_enabled | boolean | 邮件可用 |
| bark_enabled | boolean | Bark 可用 |
| is_active | boolean | 是否参与匹配 |
| refreshed_at | datetime(3) | 最近刷新时间 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

说明：

- 这张表不是用户资料的唯一来源，而是匹配用的“投影表”
- 当 `user_cards`、`user_interests`、`user_push_channels` 发生变化时，异步刷新该表

索引建议：

- `index(user_id, is_active)`
- `index(country_code, region_code, issuer_bank_code, card_network_code, card_product_code)`
- `index(event_type_code)`
- `index(email_enabled, bark_enabled, is_active)`

## 5.9 `activity_target_users`

作用：

- 保存某次活动上线后计算出的候选用户和精准用户结果
- 避免后续推送、重发、审计时重复全量计算

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 记录 ID |
| activity_id | bigint FK -> activities.id | 活动 ID |
| user_id | bigint FK -> users.id | 用户 ID |
| source_profile_id | bigint nullable FK -> user_match_profiles.id | 命中的画像记录 |
| match_score | integer default 0 | 匹配分数 |
| hard_match_passed | boolean | 是否通过硬匹配 |
| card_product_match | boolean | 是否命中特定卡产品 |
| event_type_match | boolean | 是否匹配活动类型 |
| email_eligible | boolean | 是否可邮件推送 |
| bark_eligible | boolean | 是否可 Bark 推送 |
| eligibility_status | varchar(32) default 'eligible' | `eligible` / `stale` / `ineligible` |
| excluded_reason | varchar(64) nullable | 过滤原因 |
| invalidated_by_event | varchar(64) nullable | 如 `card_removed`, `profile_changed` |
| invalidated_at | datetime(3) nullable | 失效时间 |
| calculated_at | datetime(3) | 计算时间 |

约束建议：

- `unique(activity_id, user_id)`

索引建议：

- `index(activity_id, hard_match_passed)`
- `index(activity_id, email_eligible, bark_eligible)`
- `index(user_id, calculated_at desc)`

设计说明：

- 这张表非常关键，它让“匹配计算”和“发送执行”解耦
- 后续如果管理员手动重发，不必重新扫用户
- 这张表是快照，不是永久实时真相
- 用户删卡或改画像后，可把相关记录标记为 `stale` 或 `ineligible`

## 5.10 `push_jobs`

作用：

- 一次推送任务的批次级抽象
- 例如某个活动的 `bark` 推送批次，或某个活动的 `discord` 广播批次

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 推送任务 ID |
| activity_id | bigint FK -> activities.id | 活动 ID |
| channel | varchar(32) | `discord` / `email` / `bark` |
| scope_type | varchar(32) | `precise` / `broadcast` |
| recipient_count | integer default 0 | 收件人数 |
| rate_limit_per_minute | integer nullable | 每分钟限速 |
| status | varchar(32) | 推送任务状态 |
| scheduled_at | datetime(3) nullable | 计划执行时间 |
| started_at | datetime(3) nullable | 开始执行时间 |
| finished_at | datetime(3) nullable | 完成时间 |
| created_by_user_id | bigint nullable FK -> users.id | 触发者 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

索引建议：

- `index(status, channel, scheduled_at)`
- `index(activity_id, channel)`

## 5.11 `push_deliveries`

作用：

- 具体到某个用户的一次推送投递
- `discord` 广播可不落用户级 delivery，也可用虚拟 recipient 模式

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 投递 ID |
| push_job_id | bigint FK -> push_jobs.id | 推送任务 ID |
| activity_id | bigint FK -> activities.id | 活动 ID |
| user_id | bigint nullable FK -> users.id | 用户 ID |
| channel | varchar(32) | 推送渠道 |
| target_value | varchar(255) nullable | 目标地址，如邮箱或 Bark Key 快照 |
| status | varchar(32) | 投递状态 |
| scheduled_at | datetime(3) | 计划发送时间 |
| available_at | datetime(3) | 可发送时间 |
| sent_at | datetime(3) nullable | 实际发送时间 |
| retry_count | integer default 0 | 重试次数 |
| dedupe_key | varchar(128) | 去重键 |
| error_code | varchar(64) nullable | 错误码 |
| error_message | text nullable | 错误信息 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

约束建议：

- `unique(dedupe_key)`

`dedupe_key` 建议规则：

- 精准推送：`activity_id:user_id:channel`
- 广播推送：`activity_id:channel:broadcast`

索引建议：

- `index(status, channel, available_at)`
- `index(user_id, channel, sent_at desc)`
- `index(activity_id, channel)`

## 5.12 `activity_verifications`

作用：

- 用户提交活动有效性核验

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 核验 ID |
| activity_id | bigint FK -> activities.id | 活动 ID |
| user_id | bigint FK -> users.id | 用户 ID |
| result | varchar(32) | `valid` / `invalid` / `expired` |
| comment | text nullable | 核验备注 |
| created_at | datetime(3) | 创建时间 |
| updated_at | datetime(3) | 更新时间 |

约束建议：

- `unique(activity_id, user_id)`

索引建议：

- `index(activity_id, result)`
- `index(user_id, created_at desc)`

说明：

- 一个用户对同一活动只保留一条当前结果，重复提交则更新

## 5.13 `activity_status_logs`

作用：

- 记录活动状态变更历史
- 便于追踪是谁审核、谁下线、为什么自动暂停

关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | bigint unsigned PK auto_increment | 日志 ID |
| activity_id | bigint FK -> activities.id | 活动 ID |
| from_status | varchar(32) nullable | 旧状态 |
| to_status | varchar(32) | 新状态 |
| reason_code | varchar(32) | 如 `manual_review`, `auto_suspend`, `expire` |
| reason_detail | text nullable | 详情 |
| operator_user_id | bigint nullable FK -> users.id | 操作人 |
| created_at | datetime(3) | 创建时间 |

索引建议：

- `index(activity_id, created_at desc)`

## 6. 匹配计算如何落表

推荐链路如下：

1. 用户修改持卡信息
2. 用户修改兴趣条件
3. 用户修改推送渠道
4. 系统异步刷新 `user_match_profiles`
5. 新活动审核通过
6. 系统抽取 `activity_match_keys`
7. 系统基于 `user_match_profiles` 计算候选用户
8. 结果落到 `activity_target_users`
9. 再根据命中人数决定生成 `push_jobs`
10. 最后拆成 `push_deliveries`

## 7. 推荐匹配策略

## 7.1 硬匹配条件

推荐优先使用以下字段做硬匹配：

- `country_code`
- `region_code`
- `issuer_bank_code`
- `card_network_code`
- `card_product_code`

建议规则：

- 活动字段为空，表示该维度不限制
- 活动字段有值，则用户画像需要命中对应值

## 7.2 软匹配条件

推荐使用以下字段做软匹配：

- `event_type_code`
- `email_enabled`
- `bark_enabled`

说明：

- 软匹配主要用于决定是否推送、优先使用哪个渠道
- 不一定影响“用户是否可能适合参加”

## 7.3 匹配分数建议

可以给 `activity_target_users.match_score` 一个简单评分：

- 国家命中：`+30`
- 地区命中：`+25`
- 发卡行命中：`+25`
- 卡组织命中：`+10`
- 特定卡产品命中：`+30`
- 活动类型兴趣命中：`+10`

Demo 阶段不需要模型化，简单规则分就够用了。

## 8. 推送决策如何落表

### 8.1 精准人数计算

从 `activity_target_users` 中统计：

- `hard_match_passed = true`
- 且 `email_eligible = true or bark_eligible = true`
- 且 `excluded_reason is null`

得到 `precise_target_count`。

然后回写到 `activities.precise_target_count`。

### 8.2 超阈值降级

若 `precise_target_count > 50`：

- `activities.push_scope = 'discord_only'`
- 只创建一条 `push_jobs(channel='discord', scope_type='broadcast')`
- 不创建 Bark / Email 的 user-level delivery

若 `precise_target_count <= 50`：

- `activities.push_scope = 'precise'`
- 创建 `email` 和 `bark` 对应的 `push_jobs`
- 再从 `activity_target_users` 拆出 `push_deliveries`

## 9. 频控如何落表

## 9.1 用户维度频控

可以通过 `push_deliveries` 查询最近发送记录，判断：

- 同一用户同一渠道最小间隔
- 同一用户同类活动每日上限

若命中频控：

- 在 `activity_target_users.excluded_reason` 记为 `rate_limited`
- 或在 `push_deliveries.status` 记为 `skipped`

## 9.2 渠道维度限速

把每个 `push_job` 当成一个批次，写入：

- `rate_limit_per_minute`
- `scheduled_at`

Worker 消费 `push_deliveries` 时按 `available_at` 均速发送。

## 10. 用户删卡或改卡后的更新机制

这是 `activity_target_users` 设计里必须明确的一点。

### 10.1 设计原则

- `activity_target_users` 是活动上线时算出来的目标用户快照
- 它不会因为用户删卡而自动同步重算全部历史记录
- 但它必须支持被标记失效，避免继续给不符合条件的用户推送

### 10.2 用户删除特定卡时的处理流程

假设用户删除了：

- `香港汇丰银联双币卡`
- `product_code = hsbc_hk_unionpay_dual_currency`
- `product_nickname = pulse`

推荐处理链路：

1. 更新 `user_cards`
   - `is_active = false`
   - `deleted_at = now()`
2. 异步刷新该用户的 `user_match_profiles`
3. 查找该用户所有未完成的 `activity_target_users`
   - `eligibility_status = 'eligible'`
   - 且活动状态仍为 `published`
4. 对依赖这张卡命中的记录做失效处理：
   - `eligibility_status = 'stale'` 或 `ineligible`
   - `invalidated_by_event = 'card_removed'`
   - `invalidated_at = now()`
   - `excluded_reason = 'card_removed'`
5. 对尚未发送的 `push_deliveries`
   - 更新为 `cancelled` 或 `skipped`
6. 若后续管理员触发重发或系统补发
   - 重新基于最新画像计算，不再把该用户纳入

### 10.3 为什么不建议同步重算所有活动

原因：

- 用户改卡可能很频繁
- 历史活动可能很多
- 同步回刷全部活动成本高，而且大多没有必要

更合理的做法是：

- 优先影响“还没发出去”的任务
- 把旧快照标成失效
- 在真正发送前再做一次最新资格校验

### 10.4 发送前最终校验

在 `push_deliveries` 真正出队发送前，Worker 或发送前检查逻辑应再次确认：

- `activity_target_users.eligibility_status = 'eligible'`
- 对应 `user_match_profiles` 仍有效
- 用户仍有该卡或仍满足该活动条件
- 渠道仍可用

如果不满足：

- `push_deliveries.status = 'cancelled'` 或 `skipped`
- `error_code = 'recipient_ineligible'`

这样可以确保即使 `activity_target_users` 是快照，也不会把已删卡用户继续推送出去。

## 11. 自动下线如何落表

### 11.1 聚合规则

从 `activity_verifications` 聚合去重用户数：

- `invalid`
- `expired`

当 `invalid + expired >= 5`：

- 更新 `activities.status = 'suspended'`
- 写入 `activity_status_logs`
- 将未发送的 `push_jobs` 设为 `cancelled`
- 将未发送的 `push_deliveries` 设为 `cancelled`

### 11.2 管理员复核

管理员复核后：

- 若恢复上线：
  - `activities.status = 'published'`
- 若确认下线：
  - `activities.status = 'offline'`

都应写入 `activity_status_logs`。

## 12. 推荐索引总表

以下索引最值得优先建：

- `user_cards(country_code, region_code, issuer_bank_code, card_network_code)`
- `user_cards(card_product_id, is_active)`
- `user_interests(country_code, region_code, issuer_bank_code, card_network_code, card_product_code, event_type_code)`
- `user_push_channels(user_id, channel, is_enabled, is_verified)`
- `activities(status, review_status, published_at)`
- `activities(country_code, region_code, issuer_bank_code, card_network_code, card_product_code, event_type_code)`
- `user_match_profiles(country_code, region_code, issuer_bank_code, card_network_code, card_product_code)`
- `activity_target_users(activity_id, hard_match_passed)`
- `push_jobs(status, channel, scheduled_at)`
- `push_deliveries(status, channel, available_at)`
- `activity_verifications(activity_id, result)`

## 13. Demo 阶段最小可行建表范围

如果第一期希望控制复杂度，我建议最少先建这 10 张：

1. `card_products`
2. `users`
3. `user_cards`
4. `user_interests`
5. `user_push_channels`
6. `activities`
7. `user_match_profiles`
8. `activity_target_users`
9. `push_jobs`
10. `push_deliveries`

然后第二批再补：

- `activity_match_keys`
- `activity_verifications`
- `activity_status_logs`

## 14. 下一步建议

现在这套表结构已经可以继续往下走两步：

1. 输出 MySQL DDL 草案
2. 继续拆“活动审核上线”“匹配计算”“推送执行”“自动下线”的接口与异步任务清单
