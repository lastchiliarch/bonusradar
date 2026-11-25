# 用户卡接口与配置说明

## 1. 当前实现范围

当前用户卡能力覆盖：

- 新增用户卡
- 编辑用户卡
- 查看单张用户卡详情
- 查看用户卡列表
- 删除用户卡
- 拉取用户卡元数据配置

当前实现不保存完整卡号、卡尾号、身份证等敏感信息。

当前前端录入策略：

- 发卡行编码使用自由文本输入
- 卡产品编码使用自由文本输入
- 卡组织和卡等级仍保留下拉与联动

## 2. 数据模型

主表：`user_cards`

当前保留字段：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | integer | 是 | 主键 |
| `user_id` | text | 是 | 用户 ID |
| `activity_type` | text | 是 | 当前固定为 `bank` |
| `raw_data` | text/json | 是 | 用户提交的原始维度，包括发卡行、国家、地区、卡组织、卡等级、卡种等 |
| `card_code` | text | 是 | 当前标准卡编码；已知产品会归一化到 `cards.code`，未知产品暂以用户输入占位 |
| `card_product` | text | 否 | 用户输入的卡产品文本，去掉首尾空白后原样保存 |
| `normalization_status` | text | 是 | 当前归一化状态 |
| `normalization_confidence` | number | 否 | 归一化置信度 |
| `normalization_version` | text | 是 | 归一化规则版本 |
| `normalized_at` | text | 否 | 归一化时间 |
| `alias` | text | 否 | 用户备注 |
| `is_deleted` | integer | 是 | 逻辑删除标记 |
| `created_at` | text | 是 | 创建时间 |
| `updated_at` | text | 是 | 更新时间 |
| `deleted_at` | text | 否 | 删除时间 |

去重策略：

- 服务层使用 `user_id + raw_data.issuer_bank_code + card_code + is_deleted` 做当前弱去重；重复提交返回已有卡，不再抛错。
- MySQL 表只保留查询索引，不再让 `user_cards.card_code` 外键依赖 `cards.code`。

说明：

- 发卡行、国家、地区、卡组织、卡等级、卡种等用户提交字段保存在 `raw_data` 中，列表和详情接口会从 `raw_data` 与 `cards` 目录合成响应字段。
- `user_cards.card_product` 保留用户输入，后续再归一化到统一的 `cards.code`
- 页面展示名称时，优先通过 `card_code` 映射 label；未命中时展示用户输入
- 活动匹配查询使用 `SELECT ... UNION ALL SELECT ...` 派生表传入用户卡 recall keys，不依赖 SQLite-only 的 `WITH ... VALUES` 语法。

## 3. 元数据配置

用户卡相关配置由后端统一提供，前后端共同复用。

接口：

- `GET /api/meta/user-card-options`

返回内容包含：

- `banks`：发卡行配置
- `networks`：卡组织配置
- `products`：卡产品配置
- `card_types`：卡种配置
- `levels_by_network`：按卡组织区分的卡等级配置

返回示例：

```json
{
  "banks": [
    { "code": "cmb_cn", "label": "招商银行" },
    { "code": "hsbc_cn", "label": "汇丰中国" }
  ],
  "networks": [
    { "code": "unionpay", "label": "银联" },
    { "code": "visa", "label": "Visa" },
    { "code": "mastercard", "label": "Mastercard" },
    { "code": "amex", "label": "American Express" }
  ],
  "products": [
    {
      "code": "cmb_classic",
      "label": "招行经典白金信用卡",
      "issuer_bank_code": "cmb_cn",
      "card_network_code": "visa"
    }
  ],
  "card_types": [
    { "code": "credit", "label": "信用卡" },
    { "code": "debit", "label": "借记卡" }
  ],
  "levels_by_network": {
    "unionpay": [
      { "code": "standard", "label": "普卡" },
      { "code": "gold", "label": "金卡" },
      { "code": "platinum", "label": "白金卡" },
      { "code": "diamond", "label": "钻石卡" }
    ],
    "visa": [
      { "code": "classic", "label": "Classic" },
      { "code": "gold", "label": "Gold" },
      { "code": "platinum", "label": "Platinum" },
      { "code": "signature", "label": "Signature" },
      { "code": "infinite", "label": "Infinite" }
    ],
    "mastercard": [
      { "code": "standard", "label": "Standard" },
      { "code": "gold", "label": "Gold" },
      { "code": "platinum", "label": "Platinum" },
      { "code": "world", "label": "World" },
      { "code": "world_elite", "label": "World Elite" }
    ],
    "amex": [
      { "code": "green", "label": "Green" },
      { "code": "gold", "label": "Gold" },
      { "code": "platinum", "label": "Platinum" },
      { "code": "centurion", "label": "Centurion" }
    ]
  }
}
```

前端约定：

- 发卡行编码和卡产品编码当前使用文本输入
- 卡组织、卡等级、卡种仍使用配置渲染
- 接口提交 code
- 列表和详情展示时，再通过同一份配置把 code 转成 label

## 4. HTTP 接口

Base Path：`/api/user/cards`

当前阶段仍显式传 `user_id`，不依赖鉴权上下文。

约定：

- `POST` / `PUT` / `DELETE`：`user_id` 放在请求体
- `GET`：`user_id` 放在 query 参数

### 4.1 新增用户卡

`POST /api/user/cards`

请求体：

```json
{
  "user_id": "user_001",
  "issuer_bank_code": "cmb_cn",
  "country_code": "CN",
  "region_code": "SH",
  "card_network_code": "visa",
  "card_product_code": "cmb_classic",
  "card_level_code": "platinum",
  "card_type_code": "credit",
  "alias": "常用海淘卡"
}
```

校验规则：

- `user_id` 必填，且必须匹配 `[A-Za-z0-9_-]{3,64}`
- `issuer_bank_code` 必填，按字符串处理；会去掉首尾空白，且最长 64 字符
- `card_product_code` 必填，按用户输入文本处理；会去掉首尾空白，且最长 64 字符
- `card_network_code` 若传入，必须是当前配置支持的卡组织
- `card_type_code` 若传入，只能是 `credit` 或 `debit`
- `card_level_code` 若传入，必须属于当前 `card_network_code` 对应的等级集合
- `country_code` 若传入，必须为 2 位大写字母
- `region_code` 若传入，必须为 2 到 8 位大写字母或数字
- `alias` 最长 40 字符

成功返回：

- `201 Created`

返回示例：

```json
{
  "id": 1,
  "user_id": "user_001",
  "issuer_bank_code": "cmb_cn",
  "issuer_bank_label": "招商银行",
  "country_code": "CN",
  "region_code": "SH",
  "card_network_code": "visa",
  "card_network_label": "Visa",
  "card_product_code": "cmb_classic",
  "card_product_label": "招行经典白金信用卡",
  "card_level_code": "platinum",
  "card_level_label": "Platinum",
  "card_type_code": "credit",
  "card_type_label": "信用卡",
  "alias": "常用海淘卡",
  "is_deleted": 0,
  "created_at": "2026-04-02T10:00:00.000+00:00",
  "updated_at": "2026-04-02T10:00:00.000+00:00",
  "deleted_at": null
}
```

失败返回：

- `400 Bad Request`：参数缺失、长度非法、卡组织与等级组合非法
- `409 Conflict`：重复录入同一张卡

### 4.2 编辑用户卡

`PUT /api/user/cards/{card_id}`

请求体：

```json
{
  "user_id": "user_001",
  "card_network_code": "visa",
  "card_level_code": "platinum",
  "alias": "主刷卡"
}
```

规则：

- `user_id` 必填
- 更新后仍必须满足去重规则
- 如果传入 `card_level_code`，则必须同时满足当前或更新后的 `card_network_code` 联动约束
- 非法更新请求不得污染数据库已有记录

### 4.3 查看单张用户卡

`GET /api/user/cards/{card_id}?user_id=user_001`

规则：

- 当前通过 `user_id` 做归属校验
- 卡不存在或不属于该用户时返回 `404`

### 4.4 查看用户卡列表

`GET /api/user/cards?user_id=user_001&page=1&page_size=20`

支持参数：

- `user_id` 必填
- `issuer_bank_code`
- `country_code`
- `region_code`
- `card_type_code`
- `page`
- `page_size`

规则：

- 默认只返回 `is_deleted = 0` 的记录
- 默认按 `updated_at DESC, id DESC` 排序

### 4.5 删除用户卡

`DELETE /api/user/cards/{card_id}`

请求体：

```json
{
  "user_id": "user_001"
}
```

规则：

- 执行逻辑删除
- 写入 `deleted_at`
- 删除后列表中不可见

## 5. 前端交互约定

用户卡前端页面使用统一元数据配置，核心行为如下：

- 发卡行当前使用文本输入，提交值为 `issuer_bank_code`
- 卡组织展示名称，下发与提交的值为 `card_network_code`
- 卡产品当前使用文本输入，提交值为 `card_product_code`
- 卡等级展示名称，下发与提交的值为 `card_level_code`
- 卡组织变化时，卡等级列表按 `levels_by_network[card_network_code]` 动态变化
- 列表页和详情页通过同一份元数据配置把 code 映射为 label

TODO：

- 用户卡录入页后续补“发卡行编码”和“卡产品编码”的输入联想推荐能力
- 联想推荐需要支持按输入关键字筛选、键盘选择和最终落入标准 code

## 6. 验收重点

当前自动化验收已经覆盖：

- 新增、编辑、详情、列表、删除主链路
- 每个关键操作后的数据库状态校验
- 非法参数请求不会写入脏数据
- 越权查看和删除不会修改原记录
- 重复录入返回 `409`
- 删除后允许重新录入
- 列表过滤与分页
- 元数据接口可用
- 前端页面包含发卡行、卡组织、卡产品下拉与联动脚本
- `unionpay + world` 这类非法卡组织/等级组合会被拒绝
