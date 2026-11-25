# Bonusraders 精准匹配与推送引擎技术方案

## 1. 目标

本方案定义 Bonusraders 的核心能力：

- 精准匹配：把活动和用户持卡、地区、卡组织、卡产品等信息进行高精度匹配
- 可解释推送：每一条推送都能回答“为什么推给这个用户”
- 高性能增量计算：支持活动、卡片、规则更新后的局部重算
- 高可维护性：归一化、召回、规则、打分、推送决策相互解耦

本方案不把匹配系统视为 MVP 附属模块，而将其视为产品主轴。

---

## 2. 设计原则

### 2.1 匹配优先于展示

活动列表、详情页、账户页、通知中心、推送系统都应复用同一套匹配内核，而不是各写一套筛选逻辑。

### 2.2 归一化先行

任何用户上报、管理员录入、抓取回来的文本都不能直接参与匹配，必须先归一化为标准键。

### 2.3 先召回，后精排

匹配流程不能直接把“用户卡 x 活动”做全量暴力判断，而应先通过索引键召回候选活动，再进行规则判断和打分。

### 2.4 规则显式化

规则必须结构化，不能长期散落在 `if/else` 中。需要明确区分：

- 必须命中条件
- 加权信号
- 推送闸门

### 2.5 可审计、可解释

匹配结果必须持久化解释信息、命中依据和规则版本，便于调试、运营排查和未来模型升级。

---

## 3. 范围

### 3.1 首期必须覆盖

- 发卡行实体与发卡行集团归一化
- 卡组织归一化
- 卡产品归一化
- 国家 / 地区归一化
- 卡种匹配
- 卡等级下限匹配
- 活动候选召回
- 匹配结果物化
- 增量重算
- 推送前的最终决策闸门

### 3.2 后续可扩展

- 用户偏好活动类型
- 达标进度类提醒
- 信用分 / 置信度模型
- 多渠道频控
- 实时流式重算

---

## 4. 总体架构

匹配系统拆分为 6 层：

1. 采集与原始存储层
2. 归一化层
3. 候选召回层
4. 规则判定与打分层
5. 匹配结果物化层
6. 推送决策层

```mermaid
flowchart LR
    A["Raw Activities / Raw User Cards"] --> B["Normalization"]
    B --> C["Canonical Activity / Canonical User Card"]
    C --> D["Recall Keys"]
    D --> E["Candidate Recall"]
    E --> F["Rule Engine + Scoring"]
    F --> G["Materialized Matches"]
    G --> H["Push Decision Engine"]
    H --> I["Delivery Channels"]
```

---

## 5. 核心实体模型

### 5.1 活动相关

建议保留当前活动主表，同时增加“归一化视图”或归一化结果表。

#### `activities`

保留原始业务字段，作为运营编辑和展示主表。

#### `normalized_activities`

建议字段：

- `activity_id`
- `normalization_version`
- `issuer_entity_key`
- `issuer_group_key`
- `card_network_key`
- `card_product_key`
- `country_code`
- `region_code`
- `card_type_constraint`
- `card_level_min_key`
- `event_type_key`
- `recall_keys_json`
- `normalized_at`

说明：

- `issuer_entity_key` 例如 `hsbc_cn`
- `issuer_group_key` 例如 `hsbc`
- `card_product_key` 例如 `hsbc_travel_signature_cn`
- `card_level_min_key` 例如 `platinum`
- `card_type_constraint` 使用和 `card_type_code` 相同的 code，例如 `credit` / `debit`
- `card_level_min_key` 使用和 `card_level_code` 相同的 code，匹配时按等级优先级判断“该等级及以上”

### 5.2 用户卡相关

#### `user_cards`

保留用户原始录入信息和展示字段。

#### `normalized_user_cards`

建议字段：

- `user_card_id`
- `user_id`
- `normalization_version`
- `issuer_entity_key`
- `issuer_group_key`
- `card_network_key`
- `card_product_key`
- `country_code`
- `region_code`
- `card_type_key`
- `card_level_key`
- `recall_keys_json`
- `normalized_at`

### 5.3 匹配结果相关

#### `user_activity_matches`

建议字段：

- `id`
- `user_id`
- `activity_id`
- `best_user_card_id`
- `match_status`
- `match_score`
- `confidence_score`
- `hard_hit_codes_json`
- `soft_hit_codes_json`
- `explanation_codes_json`
- `normalization_version`
- `rule_version`
- `computed_at`
- `invalidated_at`

说明：

- `match_status` 例如 `matched / filtered / stale`
- 一条活动可由多张卡命中，但需要记录“最佳命中卡”和聚合解释

### 5.4 推送决策相关

#### `push_delivery_decisions`

建议字段：

- `id`
- `user_id`
- `activity_id`
- `match_id`
- `channel`
- `decision`
- `decision_reason_codes_json`
- `scheduled_at`
- `sent_at`
- `dedupe_key`
- `created_at`

说明：

- 匹配成功不等于一定推送
- 推送决策需要独立建模，避免匹配逻辑和频控逻辑耦合

---

## 6. 归一化方案

### 6.1 为什么归一化必须独立

以下输入在业务上可能等价，但字符串并不相同：

- 汇丰
- HSBC
- hsbc
- 香港汇丰
- 汇丰香港

如果匹配层直接用文本判断，会产生：

- 召回不足
- 错误推送
- 规则爆炸
- 难以解释和修复

因此必须先把原始输入转换为标准键，再进行匹配。

### 6.2 标准键设计

建议每个核心维度都有稳定 canonical key：

- `issuer_entity_key`
- `issuer_group_key`
- `card_network_key`
- `card_product_key`
- `country_code`
- `region_code`
- `card_type_key`
- `card_level_key`

### 6.3 归一化数据来源

归一化需要由 3 种来源共同完成：

#### A. 主数据目录

例如：

- 银行目录
- 银行集团目录
- 卡组织目录
- 卡产品目录
- 地区目录

#### B. 别名表

建议新增别名表：

- `issuer_aliases`
- `card_product_aliases`
- `region_aliases`

其中 `issuer_aliases` 建议字段：

- `alias_text`
- `normalized_alias_text`
- `issuer_entity_key`
- `issuer_group_key`
- `match_type`
- `priority`
- `status`

### 6.4 归一化流程

推荐按以下顺序执行：

1. 文本清洗
2. 统一大小写
3. 去空格、常见标点、括号、地区前后缀
4. 优先精确命中主数据
5. 再查别名表
6. 再走规则映射
7. 仍失败则标记为 `unknown` 并进入待人工补录

### 6.5 归一化结果要求

归一化输出必须包含：

- 标准键
- 命中来源
- 命中规则
- 置信度
- 归一化版本

例如：

```json
{
  "issuer_entity_key": "hsbc_hk",
  "issuer_group_key": "hsbc",
  "matched_by": "issuer_aliases",
  "matched_alias": "香港汇丰",
  "confidence": 0.98,
  "normalization_version": 3
}
```

---

## 7. 候选召回设计

### 7.1 目标

通过低成本索引键，把可能命中的活动集合快速缩小。

### 7.2 基本思路

活动上线时，生成自己的召回键集合。

用户卡录入时，也生成自己的召回键集合。

匹配时，不直接遍历全部活动，而是：

1. 取用户卡的召回键
2. 查活动召回索引表
3. 得到候选活动 id 集合
4. 再做精排

### 7.3 召回键规范

建议召回键形如：

- `issuer_entity:hsbc_cn`
- `issuer_group:hsbc`
- `network:visa`
- `product:hsbc_travel_signature_cn`
- `country:CN`
- `region:CN-SH`
- `issuer_group:hsbc|network:visa`
- `issuer_entity:hsbc_hk|region:HK`

### 7.4 召回键表

建议新增：

#### `activity_recall_keys`

- `activity_id`
- `key_type`
- `key_value`
- `created_at`

加索引：

- `(key_type, key_value, activity_id)`

#### `user_card_recall_keys`

- `user_card_id`
- `user_id`
- `key_type`
- `key_value`
- `created_at`

### 7.5 首期召回策略

首期建议使用以下强召回键：

- 发卡行实体
- 发卡行集团
- 卡组织
- 卡产品
- 国家
- 地区
- 银行 + 卡组织组合

不建议首期只用地区键单独召回，否则误报会明显增加。

---

## 8. 匹配规则引擎

### 8.1 规则分层

匹配规则分三类：

#### A. 必须命中条件 `hard_constraints`

示例：

- 活动限定 `issuer_entity_key` 时必须命中
- 活动限定 `issuer_group_key` 时必须命中
- 活动限定 `card_network_key` 时必须命中
- 活动限定 `card_product_key` 时必须命中
- 活动限定 `country_code` / `region_code` 时必须命中
- 活动限定 `card_type_constraint` 时必须命中
- 活动限定 `card_level_min_key` 时卡等级必须达标

重要约束：

- `hard_constraints` 只负责判断“是否具备参与资格”
- 任意一条 `hard_constraint` 失败，都必须直接判定为 `not eligible`
- 失败的硬门槛绝不允许被其他加分项抵消
- `not eligible` 的结果不得进入推送候选池

#### B. 加权信号 `soft_signals`

示例：

- 命中具体卡产品，加较高权重
- 命中地区，加中等权重
- 命中集团级别而非实体级别，加较低权重
- 活动价值分高，提高排序
- 活动即将结束，提高排序

#### C. 推送闸门 `push_gates`

示例：

- 用户关闭渠道
- 最近已推送相似活动
- 活动已接近失效
- 低置信度结果不推送，只展示在页面

### 8.2 资格门槛、排序分数与推送决策的严格边界

这是系统必须长期坚持的核心原则：

1. 资格门槛判断
2. 排序打分
3. 推送决策

这三者必须严格分离，不得混用。

#### 资格门槛判断 `eligibility`

回答的问题是：

- 这个用户是否客观上有资格参加该活动

输出应为：

- `eligible = true / false`
- `failed_constraint_codes`
- `passed_constraint_codes`

如果 `eligible = false`：

- 不再计算推送优先级
- 不得通过任何渠道主动推送
- 可按产品策略决定是否在后台或运营面板保留诊断记录

#### 排序分数 `ranking_score`

回答的问题是：

- 在“已经具备参与资格”的用户中，这条活动对谁更相关、更值得优先提醒

排序分数只能用于：

- 排序
- 分层
- 选择渠道优先级
- 控制推送预算

排序分数不能用于：

- 替代参与资格判断
- 覆盖失败的硬门槛

#### 推送决策 `delivery_decision`

回答的问题是：

- 对一个已经具备资格的用户，现在是否值得通过某渠道打扰他

推送决策应综合：

- `eligible`
- `ranking_score`
- `confidence_score`
- `urgency`
- `channel preference`
- `frequency control`
- `dedupe`

#### 错误示例

错误逻辑：

- 地区门槛失败
- 但银行、卡组织、价值分很高
- 总分仍然较高
- 最终仍触发推送

这是必须禁止的误推场景。

#### 正确逻辑

如果活动要求：

- 汇丰中国
- Visa
- 上海地区
- 白金及以上

某用户满足：

- 汇丰中国
- Visa
- 白金

但不满足：

- 上海地区

则结果必须为：

```json
{
  "eligible": false,
  "failed_constraint_codes": ["region_exact_required"],
  "ranking_score": null,
  "push_decision": "no_push"
}
```

而不能因为其他维度得分较高而进入推送。

### 8.3 建议的首期规则优先级

#### 第一优先级

- 具体卡产品命中

#### 第二优先级

- 发卡实体 + 卡组织命中

#### 第三优先级

- 发卡集团 + 卡组织命中

#### 第四优先级

- 发卡实体 + 地区命中

#### 第五优先级

- 发卡集团 + 地区命中

说明：

- 银行是主轴
- 卡组织和地区是过滤与增强条件
- 仅地区命中不应单独视为高置信匹配

### 8.4 卡等级规则

卡等级应统一映射成内部序值，再判断是否满足下限：

- `classic / standard / green`
- `gold`
- `platinum`
- `signature / world / diamond`
- `infinite / world_elite / centurion`

注意：

- 各卡组织等级命名不同，但内部需要统一比较维度
- 统一等级序值只用于匹配，不用于前端展示

### 8.5 规则版本化

所有匹配结果必须记录 `rule_version`。

原因：

- 规则升级后需要判断哪些历史结果失效
- 便于做 AB Test 和回溯分析

---

## 9. 打分与解释

### 9.1 分数用途

分数只用于排序与推送优先级，不用于代替资格规则。

只有 `eligible = true` 的结果才允许进入打分阶段。

### 9.2 建议分数构成

- 具体卡产品命中：+50
- 发卡实体命中：+25
- 发卡集团命中：+15
- 卡组织命中：+10
- 国家命中：+6
- 地区命中：+8
- 卡种命中：+5
- 卡等级达标：+5
- 活动高价值：+5
- 活动高时效：+5

说明：

- 上述分数是排序信号，不是资格信号
- 分数应优先表达“相关性”和“提醒价值”
- 不应用于弥补资格缺失

### 9.3 解释码

建议统一使用机器可读 explanation code：

- `issuer_entity_exact`
- `issuer_group_exact`
- `network_exact`
- `product_exact`
- `country_exact`
- `region_exact`
- `card_type_exact`
- `card_level_satisfied`
- `value_score_boost`
- `urgency_boost`

前端和运营后台都优先依赖 explanation code 再映射成人类可读文案。

### 9.4 分数如何参与推送决策

不建议采用“单一总分阈值”直接决定推送与否。

推荐顺序：

1. 先判断 `eligible`
2. 再计算 `ranking_score`
3. 再根据推送策略做 `delivery_decision`

推荐分层：

- `Tier S`
  高匹配、高价值、高时效
- `Tier A`
  高匹配，适合主动推送
- `Tier B`
  中等匹配，优先在站内或低频渠道展示
- `Tier C`
  弱匹配，只保留候选或不展示

注意：

- 10 分和 8 分的差异不应直接映射为“推”与“不推”
- 更合理的解释是“优先级、渠道、时机”不同
- 真正的推送边界应由推送决策策略维护

### 9.5 分数与阈值的维护机制

分数权重和推送阈值不应永久写死在代码中。

建议拆成三类配置：

#### A. 资格规则配置

用于定义：

- 哪些字段属于 `hard_constraints`
- 哪些字段在不同活动域中属于强门槛

#### B. 排序权重配置

用于定义：

- `product_exact = +50`
- `region_exact = +8`
- `urgency_boost = +5`

#### C. 推送策略配置

用于定义：

- 不同层级对应的渠道
- 不同渠道的最小分数要求
- 高频活动或高价值活动的特殊策略

配置来源应由：

- 产品
- 运营
- 数据反馈

共同维护，而不是完全依赖工程师拍脑袋设定。

后续应依据这些指标持续校正：

- 点击率
- 打开率
- 转化率
- 退订率
- 投诉率
- 误推反馈

---

## 10. 性能与容量估算

## 10.1 输入规模

按当前预估：

- 用户数：1000
- 活动数：1000
- 人均持卡：10

则用户卡规模约：

- `1000 * 10 = 10000` 张卡

### 10.2 为什么不能全量暴力匹配

如果每次全量重算做：

- `10000 user_cards * 1000 activities`

则单次全表扫描即达到千万级比较，而且规则变复杂后计算成本会继续上升。

### 10.3 推荐策略

- 平时只做增量重算
- 活动上线只重算该活动相关用户
- 用户加卡只重算该用户相关活动
- 规则升级时再做批量后台重算

### 10.4 数据库索引建议

#### `normalized_activities`

索引建议：

- `(issuer_entity_key, card_network_key)`
- `(issuer_group_key, card_network_key)`
- `(card_product_key)`
- `(country_code, region_code)`
- `(lifecycle_status, updated_at)`

#### `normalized_user_cards`

索引建议：

- `(user_id, issuer_entity_key)`
- `(user_id, issuer_group_key)`
- `(user_id, card_product_key)`
- `(user_id, country_code, region_code)`

#### `user_activity_matches`

索引建议：

- `(user_id, match_status, match_score DESC)`
- `(activity_id, match_status)`
- `(computed_at)`

---

## 11. 增量重算流程

### 11.1 用户卡变更触发

触发场景：

- 新增卡片
- 编辑卡片
- 删除卡片
- 卡片归一化结果变化

流程：

1. 重算该卡的归一化结果
2. 重建该卡的召回键
3. 找到候选活动
4. 重算该用户与候选活动之间的匹配
5. 失效旧结果
6. 刷新推送决策

### 11.2 活动变更触发

触发场景：

- 活动创建
- 活动审核通过上线
- 活动下线
- 活动匹配条件修改

流程：

1. 重算该活动的归一化结果
2. 重建该活动的召回键
3. 找到候选用户卡
4. 按用户聚合重算匹配
5. 刷新推送决策

### 11.3 规则或别名变更触发

触发场景：

- 银行别名调整
- 产品别名新增
- 规则版本升级

流程：

1. 定位受影响实体范围
2. 批量重建归一化结果
3. 批量失效旧匹配
4. 分批重算

注意：

- 规则变更必须走后台任务，不应阻塞在线请求

---

## 12. 推送决策引擎

### 12.1 职责边界

匹配系统负责回答：

- 这个活动适不适合这个用户

推送系统负责回答：

- 现在要不要通过这个渠道推给这个用户

两者必须解耦。

### 12.2 推送输入

推送决策应至少依赖：

- `eligible`
- `match_score`
- `confidence_score`
- `activity urgency`
- `activity value_score`
- `user channel preferences`
- `user active status`
- `user recent push history`
- `dedupe_key`

### 12.3 首期推送闸门

- 用户必须通过资格门槛
- 用户必须为有效账户
- 用户必须开启对应推送渠道
- 活动必须在线
- 匹配置信度达到阈值
- 近 24 小时内同一活动不得重复推送
- 同类活动推送需做频控

补充约束：

- `eligible = false` 的结果无论分数多高都必须禁止主动推送
- 推送日志应记录失败原因，便于排查误推

---

## 13. 引擎设计与复用策略

### 13.1 目标

我们需要的不是一个单纯的“规则引擎”，而是一个完整的匹配平台。

因此要明确区分：

- 哪些能力可以复用成熟组件
- 哪些能力必须按本项目业务自研

### 13.2 适合复用的组件范围

可考虑复用的范围：

- 规则表达层
- 轻量规则执行器
- 策略配置表达

不适合直接外包给第三方组件的范围：

- 归一化
- 主数据与别名治理
- 候选召回
- 物化匹配结果
- 增量重算
- 推送去重与频控

### 13.3 组件选型原则

选型原则如下：

#### 可以直接复用的条件

- 与我们的约束模型足够契合
- 接入成本低
- 运行时和维护成本可控
- 不引入过重的概念负担
- 能支持解释与测试

#### 不建议复用的情况

- 框架很重，但我们只用到很小一部分能力
- 难以与当前 Python / FastAPI / SQL 架构融合
- 规则可读性和可调试性差
- 无法支持我们的增量重算和召回设计

### 13.4 推荐结论

当前更推荐：

- 自研匹配框架
- 规则表达层可按需要引入轻量组件

不推荐：

- 把完整匹配系统建立在一个重型通用规则引擎之上

推荐原因：

- 我们的核心难点不在“单条规则执行”
- 而在“归一化 + 候选召回 + 精排 + 推送决策 + 增量重算”

也就是说，即使引入外部组件，也只能替代其中一小层。

### 13.5 建议的工程落点

首期优先自研以下核心：

- canonical 主数据与 alias 管理
- 归一化模块
- recall keys 模块
- constraint builder
- constraint executor
- scoring
- delivery decision

如果后续发现某一层有高契合度组件，可局部替换，但不应反过来让整体架构被某个引擎绑死。

---

## 14. 模块落地建议

建议在代码层引入以下模块，而不是继续把逻辑集中在单一 service 文件中：

- `app/matching/normalization.py`
- `app/matching/aliases.py`
- `app/matching/recall_keys.py`
- `app/matching/recall.py`
- `app/matching/rules.py`
- `app/matching/scoring.py`
- `app/matching/explain.py`
- `app/matching/recompute.py`
- `app/push/decision.py`

### 13.1 职责划分

#### `normalization.py`

负责原始文本到 canonical key 的转换。

#### `aliases.py`

负责别名词典、主数据目录访问。

#### `recall_keys.py`

负责从标准化实体生成召回键。

#### `recall.py`

负责候选活动 / 候选用户卡查询。

#### `rules.py`

负责 hard constraints 判断。

#### `scoring.py`

负责 soft signals 与最终分数。

#### `explain.py`

负责生成 explanation codes。

#### `recompute.py`

负责增量重算编排。

#### `decision.py`

负责推送渠道、频控、去重和时机判断。

---

## 15. 分阶段执行建议

考虑到当前规划较多，不适合一次性全部完成，建议分阶段推进，但每阶段都要保证架构方向正确。

### Phase 0：方案冻结与验收定义

目标：

- 明确 canonical 字段
- 明确规则边界
- 明确验收 case

产出：

- 本技术方案
- 验收用例清单
- 字段字典

### Phase 1：归一化与强门槛能力

目标：

- 建立 canonical 主数据
- 建立 alias 表
- 建立归一化输出
- 建立 `eligibility` 机制

本阶段不追求复杂推送，只要求：

- 能准确判断用户是否符合参与资格
- 不发生“硬门槛失败但误推”的问题

### Phase 2：候选召回与基础精排

目标：

- 建立 recall keys
- 引入候选召回
- 对 `eligible=true` 的结果做排序打分

本阶段重点：

- 减少暴力扫描
- 提供页面级排序能力

### Phase 3：物化匹配与增量重算

目标：

- 建立 `user_activity_matches`
- 支持用户卡 / 活动增量重算
- 页面查询改读物化结果

### Phase 4：推送决策与渠道接入

目标：

- 建立 `push_delivery_decisions`
- 接入频控、去重和渠道策略
- 接入发送链路

### Phase 5：规则治理与优化

目标：

- 规则版本化
- 数据反馈调优
- 误推分析
- 监控和后台治理工具

### 分阶段原则

- 每一阶段都必须保留未来扩展接口
- 不能为了快速上线而把资格门槛、召回、推送决策重新耦合回一个 service 文件
- Phase 1 就必须把“误推防线”建好

---

## 16. 与现有仓库的迁移建议

### 14.1 当前状态

当前仓库已有：

- 活动主数据
- 用户卡主数据
- 基础账户体系
- 活动详情与列表页

但当前匹配逻辑仍偏页面查询式，不适合作为最终核心引擎。

### 14.2 迁移分阶段

#### Phase 1：建模与归一化

- 增加归一化表
- 增加别名表
- 增加主数据目录
- 所有新写入数据同步归一化

#### Phase 2：候选召回

- 增加召回键表
- 接入活动 / 用户卡召回键生成
- 页面查询改走“召回 + 精排”

#### Phase 3：匹配结果物化

- 增加 `user_activity_matches`
- 活动上线、用户加卡时触发增量重算
- 账户页和详情页改读物化匹配结果

#### Phase 4：推送决策

- 增加 `push_delivery_decisions`
- 加入渠道、频控、去重
- 接入邮件 / 其他渠道

#### Phase 5：规则治理

- 规则版本化
- 别名治理后台
- 重算任务调度
- 监控和效果评估

---

## 17. 验收与测试用例

匹配系统必须在设计阶段就定义验收标准，而不是等实现后再补测试。

### 17.1 正常场景

#### Case 1：银行活动完全命中

- 用户持有汇丰中国 Visa 白金卡
- 活动要求汇丰中国 Visa 白金及以上
- 地区一致

期望：

- `eligible = true`
- 进入排序与推送候选
- explanation codes 完整

#### Case 2：银行集团命中但未限定实体

- 用户持有香港汇丰卡
- 活动要求 `issuer_group = hsbc`
- 未限定实体

期望：

- `eligible = true`
- 命中集团级解释码

#### Case 3：电商活动会员命中

- 用户为 JD PLUS 会员
- 活动要求平台 JD 且 PLUS 会员

期望：

- `eligible = true`
- 匹配结果进入排序

### 17.2 异常场景

#### Case 4：硬门槛失败但其他项很高

- 活动要求上海地区
- 用户不在上海
- 其他维度全部命中

期望：

- `eligible = false`
- `ranking_score = null` 或不进入推送排序
- `push_decision = no_push`

这是首期必须覆盖的高优先级验收项。

#### Case 5：别名归一化失败

- 用户输入 `香港汇丰`
- alias 表缺失该映射

期望：

- 归一化结果标记为 `unknown`
- 不应误判为其他银行
- 应进入待治理队列或待人工补录视图

#### Case 6：活动条件缺失或歧义

- 活动来源文本只写“汇丰活动”
- 未说明实体 / 地区 / 卡组织

期望：

- 可生成低置信度归一化结果
- 若资格信息不足，默认不得进入高优先级主动推送

#### Case 7：重复推送

- 同一用户同一活动短时间内重复命中

期望：

- 推送去重生效
- 不重复主动触达

### 17.3 性能场景

#### Case 8：1000 活动 / 1000 用户 / 10000 卡

期望：

- 页面查询不依赖全量暴力扫描
- 单用户增量重算范围可控
- 活动上线触发重算时不阻塞主流程

### 17.4 回归要求

以下场景必须写成自动化测试：

- alias 命中
- alias 未命中
- 集团命中 / 实体不命中
- 卡等级边界
- 卡种边界
- 地区边界
- 硬门槛失败禁止推送
- 去重与频控

---

## 18. 非功能性要求

### 15.1 准确性

- 高价值推送误报率必须低
- 规则回归测试必须覆盖别名、地区、卡等级边界

### 15.2 稳定性

- 匹配重算失败不能影响主流程写入
- 应支持重试和补偿任务

### 15.3 可观测性

建议监控：

- 每日匹配总数
- 每日推送总数
- 召回候选平均数量
- 单次重算耗时
- 低置信度匹配占比
- 命中解释码分布
- 推送点击率 / 打开率 / 退订率

### 15.4 可测试性

测试至少覆盖：

- 中英别名归一化
- 集团与实体区分
- 卡产品优先于银行级匹配
- 地区限制
- 卡种限制
- 卡等级下限
- 候选召回正确性
- 增量重算正确性
- 推送去重

---

## 19. 首期强约束结论

为了保证匹配模块从一开始就是长期可用的核心能力，首期实现必须满足以下约束：

- 匹配只使用归一化后的标准键，不直接用原始文本
- 匹配流程必须为“召回 + 精排”，不得长期使用全表暴力扫描
- 匹配结果必须物化，不能只靠运行时临时计算
- 每条匹配结果必须记录 explanation codes
- 推送决策必须与匹配决策解耦
- 所有规则必须版本化
- 硬门槛失败时必须直接判定 `not eligible`，不得通过加分进入推送

---

## 20. 推荐下一步落地顺序

建议按以下顺序继续推进：

1. 设计并落库 canonical 主数据和 alias 表
2. 设计 `normalized_activities` / `normalized_user_cards`
3. 设计召回键规范与索引表
4. 设计 `user_activity_matches`
5. 实现增量重算入口
6. 接入账户页 / 详情页查询
7. 再接推送决策与发送链路

这样可以确保系统从第一天开始就是围绕“精准匹配 + 可解释推送”搭建，而不是后期在 demo 逻辑上强行修补。
