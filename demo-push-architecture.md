# 撸毛助手 Demo 版 Push 架构设计

## 1. 设计目标

Push 是 Demo 版本的核心价值模块，这部分的目标不是“把消息发出去”，而是做到：

- 广播消息和精准消息明确分层
- 新活动上线后快速判断是否适合用户参加
- 精准推送时控制扫描成本和发送成本
- 通过队列和限速避免集中大规模推送触发风控
- 大范围活动自动降级为 Discord 频道广播
- 新活动默认不推送，必须管理员审核上线后才进入推送
- 活动被多人标记失效后自动下线，停止后续推送

## 2. 两类 Push 的产品定义

### 2.1 Discord 频道广播

定位：

- 模糊广播
- 公域触达
- 适合无法精准判断受众、但值得提醒的活动

适合内容：

- 月底 checklist
- 刚上线的新活动预告
- 范围很大的公共活动
- 命中用户过多的活动

特点：

- 不依赖用户持卡资料完整性
- 用户可自行加入频道接收
- 消息内容偏简略，主要负责提醒和引流

### 2.2 Bark / Email 精准推送

定位：

- 私域精准触达
- 适合系统能较高置信度判断“适合这个用户参加”的活动

依赖条件：

- 用户已维护持卡信息
- 用户已维护兴趣条件
- 用户配置了可用的 Bark Key 或 Email

适合内容：

- 新活动上线且与用户持卡、地区、发卡行、卡组织、活动类型匹配
- 即将结束且用户大概率适合参加的活动

特点：

- 需要做匹配计算
- 需要做频率控制
- 需要防止大范围集中推送

## 3. 核心产品规则

### 3.1 活动上报与审核

- 用户或管理员新建活动后，活动状态默认为 `pending_review`
- `pending_review` 状态下：
  - 不在前台推荐
  - 不进入精准推送
  - 不进入 Discord 广播
- 只有管理员审核通过并切换为 `published` 后，才进入匹配和推送流程

### 3.2 失效活动自动下线

- 用户可对活动提交 `有效`、`无效`、`已结束` 核验
- 当 `无效 + 已结束` 的去重用户数累计达到 5 人时：
  - 活动自动切换为 `suspended`
  - 停止该活动后续所有新推送任务
  - 通知管理员复核
- 管理员复核后：
  - 可恢复为 `published`
  - 或保持 `offline`

### 3.3 推送范围控制

- 精准推送人数小于等于阈值时，允许走 Bark / Email
- 精准推送人数大于阈值时，只发 Discord 频道广播
- 默认阈值建议为 `50`，并支持后台配置

### 3.4 推送频控

- 单用户单渠道设置最小推送间隔
- 单活动单渠道设置最大发送速率
- 单批次推送拆分为多个小批次进入队列
- 同一活动避免短时间重复推送给同一用户

## 4. 架构总览

```mermaid
flowchart TD
    A["活动创建/上报"] --> B["活动状态: pending_review"]
    B --> C{"管理员审核通过?"}
    C -- "否" --> D["保持待审核, 不推送"]
    C -- "是" --> E["活动状态: published"]
    E --> F["抽取活动匹配键"]
    F --> G["候选用户匹配计算"]
    G --> H{"命中人数 <= 阈值?"}
    H -- "是" --> I["生成精准推送任务"]
    H -- "否" --> J["生成 Discord 广播任务"]
    I --> K["Push 队列"]
    J --> K
    K --> L["限速调度器"]
    L --> M["Bark Worker"]
    L --> N["Email Worker"]
    L --> O["Discord Worker"]
    P["用户核验"] --> Q{"无效+已结束 >= 5?"}
    Q -- "否" --> R["保持 published"]
    Q -- "是" --> S["活动状态: suspended"]
    S --> T["停止后续推送并通知管理员"]
```

## 5. 推荐的系统模块

建议拆成以下几个逻辑模块：

### 5.1 Activity Service

职责：

- 管理活动创建、编辑、审核、上线、下线
- 维护活动状态机
- 在活动审核通过时触发匹配任务

### 5.2 Matching Service

职责：

- 从活动中提取可匹配维度
- 基于用户持卡和关注条件计算候选用户
- 返回候选用户数量和名单

### 5.3 Push Decision Service

职责：

- 根据命中人数、活动类型、推送渠道配置决定走精准推送还是 Discord 广播
- 应用阈值规则，例如 `>50 仅 Discord`
- 过滤掉无可用推送渠道的用户

### 5.4 Push Queue

职责：

- 缓冲待发送推送任务
- 拆批和排序
- 避免活动一发布就同步把几百条请求打到外部通道

### 5.5 Push Workers

职责：

- 不同渠道独立消费任务
- 分别处理 Bark、Email、Discord
- 记录成功、失败、重试次数和错误原因

### 5.6 Verification Service

职责：

- 处理活动核验记录
- 聚合有效/无效/已结束统计
- 达到阈值时自动切换活动状态并停止后续推送

## 6. 活动状态机设计

建议活动状态如下：

- `draft`：草稿
- `pending_review`：待审核
- `published`：已上线，可推荐、可推送
- `suspended`：被多人标记异常，自动暂停
- `offline`：管理员确认下线
- `expired`：自然到期结束

状态流转：

```mermaid
flowchart LR
    A["draft"] --> B["pending_review"]
    B --> C["published"]
    B --> D["offline"]
    C --> E["suspended"]
    C --> F["expired"]
    E --> C
    E --> D
```

## 7. 匹配计算设计

Push 的关键不是发送，而是“先把合适的用户快速算出来”。

### 7.1 活动的匹配键

新活动审核通过后，先不要立即全量扫用户，而是先抽取一组标准化匹配键：

- `country`
- `region`
- `issuer_bank`
- `card_network`
- `card_product`
- `event_type`

例如一条活动可能抽成：

- `country=US`
- `region=CA`
- `issuer_bank=Chase`
- `card_network=Visa`
- `card_product=hsbc_hk_unionpay_dual_currency`
- `event_type=cashback`

说明：

- 若活动面向特定卡产品，`card_product` 应使用稳定标准码
- 卡昵称如 `pulse` 适合展示和录入，但不建议作为内部主匹配键

### 7.2 用户的匹配画像

对每个用户提前维护一份“可匹配画像”，来自两类数据：

- 用户持卡信息
- 用户关注条件

建议把用户画像标准化为多组键值：

- 用户持卡：
  - `country=US`
  - `region=CA`
  - `issuer_bank=Chase`
  - `card_network=Visa`
  - `card_product=hsbc_hk_unionpay_dual_currency`
- 用户关注：
  - `event_type=cashback`
  - `channel=bark`

### 7.3 匹配原则

建议采用“先粗筛、后精筛”两段式计算：

#### 第一步：粗筛

用活动的关键字段先快速缩小候选用户范围：

- 国家
- 地区
- 发卡行
- 卡组织
- 特定卡产品

这一步的目标是尽量避免全表扫描。

#### 第二步：精筛

在粗筛得到的候选用户中，再继续判断：

- 用户是否显式关注该活动类型
- 用户是否配置了有效推送渠道
- 用户最近是否已经收到过同类活动
- 用户是否被限流或静默

### 7.4 匹配逻辑建议

建议把规则拆成两层：

- 硬匹配条件：
  - 国家
  - 地区
  - 发卡行
  - 卡组织
  - 特定卡产品
- 软匹配条件：
  - 活动类型偏好
  - 渠道偏好
  - 近期活跃度

硬匹配不过则直接淘汰，硬匹配通过再考虑软匹配。

## 8. 性能设计

### 8.1 不要在新活动上线时全量扫用户

这是最重要的原则。

错误做法：

- 每上线一个活动，就扫描全量用户表，再逐个判断是否匹配

推荐做法：

- 提前把用户资料标准化
- 提前建立可命中的索引表或倒排表
- 新活动上线后先查候选用户集合，再做精筛

### 8.2 推荐的数据组织方式

可以选以下两种方式中的一种，Demo 阶段优先推荐第二种。

#### 方案 A：多字段联合索引查询

表结构依赖：

- `user_cards`
- `user_follows`
- `activities`

优点：

- 实现简单

缺点：

- 条件多时 SQL 会逐渐复杂
- 命中人数大时性能不稳定

#### 方案 B：用户匹配画像表 + 倒排索引表

推荐增加两类中间表：

- `user_match_profiles`
- `match_index`

`user_match_profiles` 用于保存用户标准化画像。

示例字段：

- `user_id`
- `country`
- `region`
- `issuer_bank`
- `card_network`
- `event_type`
- `channel_email_enabled`
- `channel_bark_enabled`

`match_index` 用于做倒排命中。

示例思路：

- `key_type=country, key_value=US -> user_ids`
- `key_type=issuer_bank, key_value=Chase -> user_ids`
- `key_type=card_network, key_value=Visa -> user_ids`

优点：

- 新活动上线时匹配更快
- 更容易做候选用户集合交集计算

缺点：

- 写入时需要同步维护索引

### 8.3 推荐的 Demo 方案

Demo 阶段建议折中：

- 主库使用 MySQL 8.0
- 通过标准化字段 + 联合索引先做第一版
- 再增加一个轻量的 `user_match_profiles` 表，避免业务 SQL 过于分散

建议索引方向：

- 用户持卡表索引：
  - `(country, region, issuer_bank, card_network)`
- 用户关注表索引：
  - `(user_id, event_type, channel_type)`
- 活动表索引：
  - `(status, start_at, end_at)`
- 推送任务表索引：
  - `(status, channel, scheduled_at)`

## 9. 推送决策设计

### 9.1 决策步骤

活动审核通过后：

1. 生成活动匹配键
2. 计算候选用户集合
3. 过滤无效用户和无可用渠道用户
4. 统计最终精准可推送人数
5. 按阈值决定推送方式

### 9.2 决策规则

建议规则如下：

- 若最终精准命中人数为 `0`
  - 不发 Bark / Email
  - 可根据活动类型决定是否发 Discord
- 若最终精准命中人数在 `1~50`
  - 发 Bark / Email 精准推送
  - 可选同步发 Discord 作为广播
- 若最终精准命中人数 `>50`
  - 默认不发 Bark / Email
  - 只发 Discord 频道

这个阈值应支持后台配置，例如：

- `push.precise_max_recipients = 50`

## 10. 队列与限速设计

### 10.1 为什么必须走队列

原因：

- Bark / Email 都可能有外部风控或速率限制
- 活动一上线可能瞬间命中几十个用户
- 后续如果用户增长到几百或几千，不走队列会非常脆弱

### 10.2 队列拆分建议

建议至少拆 3 条逻辑队列：

- `push_bark_queue`
- `push_email_queue`
- `push_discord_queue`

每条队列独立消费、独立限速、独立失败重试。

### 10.3 发送速率建议

Demo 阶段建议保守一点：

- Bark：每秒 1 到 3 条
- Email：每分钟 10 到 30 封
- Discord：每分钟 1 到 5 条

具体数值后续可配置，不要写死在代码里。

### 10.4 均速发送策略

建议采用：

- 小批量入队
- Worker 按固定节奏出队
- 每次发送后写入 `next_available_at`

不要采用：

- 一次性并发把整批任务全部发完

### 10.5 重试策略

建议：

- 网络异常：可重试
- 渠道限流：延后重试
- 用户 Bark Key 无效 / 邮箱无效：标记用户渠道失效，不无限重试

## 11. 推荐的数据表

建议至少补这些表来支撑 Push：

### 11.1 `activities`

关键字段：

- `id`
- `status`
- `review_status`
- `published_at`
- `country`
- `region`
- `issuer_bank`
- `card_network`
- `event_type`
- `push_scope`
- `candidate_user_count`

### 11.2 `activity_match_keys`

作用：

- 保存活动抽取后的标准化匹配键

关键字段：

- `activity_id`
- `key_type`
- `key_value`

### 11.3 `user_match_profiles`

作用：

- 保存用户标准化画像，供匹配使用

关键字段：

- `user_id`
- `country`
- `region`
- `issuer_bank`
- `card_network`
- `event_type`
- `email_enabled`
- `bark_enabled`

### 11.4 `push_jobs`

作用：

- 表示一批推送任务

关键字段：

- `id`
- `activity_id`
- `channel`
- `scope_type`
- `candidate_count`
- `status`

### 11.5 `push_deliveries`

作用：

- 表示具体发给某个用户的一条推送

关键字段：

- `id`
- `push_job_id`
- `user_id`
- `channel`
- `status`
- `scheduled_at`
- `sent_at`
- `retry_count`
- `error_message`

### 11.6 `activity_verifications`

作用：

- 保存用户对活动的核验结果

关键字段：

- `activity_id`
- `user_id`
- `result`
- `created_at`

## 12. 推荐执行链路

### 12.1 新活动上线后的链路

```mermaid
flowchart TD
    A["活动提交"] --> B["状态: pending_review"]
    B --> C["管理员审核通过"]
    C --> D["抽取活动匹配键"]
    D --> E["计算候选用户集合"]
    E --> F["过滤无效渠道和频控限制"]
    F --> G{"命中人数 > 50?"}
    G -- "是" --> H["创建 Discord 广播任务"]
    G -- "否" --> I["创建 Bark / Email 推送任务"]
    H --> J["进入 push_discord_queue"]
    I --> K["拆成多个 delivery 任务"]
    K --> L["进入 push_bark_queue / push_email_queue"]
    J --> M["Worker 限速发送"]
    L --> M
```

### 12.2 活动自动下线链路

```mermaid
flowchart TD
    A["用户提交无效/已结束核验"] --> B["聚合去重用户数"]
    B --> C{"是否 >= 5?"}
    C -- "否" --> D["保持 published"]
    C -- "是" --> E["状态切换为 suspended"]
    E --> F["取消未发送 push_deliveries"]
    F --> G["通知管理员复核"]
    G --> H{"管理员确认?"}
    H -- "恢复" --> I["回到 published"]
    H -- "下线" --> J["切换为 offline"]
```

## 13. Demo 阶段的实现建议

为了做到“又快又好”，我建议 Demo 阶段先遵循这几个原则：

1. 活动必须先审核上线，再匹配，再推送，不要把审核和发送耦合在一个同步请求里。
2. 匹配计算和推送发送分开，前者负责算人，后者负责发消息。
3. 精准推送人数超过阈值就自动降级成 Discord 广播，不要硬发。
4. 所有外部发送都走队列，不要在活动发布接口里直接发。
5. 用户画像做标准化和索引，避免每次上线活动都全量扫描用户。
6. 活动被多人标记失效时，先自动暂停，再人工复核，避免误杀和漏杀。
7. `activity_target_users` 应被视为快照；当用户删卡时，优先让未发送任务失效，而不是同步回刷全部历史活动。

## 14. 下一步建议

这份 Push 架构文档之后，最值得继续细化的有两块：

1. 数据库表结构草案：把 `activities`、`user_match_profiles`、`push_jobs`、`push_deliveries` 等表补全。
2. 任务与接口设计：把“活动审核上线”“匹配任务”“推送任务”“核验下线任务”拆成明确接口和异步任务。
