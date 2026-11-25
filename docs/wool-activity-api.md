# 活动模块接口与状态协议

## 1. 目标

这份协议只覆盖第一期活动后台管理能力：

- 活动录入
- 活动查询
- 活动修改
- 活动删除
- 管理员核验有效 / 无效
- 管理员上线 / 下线

设计目标：

- 先把活动主链路做成稳定可测的独立模块
- 业务逻辑通过服务层和仓储接口隔离
- 开发和测试优先使用内存型 SQLite，不依赖正式 MySQL、Redis 或外部接口
- 后续可以平滑替换为 MySQL / Redis / MQ 实现

当前仓储实现：

- `SQLiteActivityRepository`：开发、联调、自动化测试默认使用
- `MySQLActivityRepository`：面向正式环境，可直接映射到 MySQL 8.0 表

## 1.1 协议常量

### 活动类型 `event_type_code`

- `cashback`
- `lottery`
- `points`
- `welcome_bonus`
- `spend_target`
- `travel`
- `shopping`

### 紧迫程度 `urgency_level_code`

- `normal`
- `soon`
- `urgent`
- `flash`

### 卡等级限制 `card_level_requirement`

- `null`：不限卡等级
- `standard`
- `classic`
- `green`
- `gold`
- `platinum`
- `signature`
- `world`
- `diamond`
- `world_elite`
- `infinite`
- `centurion`

### 卡种限制 `card_type_restriction`

- `null`：不限卡种
- `credit`
- `debit`

## 2. 状态机设计

### 2.1 生命周期状态 `lifecycle_status`

| 状态码 | 标识 | 含义 |
| --- | --- | --- |
| `100` | `draft` | 草稿，保留给后续能力 |
| `110` | `pending_review` | 已录入，待管理员核验，这是默认状态 |
| `120` | `ready` | 已核验有效，允许上线 |
| `130` | `online` | 已上线 |
| `140` | `offline` | 已下线 |
| `150` | `invalid` | 已核验为无效活动 |
| `190` | `deleted` | 逻辑删除 |

### 2.2 核验状态 `verification_status`

| 状态码 | 标识 | 含义 |
| --- | --- | --- |
| `10` | `pending` | 待核验，活动录入默认值 |
| `20` | `valid` | 核验通过 |
| `30` | `invalid` | 核验不通过 |

### 2.3 状态流转规则

1. 录入活动后：
   `lifecycle_status = 110`，`verification_status = 10`
2. 管理员核验有效后：
   `lifecycle_status = 120`，`verification_status = 20`
3. 管理员设置上线后：
   `lifecycle_status = 130`
4. 管理员设置下线后：
   `lifecycle_status = 140`
5. 管理员核验无效后：
   `lifecycle_status = 150`，`verification_status = 30`
6. 删除活动后：
   `lifecycle_status = 190`

约束：

- 只有 `verification_status = 20` 的活动允许上线
- `deleted` 活动不允许再次上线或下线

## 3. HTTP 接口协议

Base Path: `/api/admin/activities`

### 3.1 录入活动

`POST /api/admin/activities`

请求体：

```json
{
  "title": "汇丰春季消费返现",
  "summary": "周末消费返现 10%",
  "content": "绑定卡后报名即可参加",
  "source_url": "https://example.com/activity",
  "source_type": "bank_app",
  "source_note": "App 首页 banner",
  "deep_link": "hsbc://promo/2026-spring",
  "landing_page_url": "https://example.com/activity/landing",
  "image_url": "/api/files/12/content?...",
  "image_asset_id": 12,
  "event_type_code": "cashback",
  "issuer_bank_code": "hsbc_cn",
  "issuer_bank_name": "汇丰中国",
  "card_network_code": "visa",
  "card_network_name": "Visa",
  "card_product_code": "hsbc_travel_signature",
  "card_product_name": "Travel Signature",
  "card_level_requirement": "platinum",
  "card_type_restriction": "credit",
  "country_code": "CN",
  "region_code": "SH",
  "reward_detail": "单用户封顶 200 元",
  "participation_condition": "自然月消费满 3000 元",
  "participation_steps": "报名后刷卡三笔",
  "risk_tip": "名额有限",
  "value_score": 5,
  "urgency_level_code": "urgent",
  "tags": "返现,周末,汇丰",
  "start_at": "2026-04-01T00:00:00+08:00",
  "end_at": "2026-04-30T23:59:59+08:00",
  "created_by": "admin_001"
}
```

返回：

- `201 Created`
- 默认 `lifecycle_status = 110`
- 默认 `verification_status = 10`

### 3.2 查询活动详情

`GET /api/admin/activities/{activity_id}`

返回：

- `200 OK`
- 返回活动完整结构化信息和状态字段

### 3.3 用户活动详情

后端接口：

`GET /api/activities/{activity_id}`

页面入口：

`GET /activities/{activity_id}`

说明：

- 用户详情页会展示录入后的活动字段
- `image_url` 用于详情页默认图片展示，返回临时签名地址
- `image_preview_url` 用于新开页预览原图，返回临时签名地址
- `image_download_url` 用于下载原图，返回临时签名地址
- `image_asset_id` 是活动关联的文件资产 ID
- 无论底层是本地存储还是腾讯云 COS，对外都不暴露永久公开地址
- 当 `FILE_STORAGE_BACKEND=cos` 时，后端负责与腾讯云 COS 交互，前端不感知桶名、地域和密钥
- 生产环境建议 COS 桶保持私有，详情页下载和预览统一经业务侧签名 URL 发放

### 3.4 查询活动列表

`GET /api/admin/activities`

支持查询参数：

- `keyword`
- `issuer_bank_code`
- `card_network_code`
- `event_type_code`
- `lifecycle_status`
- `verification_status`
- `created_by`
- `page`
- `page_size`

示例：

`GET /api/admin/activities?issuer_bank_code=hsbc_cn&lifecycle_status=130&page=1&page_size=20`

返回：

```json
{
  "items": [
    {
      "id": 1,
      "title": "汇丰周末返现",
      "lifecycle_status": 130,
      "verification_status": 20
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

### 3.5 修改活动

`PUT /api/admin/activities/{activity_id}`

示例请求体：

```json
{
  "card_network_code": "mastercard"
}
```

说明：

- 当前实现支持部分字段更新
- 不改变核验状态，除非后续业务要求“修改后重新核验”

### 3.6 核验活动

`POST /api/admin/activities/{activity_id}/review`

请求体：

```json
{
  "reviewed_by": "admin_reviewer",
  "review_note": "活动路径验证有效",
  "is_valid": true
}
```

结果：

- `is_valid = true` 时：
  `lifecycle_status = 120`，`verification_status = 20`
- `is_valid = false` 时：
  `lifecycle_status = 150`，`verification_status = 30`

### 3.7 上线活动

`POST /api/admin/activities/{activity_id}/publish`

请求体：

```json
{
  "operator_user_id": "admin_ops"
}
```

规则：

- 仅允许已核验有效的活动上线
- 成功后写入 `published_at`

### 3.8 下线活动

`POST /api/admin/activities/{activity_id}/offline`

请求体：

```json
{
  "operator_user_id": "admin_ops",
  "reason": "活动名额用尽"
}
```

规则：

- 成功后写入 `offline_at`

### 3.9 删除活动

`DELETE /api/admin/activities/{activity_id}`

请求体：

```json
{
  "operator_user_id": "admin_ops",
  "reason": "重复录入"
}
```

规则：

- 采用逻辑删除
- 成功后写入 `deleted_at`

### 3.10 上传活动图片

`POST /api/admin/uploads/images`

请求：

- `multipart/form-data`
- 文件字段名：`file`

返回：

```json
{
  "image_url": "/api/files/12/content?expires=1745123456&disposition=inline&signature=...",
  "image_preview_url": "/api/files/12/content?expires=1745123456&disposition=inline&signature=...",
  "image_download_url": "/api/files/12/content?expires=1745123456&disposition=attachment&signature=...",
  "image_asset_id": 12,
  "content_type": "image/png",
  "size_bytes": 204800,
  "md5_hex": "5d41402abc4b2a76b9719d911017c592"
}
```

说明：

- 当前上传接口已经通过存储接口抽象，底层可切 `local` 或腾讯云 `cos`
- `image_url` / `image_preview_url` / `image_download_url` 都是带签名、带过期时间的临时地址
- 下载验收以原始图片字节大小和 `md5` 一致为准

## 4. 依赖注入方案

当前实现采用三层：

1. `HTTP Handler`
2. `ActivityService`
3. `ActivityRepository`

好处：

- 接口逻辑和存储实现解耦
- 开发时可注入内存 SQLite 仓储
- 测试时可直接读取同一份 DB 做断言
- 生产环境只需要新增 `MySQLActivityRepository`，不需要重写服务层
- 列表查询和详情查询共用同一份领域模型，避免后台列表和详情状态语义不一致

建议后续扩展：

- `NotificationGateway`：推送接口抽象，开发期用 mock，生产期接 Bark / Telegram / Discord
- `CacheGateway`：缓存或 Redis 抽象，开发期用内存 map，生产期切 Redis
- `Clock`：时间源抽象，方便对状态流转和定时任务做确定性测试
