# 活动维度模型设计方案（数据驱动）

本文件用 2026-11-21 ~ 11-28 两个真实卡友群的一周数据，反向推导活动数据模型应该建哪些维度、不该建哪些维度，并给出可落地的最小变更集。

## 0. 摘要

三条结论，三个动作。

| # | 数据结论 | 对应动作 |
|---|---|---|
| 1 | 「卡 → 活动」一维匹配在真实数据上 precision 只有 **62.3%**（456 个(人,活动)对里 20 个是误报），全部误报来自**地区/分行**缺失 | **P0**：把匹配从一维交集升级为二维交集（卡 ∩ 地区），并给 `activity_cards` 加 `branch_code` |
| 2 | 上周活动引用的 24 个卡产品里，目录只覆盖 **12 个（50%）**，一半高价值活动永远匹配不到人 | **P1**：卡目录补齐 + `card_requests` 回流机制 |
| 3 | 价值维度不可算：36 条线报里出现频率词的占 22%，但 `estimated_value_amount` 只能存单次面值，导致「2元/天」和「50元/月」同分；抽奖类还会被高估 | **P2**：奖励拆成 面值 / 门槛 / 频率 / 次数，`value_score` 改为派生 |

**核心判断：需要调整，但只调一处结构性缺陷（地区维度）。** 其余是字段粒度和运营状态，不需要另起一套评分/归一化体系。

---

## 1. 数据来源与口径

| 项 | 值 |
|---|---|
| 群 1 | 通天马牌VIP服务群，9,058 条，203 人发言，11-21 ~ 11-28 |
| 群 2 | 九分Club卡友4-农YYDS，3,776 条，124 人发言，同区间 |
| 可解析线报 | 通 167 条 / 九 23 条（含优惠词 + 银行或金额，去噪后） |
| 图片截图 | 619 + 188 张（**未 OCR**，覆盖缺口） |
| 回归样本 | 人工整理 38 条活动 × 12 个持卡人画像 = 456 个(人,活动)对，见附录 A/B |
| 时区/工具 | `Asia/Shanghai`，`wechat_reader.py messages --since --until`，只读 |

口径限制（写方案时必须承认的）：

1. 统计基于**文本**，截图里的活动没进样本，所以"某维度出现率"是**下限**而非真值。
2. "线报覆盖率"这个词本身有误导性：一条活动常常被拆成 5 条闲聊转发，逐条统计会放大小额活动的权重。所以下文判断维度用**「是否改变命中集合/排序」**，不用出现频率。

---

## 2. 现状模型盘点（代码事实）

```
issuers(code, name, country_code)
card_products(code, display_name, alias, issuer_code, network_code, level_code, type_code)
user_cards(id, user_id, product_code, nickname)
wool_activities(..., country_code, region_code, card_network_code,
                card_type_restriction, card_level_requirement,
                estimated_value_amount, value_score, urgency_level_code,
                participation_condition, participation_steps, ...)
activity_cards(activity_id, product_code)
```

匹配（`docs/card-and-activity-model.md` §3）：

```sql
SELECT DISTINCT a.*
FROM wool_activities a
JOIN activity_cards ac ON ac.activity_id = a.id
JOIN user_cards uc ON uc.product_code = ac.product_code AND uc.user_id = :user_id
WHERE a.lifecycle_status = 130
```

盘点出的四个事实：

1. **匹配只用了卡。** `region_code` / `country_code` 字段存在，但没有任何代码读取（`grep -rn region_code app/` 只命中定义和 insert），是**死字段**。
2. **卡上没有任何地区属性。** `card_products` 没有发卡分行，`users` 没有省市。所以"苏州工行的卡"和"上海的工行卡"在系统里是同一个 `icbc_platinum`。
3. **价值只有一个标量。** `estimated_value_amount`(单次) + `value_score`(TINYINT 手工档)。
4. **活动层的卡属性是冗余的。** `card_network_code` / `card_type_restriction` / `card_level_requirement` 三个字段的信息在 `card_products` 里已经存在，属于重复建模，且没有校验，容易和目录打架。

---

## 3. 数据给出的诊断

### 3.1 维度必要性检验：逐维打开，看命中集合怎么变

固定 38 条真实活动 × 12 个持卡人，只切换匹配维度：

| 匹配维度 | 命中 (人,活动) 对 | 相对现状 | 解读 |
|---|---|---|---|
| 仅卡（现状） | 53 | — | 20 个误报 |
| 卡 + 活动地区 | 34 | **−19** | 地区一开就砍掉 19 个误报 |
| 卡 + 分行 | 46 | −7 | 分行是地区的一个子集，单独开只能抓一部分 |
| 卡 + 地区 + 分行 | 33 | **−20** | 人工真值 = 33，**全部误报被消除** |

结论：**地区维度是唯一能显著改变命中集合的维度**。这正是"值得建模"的定义。

### 3.2 20 条误报的归因

| 归因 | 条数 | 典型 |
|---|---|---|
| 城市/省限定活动推给了外地持卡人 | 17 | 天津农行还款、广州农行 10000-10、河北中石油、湖南高端卡返现 |
| 分行发行专属（同卡不同分行） | 2 | 苏州工行 500-88、上海工行 1元购50 |
| 需改定位（活动地区可绕过） | 1 | 浦发浙里超惠吃（定位杭州） |

注意第三类：**"需改定位"不是硬限制，是软限制**。群内明确存在"改定位抢券"的玩法，所以模型要能区分 `hard_region` 和 `soft_region`（可定位绕过），否则会把可参与的活动判为不可参与。

### 3.3 卡目录覆盖只有 50%

上周活动引用到的 24 个卡产品，`card_products` 里只有 12 个：

| 目录已有（12） | 目录缺失（12） |
|---|---|
| 工银白金、工银星座、龙卡白、金穗白、民生白、交行白、中信白、浦发AE白、兴业白、平安白、汇丰Pulse 等 | **农行 Visa 全球支付卡、农行运通卡、农行 Visa 商务版、上海银行银联卡、广发白金、邮储信用卡、华夏白金、长沙银行、江苏银行、宁波银行、武汉农商行、浦发借记卡** |

后果：「卡目录即真相」这条原则没错，但**目录不全时它等于"高价值活动全部静默丢弃"**——因为活动必须绑定至少一张卡才能上线，绑不上就等于不存在。而这些问题卡恰恰是折算率最高的（农行境外 3%、上行境外 2%、苏工 17.6%）。

### 3.4 价值维度不可算（含一个陷阱）

- 频率词出现在 22% 的线报里：`每月 33`、`限1次 25`、`每周 15`、`每日 5`。同样的 20 元，`月限1次` 与 `日限1次` 年化差 30 倍。
- 实测把"绝对金额"换成"月化金额"排序，前 8 名换掉 3 个（a30 广州农行 10000-10×20次 从榜外升到第 2，月化 4000）。
- **陷阱**：如果直接用"面值 × 次数"算月化，抽奖类活动会被严重高估（光大口令抽 3.8-188 元 × 30 天 = 27000，直接冲到第一）。所以：

> 抽奖类必须存**期望值**（`expected_value`），不能用面值上限；固定立减才用 `reward_cash`。

### 3.5 运营层信号

| 信号 | 数据 | 现状 |
|---|---|---|
| 名额 | 「名额」22 次，群内动作是「有名额了 → @所有人」 | 无字段，只能塞 `urgency_level_code` |
| 报名 | 报名/邀约类占 18%-30%（九分群 30%）；交行王者之战"没报名=白刷" | 藏在 `participation_condition` TEXT |
| 叠加 | 群内高频话术"叠加境外返现""叠加3倍积分" | 无字段 |
| 风控 | 浦发风控短信、广发积分清零+限额500、兴业要发票 | 无字段 |

`名额`、`报名`、`风控` 三者都是**布尔或枚举级别的开关**，但直接决定"这条活动对我是 0 还是有价值"，值得进模型。

---

## 4. 维度取舍：判据与结论

### 4.1 判据（三问）

一个维度值得进模型，必须至少满足一条：

1. **改变命中集合**——不同取值会让不同用户看到/看不到（如地区、分行）
2. **改变排序**——不同取值的价值量级不同（如频率、次数、名额状态）
3. **改变行动**——用户看到后动作不同（如需报名、需邀约、需改定位）

只满足"能在详情页展示"的，一律放 `tags` 或 `content`，不建字段。

### 4.2 维度矩阵

| 维度 | 作用面 | 基数 | 可枚举 | 数据可得性 | 结论 |
|---|---|---|---|---|---|
| 卡产品 `product_code` | 命中 | 24+ | 是（目录） | 高 | **保持**（唯一匹配主键） |
| 活动地区 | 命中 | 344 市 | 是（GB/T 2260） | 高（线报常带城市名） | **新增，P0** |
| 发卡分行 `branch` | 命中 | 300+ | 半（用城市码近似） | 中（用户要填） | **新增，P0** |
| 用户地区 | 命中 | 344 | 是 | 高（注册可问） | **新增，P0** |
| 国家 | 命中(弱) | 3 | 是 | 高 | **收敛为 CN/HK/GLOBAL** |
| 场景 `scenario` | 排序/筛选 | 10 | 是 | 高 | **新增枚举，P2** |
| 奖励形态 `reward_form` | 排序 | 6 | 是 | 高 | 已有 `event_type`，微调 |
| 频率 `frequency` | 排序 | 5 | 是 | 中（需解析文案） | **新增，P1** |
| 次数上限 | 排序 | — | 数值 | 中 | **新增，P1** |
| 门槛金额 | 排序 | — | 数值 | 高（文案里有） | **新增，P1** |
| 名额状态 | 排序/行动 | 4 | 是 | 中（需人工/脚本） | **新增，P1** |
| 需报名/需邀约 | 行动 | 2 | 是 | 高 | **新增，P1** |
| 需改定位 | 行动 | 2 | 是 | 中 | **新增，P1** |
| 叠加组 | 排序 | — | 字符串 | 低 | **P2，先放 tags** |
| 风险等级 | 行动 | 3 | 是 | 中 | **P2** |
| 卡组织 / 卡等级 | — | — | 是 | — | **从活动层删除**，join 卡目录 |
| 商户名 | — | 数百 | 否 | — | **不建模**，放 tags |

### 4.3 明确不建模的

1. **不按国家建多维。** 95%+ 境内人民币；跨境只有「境外通用」和「香港」两档，`CN / HK / GLOBAL` 三值封顶。
2. **不建商户实体表。** 京东、盒马、中石油、美团、孩子王有数百个，10 类场景枚举 + tags 的收益/成本比最高。
3. **不做归一化 + 召回 + 打分管线。** 这是历史包袱（已删除），地区只是把交集从 1 维扩到 2 维，不需要它。
4. **不在活动层存卡组织/卡等级。** 同一条"工行白金满200减50"在绑卡时已由目录筛选，活动层再存一份只会产生矛盾数据。

---

## 5. 目标数据模型

### 5.1 匹配语义：一维交集 → 二维交集 + 置信度降级

```
命中 = 卡集合交集
     AND 地区交集（活动无地区 = 全国通配）
     AND 分行交集（活动未限定分行 = 不限；用户未填分行 = 按城市近似降级）
```

三级降级规则（关键设计，避免"用户没填分行"导致漏报）：

### 5.2 地区的三个约束主体（重要修正）

「地区」不是同一维度的三种取值，而是**三个不同主体上的三个约束**。它们之间是 AND 关系，
因此一个字段装不下（`武汉光大中石油` 同时要求「人常住湖北」和「油站限武汉等 6 市」）。

按「谁违反了这个约束、谁就不能参与」来归位：

| 字段 | 约束谁 | 硬度 | 进索引过滤 | 值域来源 |
|---|---|---|---|---|
| `activity.issue_regions` | 卡（发卡地） | 硬 | 是（Must） | `user_cards.issue_region` + 所属省 |
| `activity.regions` | 人（所在地/常驻地） | 硬，可改定位 | 是（Must） | `users.province_code/city_code` |
| `activity.merchant_regions` | 交易（商户） | 软，可代充 | **否**，只产出 `warnings` | 查询上下文 `merchant_region` |

省市两级不做层级校验：卡侧候选集 = `{issue_region, 所属省}`，人侧候选集 = `{省, 市}`，
活动侧写哪一级都能命中。前提是城市与省份同时入库。

`merchant_regions` 故意不做必须命中：群里真实存在「给外地油卡代充」「改定位抢券」，
硬过滤会把这些人挡在外面，正确做法是命中后追加提示。

**已确认的产品决策（2026-11-28）：**

1. `user_cards.issue_region` **用户选填，默认不限制**。未填时**不加发卡地约束**，
   全部活动都会命中，但结果标 `confidence=degraded`，前端据此提示补全。
   代价：未填用户的误报率会回升，所以补全引导是产品侧必须做的动作。
2. `activity.merchant_regions` **由活动填充**。查询侧不传 `merchant_region` 时不判定，
   只通过返回的 `merchant_regions` 字段做展示与筛选；传了且不匹配才产出 `warnings`。
3. `quota_status` 由独立的更新流程维护，变更后靠重载生效（单行更新也走全量重载，
   1000 行 ≈ 4ms）。

> 历史方案（单字段 `regions` + 一列 `region_semantics`）已废弃：它在 9 条真实活动 × 7 个
> 画像上产生 3 处错误（2 处漏报异地办卡、1 处误报跨城代充），三主体方案 0 处。

### 5.3 表结构：新表 `activity`，**不迁移旧数据**

已确认：**不做 `wool_activities` → `activity` 的数据迁移，直接启用新格式。**
历史活动留在旧表只读，新表是唯一写入源。

DDL 在 `app/mysql_schema.py`（`CREATE TABLE activity` / `activity_rejected`），
`docs/mysql-schema.sql` 同步。关键列：

```sql
CREATE TABLE `activity` (
  id, group_id, title, status,
  merchants, countries,
  regions,          -- 人在哪
  issue_regions,    -- 卡在哪发
  merchant_regions, -- 店在哪（软约束）
  banks, networks, card_types, product_ids,
  min_level_weight,
  threshold_amount, discount_amount, discount_max, monthly_value,
  reward_form, frequency, max_times,
  audience, scenario, stack_group, risk_level, need_location_change,
  quota_status, quota_checked_at,
  start_time, end_time,          -- unix 秒
  raw_json, created_at, updated_at
);
```

用户侧字段（已在 `app/mysql_schema.py` 建表 + 迁移段落地，见 P0 第 1、2 步）：

```sql
ALTER TABLE `users`
  ADD `province_code` VARCHAR(12) DEFAULT NULL,
  ADD `city_code` VARCHAR(12) DEFAULT NULL;

ALTER TABLE `user_cards`
  ADD `issue_region` VARCHAR(12) DEFAULT NULL;  -- 省或市；NULL = 用户没填，不做发卡地约束
```

**地区码口径（已实现）**：统一用 **GB/T 2260**，省级 2 位、市级 4 位（如河南 `41`、郑州 `4101`）。
码表与校验在 `app/regions.py`（数据 `app/regions_data.py`，生成脚本
`scripts/generate_region_data.py`），活动侧与用户侧共用同一套码：

* 接口层接受中文名或码，统一规范化（`河南` / `41` 等价）；
* 未知地区、城市不属于所选省份一律 400，不静默降级；
* 采集入口：`PATCH /api/account/region`（账户页「我所在的省市」）与卡片创建/编辑里的发卡地
  （`POST /api/user/cards`、`PUT /api/user/cards/{id}` 的 `issue_region`），码表通过
  `GET /api/meta/regions` 下发；
* 未填的用户地区**不放宽成「只匹配国家级活动」**：引擎不加地区约束（放行全部），
  结果标 `confidence=degraded` 并在 `confidence_reasons` 里给出 `region_missing` /
  `issue_region_missing`，前端据此提示补全。

> 旧表上的 `region_code` / `card_network_code` / `card_level_requirement` 等字段不再演进。

### 5.3b 枚举定义（与现有 `app/models.py` 风格一致）

```python
REWARD_FORM_OPTIONS = [
    {"code": "cashback", "label": "返现"},
    {"code": "instant_discount", "label": "立减"},
    {"code": "threshold_discount", "label": "满减"},
    {"code": "points", "label": "积分"},
    {"code": "miles", "label": "里程"},
    {"code": "coupon", "label": "券"},
    {"code": "lottery", "label": "抽奖"},
    {"code": "gift", "label": "实物/礼品"},
]

FREQUENCY_OPTIONS = [
    {"code": "daily", "label": "每日"},
    {"code": "weekly", "label": "每周"},
    {"code": "monthly", "label": "每月"},
    {"code": "campaign", "label": "活动期内"},
    {"code": "once", "label": "一次性"},
]

QUOTA_STATUS_OPTIONS = [
    {"code": "unknown", "label": "未知"},
    {"code": "fresh", "label": "有名额"},
    {"code": "tight", "label": "紧张"},
    {"code": "gone", "label": "已抢完"},
]

RISK_LEVEL_OPTIONS = [
    {"code": "low", "label": "低风险"},
    {"code": "medium", "label": "中风险"},
    {"code": "high", "label": "高风险"},
]

SCENARIO_OPTIONS = [   # 取代 event_type_code 成为主维度，10 值封顶
    {"code": "repayment", "label": "还款/转账"},
    {"code": "fuel", "label": "加油/充电/缴费"},
    {"code": "grocery", "label": "商超/礼品卡"},
    {"code": "dining", "label": "餐饮/外卖"},
    {"code": "travel", "label": "出行/门票/酒店"},
    {"code": "cross_border", "label": "境外/跨境"},
    {"code": "miles_points", "label": "积分/里程"},
    {"code": "welcome", "label": "开卡/新户"},
    {"code": "shopping", "label": "电商购物"},
    {"code": "other", "label": "其他"},
]
```

### 5.4 写入契约（`app/activity_row.py`）

线报填充只需要产出符合下表的一行 dict，索引构建与校验全部由契约负责。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` / `title` / `start_time` / `end_time` | int/str/int/int | ✅ | — | `end_time` 必须晚于 `start_time` |
| `group_id` | str | | `=id` | 一活动多规则共享 |
| `status` | int | | 1 | 1 在线 / 0 下线 |
| `merchants` `banks` `networks` `card_types` `product_ids` | list[str] | | `["ALL"]` | 空数组会被拒绝 |
| `countries` | list[str] | | `["CN"]` | 跨境用 `["ALL"]` |
| `regions` | list[str] | | `["ALL"]` | **人在哪** |
| `issue_regions` | list[str] | | `["ALL"]` | **卡在哪发** |
| `merchant_regions` | list[str] | | `["ALL"]` | **店在哪**（软约束） |
| `min_level_weight` | int | | 0 | 0~100 |
| `threshold_amount` / `discount_amount` / `discount_max` | decimal | | 0 | 抽奖类把**期望值**填进 `discount_amount` |
| `frequency` | enum | | `once` | daily/weekly/monthly/campaign/once |
| `max_times` | int | | 1 | **每个周期内**的次数，不是一个月总次数 |
| `audience` | enum | | `all` | all/new/existing/invite_only |
| `scenario` | enum | | `other` | 场景，取代 `event_type_code`（旧码做 1 版映射） |
| `stack_group` | str | | `None` | 可叠加分组，最长 64 字符 |
| `risk_level` | enum | | `low` | low/medium/high |
| `need_location_change` | bool | | `False` | 可改定位参与（群内真实玩法） |
| `quota_status` | enum | | `unknown` | unknown/fresh/tight/gone |
| `monthly_value` | decimal | | 派生 | `面值 × max_times × 周期系数` |
| `raw_json` | dict | | `{}` | 展示文案、`valid_weekdays` 等长尾规则 |

枚举写错会**报错而不是降级**——静默降级会产出一条永远匹配不到的活动，比报错更难排查。

### 5.5 派生口径

```
monthly_value_amount =
    IF reward_form = 'lottery' THEN expected_value
    ELSE reward_cash
  × max_times_per_period
  × 周期系数(frequency)          -- daily:30  weekly:4  monthly:1  campaign/once:1

reward_rate_pct = reward_cash / spend_threshold × 100      (门槛为 0 或空 → NULL)
value_score     = 由 monthly_value_amount 分位映射到 1-9（保留现有字段语义，改为派生）
```

三条硬规则：

1. `lottery` 必须有 `expected_value`，缺失则视为 `value_score = NULL`，不进排序（避免 27000 那种虚高）。
2. 有 `spend_threshold` 且 `reward_rate_pct < 0.5` 的，排序降一档（0.2% 的凑数活动不该排在 5% 前面）。
3. `quota_status = 'gone'` 的在推送层直接过滤，但保留在列表里（用户可能仍想报名下一期）。

---

## 6. 运行时：索引重载、分页与多进程

代码：`app/activity_reload.py`（调度）+ `app/activity_matcher.py#match_page`（分页）。

### 6.1 为什么是轮询而不是写后重建

整表重建 1000 行约 4ms，所以写路径不需要挂钩子。写操作只改 MySQL，索引在下一轮追平，
一致性窗口 = `ACTIVITY_RELOAD_INTERVAL_SECONDS`（默认 30s）。

### 6.2 指纹不能只比 `MAX(updated_at)`

下线一条活动可能只改 `status`，**删除一条活动根本不改 `updated_at`**——两种情况
`MAX(updated_at)` 都不变，会漏掉重载。指纹是三元组：

```sql
SELECT COUNT(*) AS n,
       COALESCE(MAX(updated_at), 0) AS m,
       COALESCE(SUM(CRC32(CONCAT_WS('|', id, status, updated_at))), 0) AS h
FROM activity
```

### 6.3 多 worker

`uvicorn --workers N` 时每个进程各持一份索引，因此**每个进程各跑一个 reloader**，
各自轮询同一指纹。启动时的抖动按 pid 派生，避免 N 个进程同时重建。

| 需求 | 做法 |
|---|---|
| 最终一致（默认） | 多 worker + 轮询，窗口 ≤ interval |
| 改完立刻可见 | 单 worker |
| 强一致 + 高并发 | 外置索引服务，不在本方案范围 |

### 6.4 分页

`group` 聚合会让"取前 N 条"的条数不确定（N 条命中可能聚合成 N-6 条），所以
**先聚合再切片**，游标是 keyset：

```
ORDER BY monthly_value DESC, threshold_amount ASC, group_id ASC
cursor  = base64url({mv, th, gid})
```

用 keyset 而不是 offset，是为了翻页期间新活动上线时不会漏项或重复。

### 6.5 标题关键词（中文）

tantivy 没有内置中文分词，默认分词器会把中文当一个整词。这里用 ngram 分词器：

```python
analyzer = tantivy.TextAnalyzerBuilder(tantivy.Tokenizer.ngram()).build()
index.register_tokenizer("cjk_ngram", analyzer)   # 必须在建索引前注册
```

* 索引侧：`title` 字段用 `cjk_ngram`；
* 查询侧：`MatchContext(keyword="立减")` → 用同一个 analyzer 切 token → 多 token OR 成 Must 子句。

验证：`立减` 命中「满1000立减50」和「1元购50元微信立减金」，不命中「随机减」。
已知局限：数字串（`满1000`）会被切成多个 token，OR 之后偏宽，所以关键词只做**可选过滤**，不作为唯一排序依据。

### 6.6 不合格行去哪

`split_valid_rows(rows)` 返回 `(valid, rejected)`，`rejected` 带完整 payload 与错误原因。
重载时记一条汇总日志；填充流程应当把 rejected 写进 `activity_rejected` 表：

```sql
CREATE TABLE `activity_rejected` (
  id, source_id, payload JSON, errors JSON, created_at
);
```

静默丢弃是运维事故的主要来源——「活动填了却没上线」必须能查到原因。

### 6.7 开关

```env
ACTIVITY_INDEX_ENABLED=1              # 默认关闭，未建表时不启轮询
ACTIVITY_RELOAD_INTERVAL_SECONDS=30
ACTIVITY_RELOAD_JITTER_SECONDS=5      # 缺省 interval/6
```

开启后 `create_app` 的 lifespan 会在启动时建索引、关闭时取消任务；
`reloader.stats()` 暴露 `fingerprint / failures / last_error / engine.stats()`。

### 6.8 前端切流（已实现）

| 页面 | 主路径 | 兜底 |
|---|---|---|
| 首页 | `GET /api/activity-index/matches?page_size=20` | 索引 503 时回退 `/api/account/activity-matches`，并在状态标签注明「索引未就绪，暂用旧匹配」 |
| 账户页 | `GET /api/activity-index/matches`（游标分页 + 关键词 + 金额过滤） | 只展示 503 提示，不再重复渲染旧匹配面板 |
| 活动详情 | `GET /api/activity-index/matches/{activity_id}` | 返回 `in_index=false`（旧表活动）或 503 时，回退旧的卡交集匹配 |

旧的 `/api/account/activity-matches` **降级为兜底**，新代码不再调用。详情页的单条接口除
`matched` 外还返回 `in_index`，用来在迁移期区分「新表活动」和「旧表活动」——两者 id 空间不同，
不能混用。用户没填资料时详情页会显示 `region_missing` / `issue_region_missing` 的放宽提示。

> 迁移期注意：两套 id 空间不同，公共页按**整表**切换数据源（`ACTIVITY_PUBLIC_SOURCE=auto|activity|legacy`），
> 不按 id 混读。桥接行复用旧 id，所以旧详情链接不会断；但运营导入的新表行如果和旧活动撞 id，
> 桥接会跳过并打 `activity.bridge.conflict`，导入时请规划好 id 段。

## 7. 实施路线

### P0 —— 地区维度（唯一结构性变更）

| 步骤 | 文件 | 内容 | 状态 |
|---|---|---|---|
| 1 | `app/mysql_schema.py` | `users` 加地区、`user_cards` 加 `issue_region`、新表 `activity` 三列地区 | ✅ |
| 2 | `docs/mysql-schema.sql` | 同步 DDL | ✅ |
| 3 | `app/regions.py` + `app/models.py` | GB/T 2260 省市两级白名单与校验（未知码 400） | ✅ |
| 4 | `app/regions.py` / `activity_query.py` | 用户地区候选集 `{省, 市}`，仓储 → 引擎的翻译层 | ✅ |
| 5 | `app/activity_matcher.py` | 三个地区约束进索引过滤 + `confidence_reasons` | ✅ |
| 6 | `app/memory_repository.py` / `mysql_repository.py` | 两份实现同步（账号地区 + 卡发卡地） | ✅ |
| 7 | `tests/fixtures/activity_dimension_regression.json` + `tests/test_activity_dimension_regression.py` | 附录 A/B 固化成 38 活动 × 12 画像，precision/recall = 100%，附录 C 的 20 条误报必须为 0 | ✅ |

新表写入 + 公共页读数（原「下一步」）：

| 步骤 | 文件 | 内容 | 状态 |
|---|---|---|---|
| 8 | `app/activity_import.py` + `main.py import-activities` | 校验 → upsert，不合格行落 `activity_rejected` | ✅ |
| 9 | `app/activity_public.py` | 新表行 → 公共活动 payload（旧形状，前端零改动） | ✅ |
| 10 | `app/http_app.py` + `ACTIVITY_PUBLIC_SOURCE` | 公共列表/详情整表切源，`legacy` 可回滚 | ✅ |

验收：附录 A/B 的 456 个对上，precision ≥ 95%，recall ≥ 现状。

### P1 —— 价值结构化 + 目录补齐

- 奖励字段落地：`threshold_amount / discount_amount / discount_max / frequency / max_times /
  monthly_value` 已是新表字段与派生口径 ✅
- `value_score` 改为派生 ✅：索引构建期按 `monthly_value` 分位映射 1-9
  （`ActivityMatchEngine._assign_value_scores`）。三条规则已落地：
  抽奖类无期望值 → `None`；`raw_json.value_score` 手工覆盖优先；门槛 >0 且折算率 <0.5% 降一档。
  匹配结果与账户页/首页展示「价值分 X/9」；公共 payload 仍读 `raw_json.value_score` 覆盖值
- `quota_status` 由运营手改：SQL 模板在 `docs/ops-runbook.md` §3.1 ✅
- 卡目录补齐 ✅（13 个缺失产品，目录 45 款 / 27 家发卡行）
- `card_requests` 同产品 ≥3 人（去重后）自动置顶 ✅，列表返回 `request_count` / `pinned`

### 推送 / 领奖提醒（迁移状态）

* 新表推送已落地：`dispatch-pushes --source auto|legacy|activity`。
  `activity` 档用索引匹配（卡 ∩ 地区 ∩ 发卡地 ∩ 等级 ∩ 名额），写独立的
  `activity_index_push_dispatches`，不会和旧表 id 撞号；尊重推送金额门槛与地区资料。
* 新表**领奖提醒未落地**：新表还没有 `claim_*` 字段（`claim_reminder_enabled /
  claim_delay_days / claim_release_time / claim_starts_at / claim_note`），
  需要先补列与契约，再按 `activity_index_claim_dispatches` 去重。

### P2 —— 场景、叠加、风险（已落地）

- `activity.scenario` 取代 `event_type_code`；旧码由 `activity_public.LEGACY_EVENT_BY_SCENARIO`
  做 1 个版本的过渡映射，公共页 kicker 直接显示场景标签
- `stack_group` / `risk_level` 进契约与公共 payload；详情页展示"可叠加 / 风险等级"徽标
- `need_location_change` 进契约；列表页显示"可改定位"，详情页显示"可改定位参与"
- 契约校验：枚举写错、`stack_group` 超 64 字符会报错（不静默降级）

---

## 8. 风险与兜底

| 风险 | 影响 | 兜底 |
|---|---|---|
| 用户不填地区 → 召回骤降 | 致命 | 未填一律放行 + `degraded` 标记；注册后引导补全 |
| 用户不填发卡分行 | 漏掉分行专属高价值活动 | 用城市近似 + `degraded`，UI 提示"需确认发卡分行" |
| 目录补卡速度跟不上 | 一半活动静默丢弃 | 运营 SLA：`card_requests` 待办 ≥3 条即处理；活动上线前校验绑卡是否存在 |
| 抽奖类高估 | 排序失真 | `lottery` 强制走 `expected_value`，缺失即不排序 |
| `region_code` 编码不统一 | 匹配永远不中 | 只允许 GB/T 2260 六位码，写入时校验白名单 |
| 两份 repository 语义漂移 | 测试过、生产错 | 匹配语义抽成纯函数，两边共用 |

---

## 9. 验收标准

用附录 A/B 固化在 `tests/fixtures/activity_dimension_regression.json`（`tests/test_activity_dimension_regression.py` 执行）：

| 指标 | 现状 | P0 后目标 |
|---|---|---|
| precision（(人,活动) 对） | 62.3% (33/53) | **≥ 95%**（实测 100%） |
| recall | 100% | **≥ 100%**（不得下降） |
| 误报归因中"地区"占比 | 85% (17/20) | 0 |
| 用户未填地区时召回 | 100% | 100%（放行策略） |
| 用户未填分行时召回 | 100% | ≥ 90%（城市近似） |

---

## 附录 A：38 条活动样本（2026-11-21 ~ 11-28 实测）

| id | 活动 | 银行 | 卡 | 活动地区 | 分行 | 价值 | 折算率 | 频率×次数 | 报名 | 群 |
|---|---|---|---|---|---|---|---|---|---|---|
| a01 | 支付宝满20000随机减30-128 | 工行 | icbc_platinum | 全国 | — | 79 | 0.40% | 月×1 | 否 | 通 |
| a02 | 500-88（可叠砂之船598-60） | 工行 | icbc_platinum | 苏州 | 苏州 | 88 | **17.6%** | 期×1 | 否 | 九 |
| a03 | 支付宝收款 5000-10/3000-6/1000-2 各3次 | 建行 | ccb_platinum | 河南 | 河南 | 54 | 0.20% | 期×3 | 否 | 通 |
| a04 | 5000-30 / 3000-15 | 建行 | ccb_platinum | 贵阳 | 贵阳 | 30 | 0.60% | 期×1 | 否 | 通 |
| a05 | 云闪付满1000立减50 | 农行 | abc_platinum | 全国 | — | 50 | **5.0%** | 期×1 | 否 | 通 |
| a06 | Visa 境外线下笔笔返3% | 农行 | abc_visa_global ⚠️ | GLOBAL | — | 300 | 3.0% | 期×1 | 是 | 通/九 |
| a07 | 1元购50元微信立减金 | 工行 | icbc_platinum | 上海 | 上海 | 49 | 98% | 次×1 | 邀约 | 通 |
| a08 | 中石油充200随机减11.8-38.8 | 光大 | ceb_platinum | 武汉/黄冈/黄石/荆州/襄阳/宜昌 | — | 25 | 12.5% | 周×2 | 否 | 通 |
| a09 | 盒马30-15 | 武汉农商行 | whrcb_credit ⚠️ | 武汉 | — | 15 | 50% | 期×1 | 否 | 通 |
| a10 | 王者之战 1000/500/200/50 | 交行 | bocom_platinum | 全国 | — | 1000 | 0.63% | 月×1 | **是** | 通/九 |
| a11 | 网上国网电费10-9 | 交行 | bocom_platinum | 全国 | — | 18 | 90% | 月×2 | 否 | 通 |
| a12 | 中石油300-20 | 兴业 | cib_platinum | 全国 | — | 20 | 6.7% | 周×4 | 否 | 通 |
| a13 | 6元喝（古茗/喜茶） | 兴业 | cib_platinum | 全国 | — | 12 | 50% | 月×2 | 否 | 通 |
| a14 | 京东200-10 | 邮储 | psbc_credit ⚠️ | 全国 | — | 10 | 5% | 月×1 | 否 | 通 |
| a15 | 盒马50-5 | 浦发 | spdb_debit ⚠️ | 全国 | — | 5 | 10% | 月×1 | 否 | 通 |
| a16 | 浙里超惠吃 6.6/26.6 | 浦发 | spdb_ae_platinum | 杭州 | — | 52 | 26% | 月×2 | 否 | 通 |
| a17 | APP付款码被扫30-10 | 中行 | boc_greatwall_platinum | 全国 | — | 20 | 33% | 月×2 | 否 | 通 |
| a18 | 支付宝分期8000-200 | 中行 | boc_greatwall_platinum | 全国 | — | 200 | 2.5% | 期×1 | 否 | 通 |
| a19 | 云闪付3000-30 / 1000随机减 | 广发 | cgb_platinum ⚠️ | 全国 | — | 40 | 1.0% | 月×1 | 否 | 通 |
| a20 | 大白金收单（减1400+返1200） | 平安 | pab_platinum | 全国 | — | 1200 | — | 次×1 | 是 | 通/九 |
| a21 | 美团到店51减5-50 | 民生 | cmbc_platinum | 全国 | — | 20 | 20% | 月×1 | 否 | 通 |
| a22 | 金知了口令抽3.8-188 | 光大 | ceb_debit ⚠️ | 全国 | — | 30(上限) | — | 日×30 | 否 | 通 |
| a23 | 龙积分兑京东E卡 | 建行 | ccb_platinum | 全国 | — | 10 | — | 月×2 | 否 | 通 |
| a24 | 运通出境月满10万给3000京东E卡 | 农行 | abc_amex ⚠️ | GLOBAL | — | 3000 | 3.0% | 月×1 | 是 | 通 |
| a25 | 银联信用卡境外笔笔2% | 上海银行 | bosc_credit ⚠️ | GLOBAL | — | 200 | 2.0% | 期×1 | 否 | 通 |
| a26 | 云闪付/Pay 4.4% | 汇丰香港 | hsbc_hk_pulse | 香港 | — | 400 | 4.4% | 期×1 | 否 | 通 |
| a27 | 支付宝转账5000-10×10 | 邮储 | psbc_credit ⚠️ | 陕西 | — | 100 | 0.20% | 期×10 | 否 | 通 |
| a28 | 支付宝转账3000-3×3 | 中行 | boc_greatwall_platinum | 西藏 | — | 9 | 0.10% | 期×3 | 否 | 通 |
| a29 | 还款5000-10/2500-5 | 农行 | abc_platinum | 天津 | — | 10 | 0.20% | 期×1 | 否 | 通 |
| a30 | 10000-10（月20+次） | 农行 | abc_platinum | 广州 | — | 200 | 0.10% | 月×20 | 否 | 通 |
| a31 | 高端卡返现（12月） | 兴业 | cib_platinum | 湖南 | — | 200 | — | 期×1 | 邀约 | 通 |
| a32 | 中石油50-10 | 工行 | icbc_platinum | 河北 | — | 10 | 20% | 期×1 | 否 | 通 |
| a33 | 特邀预约5立减 | 宁波银行 | nbcb_credit ⚠️ | 宁波 | — | 5 | — | 次×1 | 邀约 | 通 |
| a34 | 存款补贴 存1w补100 | 长沙银行 | csbank_credit ⚠️ | 长沙/广州 | — | 300 | — | 期×1 | 否 | 通 |
| a35 | 支付宝收款5000-10/3000-6/1000-2 | 江苏银行 | jsbank_credit ⚠️ | 江苏 | — | 18 | 0.20% | 期×1 | 否 | 通 |
| a36 | 10元刷卡金券包 | 农行 | abc_platinum | 全国 | — | 10 | — | 次×1 | 邀约 | 通 |
| a37 | 刷3万得90 | 华夏 | hxb_platinum ⚠️ | 全国 | — | 90 | 0.30% | 期×1 | 否 | 通 |
| a38 | 白金开卡礼 300+270+400 | 兴业 | cib_platinum | 全国 | — | 970 | — | 次×1 | 是 | 通 |

⚠️ = 当前 `card_products` 目录缺失（12/24，覆盖率 50%）

## 附录 B：12 个持卡人画像

| 画像 | 城/省 | 持有卡 |
|---|---|---|
| 上海-A | 上海 | 工银白、经典白、金穗白 |
| 苏州-B | 苏州/江苏 | 工银白、金穗白 |
| 广州-C | 广州/广东 | 金穗白、中信白 |
| 武汉-D | 武汉/湖北 | 交行白、浦发AE白、光大白 |
| 北京-E | 北京 | 中信白、民生白 |
| 成都-F | 成都/四川 | 金穗白、兴业白 |
| 深圳-G | 深圳/广东 | 经典白、平安白 |
| 贵阳-H | 贵阳/贵州 | 龙卡白 |
| 香港-I | 香港 | 汇丰 Pulse |
| 杭州-J | 杭州/浙江 | 龙卡白、浦发AE白 |
| 郑州-K | 郑州/河南 | 龙卡白 |
| 长沙-L | 长沙/湖南 | 金穗白、兴业白 |

## 附录 C：旧模型 20 条误报明细

| 活动 | 被误推给 | 实际地区 |
|---|---|---|
| a02 苏州工行500-88 | 上海-A | 苏州 |
| a03 河南建行收款 | 贵阳-H、杭州-J | 河南 |
| a04 贵阳建行收款 | 杭州-J、郑州-K | 贵阳 |
| a07 上海工行1元购50 | 苏州-B | 上海 |
| a16 浦发浙里超惠吃 | 武汉-D | 杭州（可改定位） |
| a29 天津农行还款 | 上海-A、苏州-B、广州-C、成都-F、长沙-L | 天津 |
| a30 广州农行10000-10 | 上海-A、苏州-B、成都-F、长沙-L | 广州 |
| a31 湖南高端卡返现 | 成都-F | 湖南 |
| a32 河北中石油50-10 | 上海-A、苏州-B、郑州-K | 河北 |

> 归因：17 条城市/省限定、2 条分行专属、1 条需改定位。
