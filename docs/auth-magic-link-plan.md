# 用户鉴权方案设计（Magic Link Only）

## 1. 目标

面向当前仓库已有的：

- `FastAPI`
- `Service + Repository`
- SQLite / MySQL 风格持久层
- 服务端静态页面

设计一套可渐进接入的用户鉴权方案，满足：

- 用户通过邮箱 `Magic Link` 完成注册或登录
- 登录成功后建立服务端 session
- 同一个用户允许多端、多浏览器同时在线
- 管理员页面与普通用户页面分离鉴权
- 普通用户不能访问其他用户的卡片、邮箱、账户信息
- 保证高可测试性，尽量复用现有成熟业务组件
- 兼容当前测试方式，避免一次性重写所有验收测试

本方案当前明确采用：

- `Magic Link Only`
- 不提供手输邮箱验证码主流程
- `session -> user_id` 映射放在 HTTP/鉴权层
- 业务 service 继续使用 `user_id`

## 2. 为什么采用这套方案

结合当前代码现状：

- [app/service.py](/Users/siconghuang/src/bonusradar/app/service.py) 已经沉淀了账户、用户卡、活动的核心业务逻辑
- [app/http_app.py](/Users/siconghuang/src/bonusradar/app/http_app.py) 已承担协议层解析和路由
- 当前用户接口大量依赖显式 `user_id`
- 前端是静态页面 + 后端接口联调，不是独立 SPA + API 网关体系

所以最合适的方案不是“推翻现有 service 改成 token 驱动”，而是：

1. 新增一层 `Auth / Session` 中间层
2. 在 HTTP 层把 session 解析成 `current_user_id`
3. 最终继续调用现有 service

这样可以最大化复用已经成熟的业务组件，同时保留后续演进空间。

## 3. 整体设计概览

整体关系如下：

```mermaid
flowchart TD
    A["用户输入邮箱"] --> B["创建 auth_challenge"]
    B --> C["发送 Magic Link 邮件"]
    C --> D["用户点击邮件链接"]
    D --> E["后端校验 token"]
    E --> F["创建 auth_session"]
    F --> G["Set-Cookie: bonusraders_session"]
    G --> H["后续请求自动携带 session"]
    H --> I["HTTP 层解析 session -> user_id"]
    I --> J["现有 AccountService / UserCardService / ActivityService"]
```

核心结论：

- `challenge` 是一次性的认证挑战
- `Magic Link` 是 challenge 的投递方式
- `session` 是 challenge 成功消费后的持续登录态
- `service` 不直接依赖 session，而是继续依赖 `user_id`

## 4. 核心概念

## 4.1 Challenge

`challenge` 表示一条待完成的认证任务。

在本方案中，challenge 的用途是：

- 为某个邮箱创建一次性认证机会
- 通过邮件中的 Magic Link 被消费
- 成功消费后立即失效

当前版本不保留手输验证码，所以 challenge 不需要 `code` 字段。

## 4.2 Magic Link

Magic Link 是邮件里的链接，承载 challenge 的消费凭证。

推荐对外形式：

```text
/auth/email-link/consume?token=<random_token>
```

这里的 `token`：

- 不是 session
- 不是长期凭证
- 是 challenge 的一次性验证凭证

## 4.3 Session

session 是用户完成认证后的持续登录态。

推荐使用：

- `HttpOnly Cookie`
- 服务端 session 存储

用户点击 Magic Link 成功后：

1. 后端校验 challenge
2. 创建一条 `auth_session`
3. 返回 `Set-Cookie`
4. 后续请求通过 cookie 恢复当前用户身份

## 5. 数据模型设计

## 5.1 auth_challenges

建议新增表：`auth_challenges`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | bigint/integer | 主键 |
| `email` | varchar(320) | 归一化邮箱 |
| `user_uid` | varchar(64) / null | 关联用户，对首次注册可为空 |
| `intent` | varchar(32) | `auth` / `change_email` / `reactivate` / `delete_account` |
| `token_hash` | varchar(255) | Magic Link token 的哈希值 |
| `redirect_to` | varchar(1024) / null | 登录成功后的跳转路径 |
| `email_send_log_id` | bigint/integer / null | 关联邮件发送记录，可选 |
| `expires_at` | datetime/text | 过期时间 |
| `consumed_at` | datetime/text / null | 消费时间 |
| `created_at` | datetime/text | 创建时间 |

推荐索引：

- `UNIQUE(token_hash)`
- `INDEX(email, intent, created_at)`
- `INDEX(expires_at)`

说明：

- 当前版本对外不暴露 `challenge_id`
- 外部只暴露 `token`
- 后端通过 `token_hash` 唯一索引查找 challenge

## 5.2 auth_sessions

建议新增表：`auth_sessions`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | bigint/integer | 主键 |
| `session_token_hash` | varchar(255) | session token 哈希值 |
| `user_uid` | varchar(64) | 当前登录用户 |
| `session_type` | varchar(16) | `user` / `admin` |
| `status` | varchar(16) | `active` / `revoked` / `expired` |
| `created_at` | datetime/text | 创建时间 |
| `expires_at` | datetime/text | 过期时间 |
| `revoked_at` | datetime/text / null | 吊销时间 |
| `last_seen_at` | datetime/text / null | 最近使用时间 |
| `ip_address` | varchar(64) / null | 可选 |
| `user_agent` | varchar(512) / null | 可选 |

推荐索引：

- `UNIQUE(session_token_hash)`
- `INDEX(user_uid, session_type, status)`
- `INDEX(expires_at)`

## 5.3 users 复用

继续复用现有 `users` 表：

- `user_uid`
- `email`
- `status`
- `email_verified`

当前不需要改变其主语义。

Magic Link 成功消费后的账户处理规则：

- 邮箱不存在：创建新用户并直接进入 `ACTIVE`
- 邮箱已存在且状态允许：恢复用户并创建 session
- 邮箱存在但状态不允许：返回状态错误

## 6. session 和 user_id 的映射

这是整个方案的关键点。

### 6.1 映射关系

```text
cookie token
  -> auth_sessions.session_token_hash
  -> user_uid
  -> request.state.current_user_id
```

### 6.2 原则

- session 只负责认证“当前请求是谁”
- 业务 service 继续处理 `user_id`
- 不让 service 直接接触 cookie、token、浏览器概念

### 6.3 当前推荐实现

在 [app/http_app.py](/Users/siconghuang/src/bonusradar/app/http_app.py) 中新增：

- session 解析中间件
- 当前用户解析 helper

请求进入时：

1. 从 cookie 中读取 session token
2. hash 后查 `auth_sessions`
3. 查到则写入：
   - `request.state.current_user_id`
   - `request.state.current_session_type`
4. 未查到则保持匿名请求

业务接口调用 service 前：

- 从 request state 取最终 `user_id`
- 再传给现有 service

## 7. 对现有业务层的复用方式

本方案强调尽量复用已有成熟组件。

### 7.1 继续复用

- [app/service.py](/Users/siconghuang/src/bonusradar/app/service.py)
  - `AccountService`
  - `UserCardService`
  - `ActivityService`
- [app/repository.py](/Users/siconghuang/src/bonusradar/app/repository.py)
- [app/sqlite_repository.py](/Users/siconghuang/src/bonusradar/app/sqlite_repository.py)

### 7.2 新增但不侵入核心业务的组件

建议新增：

- `app/auth_support.py`
- `app/auth_service.py`

职责如下：

#### `auth_support.py`

- 生成 Magic Link token
- 生成 session token
- hash token
- 计算过期时间
- 统一 cookie 配置

#### `auth_service.py`

- 创建 challenge
- 消费 challenge
- 创建 session
- 解析 session
- 吊销 session

这样现有账户与用户卡 service 不需要大改。

## 8. Magic Link 流程设计

## 8.1 发起认证

建议新增接口：

- `POST /api/auth/email-link/request`

请求体：

```json
{
  "email": "user@example.com",
  "redirect_to": "/activities/123"
}
```

后端逻辑：

1. 归一化邮箱
2. 判断是否已有用户
3. 创建 challenge
4. 发送邮件
5. 返回通用成功响应

响应建议：

```json
{
  "ok": true,
  "message": "magic link sent"
}
```

## 8.2 消费 Magic Link

建议新增页面/接口入口：

- `GET /auth/email-link/consume?token=...`

后端逻辑：

1. hash token
2. 用 `token_hash` 查询 `auth_challenges`
3. 校验：
   - challenge 存在
   - 未过期
   - 未消费
4. 若邮箱未注册：
   - 创建新用户
   - 默认标记邮箱已验证
   - 状态直接置为 `ACTIVE`
5. 若邮箱已注册：
   - 校验账户状态
6. 创建用户 session
7. 标记 challenge 已消费
8. 写 cookie
9. 跳转到：
   - `redirect_to`
   - 或默认 `/account`

## 8.3 注册与登录的关系

本方案建议合并注册与登录入口。

统一规则：

- 邮箱不存在：自动注册并登录
- 邮箱存在：直接登录

这样可以简化产品交互，减少用户对“注册”和“登录”两个概念的切换负担。

## 9. Session 设计

## 9.1 Cookie 建议

普通用户：

- Cookie 名：`bonusraders_session`

管理员：

- Cookie 名：`bonusraders_admin_session`

属性建议：

- `HttpOnly`
- `Secure`（生产环境）
- `SameSite=Lax`
- `Path=/`

## 9.2 多端策略

本方案支持：

- 同一用户多个 session 并存
- 多设备、多浏览器同时在线

这符合当前主流登录产品行为。

举例：

- iPhone Safari 登录一个 session
- Mac Chrome 登录一个 session
- Windows Edge 再登录一个 session

三个 session 可以同时有效。

## 9.3 Session 生命周期

建议：

- 默认有效期：30 天
- 用户主动登出：撤销当前 session
- 后台风控或安全操作：可撤销全部 session

## 10. 普通用户权限边界

普通用户必须只能访问自己的资源。

核心规则：

- 不能看别人的邮箱
- 不能看别人的账户状态
- 不能看别人的用户卡
- 不能修改别人的通知设置

### 10.1 用户接口的处理方式

建议在 HTTP 层增加统一解析函数：

```python
resolve_request_user_id(request, explicit_user_id=None, required=True)
```

规则：

1. 如果有有效 session，优先用 session 中的 `user_uid`
2. 如果 session 和显式 `user_id` 同时存在，必须一致
3. 如果测试模式允许显式 user_id，则兼容旧请求
4. 如果 required 且最终没有 user_id，则返回未认证错误

### 10.2 当前需逐步接入的接口

- `GET /api/account/profile`
- `POST /api/account/email/request-change`
- `POST /api/account/email/confirm-change`
- `PATCH /api/account/push-preferences`
- `POST /api/account/close`
- `POST /api/account/reactivate/request-code`
- `POST /api/account/reactivate/verify`
- `POST /api/account/delete/request-code`
- `DELETE /api/account`
- `GET /api/user/cards`
- `GET /api/user/cards/{card_id}`
- `POST /api/user/cards`
- `PUT /api/user/cards/{card_id}`
- `DELETE /api/user/cards/{card_id}`

注意：

- 这些接口的 service 层不必重写
- 仅在 HTTP 层先把 session 转换成最终 `user_id`

## 11. 管理员鉴权设计

管理员与普通用户必须完全分离。

建议：

- 单独的管理员用户体系
- 单独的 admin session
- `/admin/*` 页面与 `/api/admin/*` 接口强制要求 admin session

推荐方式：

- `auth_sessions.session_type = admin`
- 普通用户 session 不能访问后台页面

建议新增接口：

- `POST /api/admin/auth/login`
- `POST /api/admin/auth/logout`
- `GET /api/admin/auth/me`

## 12. 活动信息分层访问

结合当前 demo 需求，活动信息建议分层：

### 公开可见

- 标题
- 摘要
- 标签
- 活动时间
- 发卡行/卡组织基础信息
- 图片

### 登录且激活后可见

- 参与条件
- 参与步骤
- 风险提示
- 深链/具体操作路径
- 更完整的内容

这能让“默认不强制登录，但详情页敏感路径需要登录”的产品策略真正落在后端权限上，而不是只靠前端遮罩。

### 12.1 当前落地的字段边界

当前实现以 `GET /api/activities/{activity_id}` 为准，并通过 `has_full_access` 明确告知前端当前拿到的是“公开版”还是“完整版”。

#### 未登录，或已登录但账户不是 `active`

返回公开字段：

- `id`
- `title`
- `summary`
- `image_url`
- `tags`
- `start_at`
- `end_at`
- `event_type_code`
- `event_type_label`
- `issuer_bank_code`
- `issuer_bank_name`
- `card_network_code`
- `card_network_name`
- `urgency_level_code`
- `urgency_level_label`
- `lifecycle_status`
- `lifecycle_status_label`
- `verification_status`
- `verification_status_label`
- `created_at`
- `updated_at`
- `has_full_access=false`

同时以下敏感字段会被裁剪为 `null`：

- `content`
- `source_url`
- `source_type`
- `source_note`
- `deep_link`
- `landing_page_url`
- `reward_detail`
- `participation_condition`
- `participation_steps`
- `risk_tip`
- `card_product_code`
- `card_product_name`
- `card_level_requirement`
- `card_type_restriction`

并且前端展示用的：

- `card_level_requirement_label`
- `card_type_restriction_label`

会统一返回为 `登录后查看`，避免游客误以为已经拿到了完整适用范围。

#### 已登录且账户状态为 `active`

返回完整活动详情：

- 包含公开字段
- 包含所有敏感字段
- `has_full_access=true`

当前判断逻辑为：

1. HTTP 层先从 `bonusraders_session` 恢复 `current_account`
2. 仅当 `current_account.status == active` 时返回完整详情
3. 其他情况统一回退到公开版响应

### 12.2 前端协作约定

活动详情页不应自行拼装权限规则，而应直接依赖接口响应：

- `has_full_access=true`：展示完整内容
- `has_full_access=false`：展示公开内容，并对敏感区域显示“登录后查看”

这样可以保证：

- 权限边界由后端统一控制
- 前端不会因为本地缓存或页面状态判断错误而泄露字段
- 后续如果增加更多分层字段，只需要调整接口契约

## 13. 可测试性设计

这是本方案的重点。

## 13.1 保持现有测试可继续运行

为避免一次性推翻现有验收测试，建议加入环境开关：

- `AUTH_ALLOW_EXPLICIT_USER_ID=true|false`

建议默认：

- 开发/测试：`true`
- 生产：`false`

这样：

- 现有测试仍可显式传 `user_id`
- 新鉴权能力可以逐步接入

## 13.2 测试分层

### 第一层：现有业务测试

继续保留：

- [tests/test_account_flow.py](/Users/siconghuang/src/bonusradar/tests/test_account_flow.py)
- [tests/test_user_card_flow.py](/Users/siconghuang/src/bonusradar/tests/test_user_card_flow.py)

这些测试可以继续依赖显式 `user_id`。

### 第二层：Magic Link 测试

建议新增：

- `tests/test_auth_magic_link_flow.py`

覆盖：

- 请求 Magic Link 成功
- challenge 正常创建
- challenge 过期
- challenge 重复消费失败
- 消费成功后创建 session
- 新用户自动注册
- 老用户自动登录

### 第三层：权限测试

建议新增：

- `tests/test_auth_permissions.py`

覆盖：

- session 用户访问自己资源成功
- session 用户访问他人资源返回 `403`
- session 与显式 `user_id` 不一致返回 `403`
- 无 session 且生产模式禁用显式 user_id 返回 `401`
- 普通用户访问 admin 接口返回 `401/403`

## 13.3 测试辅助能力

建议增加测试 helper：

- `create_test_session(user_uid) -> cookie`
- `create_test_magic_link(email) -> raw_token`

这样 session 测试不需要每次都完整走一遍邮件链路。

## 14. 推荐新增的仓储接口

在 [app/repository.py](/Users/siconghuang/src/bonusradar/app/repository.py) 建议新增：

```python
create_auth_challenge(...)
get_auth_challenge_by_token_hash(...)
consume_auth_challenge(...)
delete_expired_auth_challenges(...)

create_auth_session(...)
get_auth_session_by_token_hash(...)
touch_auth_session(...)
revoke_auth_session(...)
revoke_auth_sessions_by_user(...)
```

SQLite 实现在 [app/sqlite_repository.py](/Users/siconghuang/src/bonusradar/app/sqlite_repository.py) 中落地。

## 15. 推荐新增的 HTTP 接口

### 用户侧

- `POST /api/auth/email-link/request`
- `GET /auth/email-link/consume`
- `GET /api/auth/me`
- `POST /api/auth/logout`

### 管理员侧

- `POST /api/admin/auth/login`
- `POST /api/admin/auth/logout`
- `GET /api/admin/auth/me`

## 16. 迁移顺序建议

### Phase 1：Session 底座

- 新增 `auth_challenges`
- 新增 `auth_sessions`
- 实现 `AuthService`
- 实现 `GET /auth/email-link/consume`
- 实现 `GET /api/auth/me`
- 实现 `POST /api/auth/logout`

### Phase 2：普通用户资源权限

- 在 HTTP 层接入 `resolve_request_user_id`
- 账户接口使用 session user_id
- 用户卡接口使用 session user_id
- 保留测试环境显式 `user_id` 旁路

### Phase 3：管理员鉴权

- admin 登录
- `/admin/*` 页面与 `/api/admin/*` 接口全部加鉴权

### Phase 4：活动详情字段分层

- 公开字段与登录后字段分层返回
- 前端详情页根据登录态显示完整内容

### Phase 5：生产环境收口

- 生产关闭 `AUTH_ALLOW_EXPLICIT_USER_ID`
- 普通用户接口不再接受前端裸传 `user_id`

## 17. 与未来演进的兼容性

虽然当前采用 `Magic Link Only`，但本方案仍为未来预留空间：

- 可继续扩展更多 `intent`
- 可扩展不同 session 策略
- 如未来确实要补 OTP，可在 challenge 模型上继续演进，而不需要推翻 session 架构

当前不建议为了“未来可能的 OTP”提前把当前版本做复杂。

## 18. 最终结论

当前最适合 Bonusraders 的鉴权方案是：

- 用户认证方式：`Magic Link Only`
- 登录态：服务端 session + `HttpOnly Cookie`
- session 映射：HTTP 层解析为 `user_id`
- 业务层：继续复用现有 `AccountService / UserCardService`
- 测试策略：测试环境允许显式 `user_id` 旁路
- 管理员：独立 admin session
- 活动详情：公开信息可见，敏感路径登录后可见

这套方案能在不破坏现有成熟业务层的前提下，把“邮箱登录/注册、资源权限、管理员隔离、可测试性”统一到一套可落地的结构里。
