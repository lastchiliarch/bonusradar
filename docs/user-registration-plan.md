# 用户注册与账户管理功能规划

## 1. 目标与范围

面向当前仓库已有的 `FastAPI + Service + Repository + SQLite/MySQL` 结构，补齐用户注册与账户管理能力，覆盖：

- 邮箱注册
- 邮箱验证码发送与校验
- 注册完成前禁止录入用户卡
- 邮箱可作为 push 联系方式
- 用户可修改邮箱
- 用户可主动关闭账户
- 用户可彻底注销账户
- 测试阶段可 mock 验证码存储依赖

本期默认仍先不引入完整登录体系，可先用“已注册用户上下文”或显式 `user_id` 过渡；但数据模型和接口设计需为后续登录态接入预留空间。

## 2. 与现有代码的衔接

当前代码现状：

- `app/http_app.py` 负责协议层校验和路由。
- `app/service.py` 已有 `ActivityService`、`UserCardService`。
- `app/repository.py` 已抽象仓储接口，SQLite 仓储可作为开发和验收测试默认实现。
- 用户卡接口当前依赖显式 `user_id`，尚未接鉴权。

建议新增以下模块：

- `AccountService`
- `AccountRepository`
- `VerificationCodeStore`
- `EmailSender`

这样能把“用户主数据”“验证码缓存”“邮件发送”三个依赖拆开，测试时更容易替换。

## 3. 核心业务规则

### 3.1 注册规则

- 用户用邮箱发起注册。
- 系统生成一次性验证码并发送到邮箱。
- 用户提交验证码完成校验后，账户状态变为 `ACTIVE`。
- 只有 `ACTIVE` 状态用户才能新增、编辑、删除自己的卡。
- 同一个邮箱在同一时刻只能绑定一个有效账户。

### 3.2 邮箱规则

- 邮箱全局唯一，大小写归一化存储。
- 邮箱输入需要同时经过“基础格式校验 + 域名后缀校验 + 主流邮箱 typo 防呆”。
- 用户修改邮箱时，不能直接生效，必须完成新邮箱验证。
- 新邮箱验证成功前，旧邮箱仍作为当前登录/联系邮箱。
- 邮箱既是注册凭证之一，也是 push 联系方式之一。

建议采用“宽进严出”策略：

- 本地部分允许主流邮箱常见字符，但拒绝明显异常格式。
- 域名部分要求满足标准 DNS hostname 规则。
- 顶级域名长度至少 2 位。
- 对主流公共邮箱域名做常见误拼写防呆，例如 `gamil.com`、`hotnail.com`。
- 对明显错误的公共邮箱后缀直接拒绝。
- 对企业自定义域名不做白名单限制，避免误伤正常用户。

### 3.3 账户状态

建议账户状态：

- `PENDING_VERIFICATION`: 已创建待验证，不能录卡，不能接收精准 push。
- `ACTIVE`: 已验证，可正常使用。
- `SUSPENDED`: 风控/后台冻结，不能新增卡，不能接收 push。
- `CLOSED`: 用户主动关闭，视为软注销；不可登录，不可录卡，不再接收 push。
- `DELETED`: 彻底注销完成后的终态。

推荐状态流转：

- 注册创建: `PENDING_VERIFICATION`
- 验证成功: `ACTIVE`
- 用户关闭账户: `ACTIVE -> CLOSED`
- 用户重新激活: `CLOSED -> ACTIVE`，需重新验证邮箱
- 彻底注销: `CLOSED -> DELETED`

### 3.4 验证码规则

- 验证码建议 6 位数字。
- 默认有效期 10 分钟。
- 单邮箱、单场景只保留最近一条有效验证码。
- 验证成功后立即失效，防止重放。
- 连续输错达到阈值后临时锁定，例如 5 次。
- 发送频控：
  - 单邮箱 60 秒内最多 1 次
  - 单小时最多 5 次
  - 单天最多 20 次

### 3.5 账户关闭与彻底注销

- “关闭账户”是软操作：
  - 保留用户数据
  - 停止 push
  - 禁止卡片操作
  - 允许后续重新激活
- “彻底注销”是强操作：
  - 删除或匿名化个人可识别信息
  - 删除 push 联系方式
  - 删除验证码记录
  - 清理用户卡，或做不可逆匿名化
  - 保留必要审计日志

## 4. 数据模型设计

## 4.1 users

建议新增 `users` 主表：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | bigint/integer | 主键 |
| `user_uid` | varchar(64) | 对外用户标识，供现有 `user_cards.user_id` 逐步迁移 |
| `email` | varchar(320) | 当前生效邮箱，唯一，归一化后存储 |
| `email_verified` | tinyint | 当前邮箱是否已验证 |
| `status` | varchar(32) | `PENDING_VERIFICATION` / `ACTIVE` / `SUSPENDED` / `CLOSED` / `DELETED` |
| `push_email_enabled` | tinyint | 是否允许用邮箱接收 push |
| `pending_email` | varchar(320) | 待变更邮箱 |
| `pending_email_verified` | tinyint | 待变更邮箱是否已验证 |
| `closed_at` | datetime/text | 关闭时间 |
| `deleted_at` | datetime/text | 彻底注销时间 |
| `created_at` | datetime/text | 创建时间 |
| `updated_at` | datetime/text | 更新时间 |

约束：

- `email` 唯一
- `user_uid` 唯一

## 4.2 email_verification_codes

如果验证码要长期留痕，可加关系表：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | bigint/integer | 主键 |
| `email` | varchar(320) | 归一化邮箱 |
| `scene` | varchar(32) | `register` / `change_email` / `reactivate` / `close_account` |
| `code_hash` | varchar(255) | 验证码哈希，不存明文 |
| `expires_at` | datetime/text | 过期时间 |
| `consumed_at` | datetime/text | 使用时间 |
| `attempt_count` | integer | 错误次数 |
| `last_sent_at` | datetime/text | 最近发送时间 |
| `created_at` | datetime/text | 创建时间 |

说明：

- 生产环境可同时采用“缓存主存储 + DB 审计表”。
- 若想保持简化，也可只保留缓存型验证码仓储，不落关系表。

## 4.3 account_status_logs

记录账户状态变化：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | bigint/integer | 主键 |
| `user_id` | bigint/integer | 用户主键 |
| `from_status` | varchar(32) | 原状态 |
| `to_status` | varchar(32) | 新状态 |
| `reason_code` | varchar(32) | `register_verified` / `user_closed` / `reactivated` / `user_deleted` |
| `operator_user_id` | varchar(64) | 自助操作时可记本人 |
| `created_at` | datetime/text | 操作时间 |

## 4.4 user_cards 的联动调整

现有 `user_cards` 依赖字符串型 `user_id`。建议分两步：

### 方案 A：低成本过渡

- 保留现有 `user_cards.user_id`
- 约定其值等于 `users.user_uid`
- 新增账户时自动生成 `user_uid`
- 用户卡服务在写操作前调用 `AccountService.assert_card_accessible(user_uid)`

### 方案 B：正式演进

- `user_cards.user_id` 改为 `user_uid` 或 `user_pk`
- 增加外键到 `users`

当前仓库更适合先落方案 A。

## 5. 验证码存储方案

## 5.1 抽象接口

建议单独抽象：

```python
class VerificationCodeStore(ABC):
    def save_code(self, email: str, scene: str, code_hash: str, expires_at: str) -> None: ...
    def get_active_code(self, email: str, scene: str) -> VerificationCodeRecord | None: ...
    def mark_consumed(self, record_id: str, consumed_at: str) -> None: ...
    def increment_attempts(self, record_id: str) -> int: ...
    def delete_codes(self, email: str, scene: str | None = None) -> None: ...
```

## 5.2 生产方案

推荐主方案：

- Redis 作为验证码主存储
- MySQL/SQLite 审计表记录发送与消费日志

原因：

- 验证码天然是短 TTL 数据
- 需要频控和快速失效
- 不希望每次校验都写主业务表

key 设计建议：

- `email_code:{scene}:{normalized_email}`

value 建议包含：

- `code_hash`
- `expires_at`
- `attempt_count`
- `last_sent_at`

## 5.3 测试阶段 mock 方案

这是本次设计必须显式考虑的重点。

建议不要让 `AccountService` 直接依赖 Redis 客户端，而是依赖 `VerificationCodeStore` 接口。测试时可替换成：

- `InMemoryVerificationCodeStore`
- `FakeVerificationCodeStore`

推荐做法：

- 单元测试使用 `InMemoryVerificationCodeStore`
- 集成测试仍走 `create_app(...)`，通过依赖注入传入 fake store
- 需要断言“发了什么验证码”时，`FakeEmailSender` 保存最近一次发送内容

示例依赖图：

```text
AccountService
  -> AccountRepository
  -> VerificationCodeStore
  -> EmailSender
```

这样测试中完全不需要真实 Redis，也不需要真实邮件服务。

## 5.4 邮箱校验规则

这里建议不要只写一个简单正则，而是采用“分层校验”。

### 第一层：归一化

- 去掉首尾空格
- 整体转小写后存储
- 保留用户输入原文仅作为前端展示可选项，不用于唯一性判断

### 第二层：基础格式校验

建议规则：

- 必须且只能包含一个 `@`
- 本地部分长度 1 到 64
- 整体长度不超过 254
- 域名至少包含一个 `.`
- 顶级域名至少 2 位字母
- 不允许连续的 `.`
- 不允许以 `.`、`-` 开头或结尾的域名 label
- 域名 label 仅允许 `[a-z0-9-]`

推荐实现方式：

- 优先使用成熟库做基础解析，例如 Python 的 `email-validator`
- 不建议仅依赖手写正则作为唯一判断

### 第三层：主流后缀与常见 typo 防呆

为防止用户输错邮箱，建议维护一组“主流公共邮箱域名 + 常见误拼写映射”。

主流公共邮箱域名示例：

- `gmail.com`
- `outlook.com`
- `hotmail.com`
- `live.com`
- `icloud.com`
- `yahoo.com`
- `qq.com`
- `163.com`
- `126.com`
- `foxmail.com`

常见 typo 示例：

- `gamil.com` -> 提示是否想输入 `gmail.com`
- `gmial.com` -> 提示是否想输入 `gmail.com`
- `hotnail.com` -> 提示是否想输入 `hotmail.com`
- `outllok.com` -> 提示是否想输入 `outlook.com`
- `icloud.con` -> 提示是否想输入 `icloud.com`
- `qq.con` -> 提示是否想输入 `qq.com`
- `163.con` -> 提示是否想输入 `163.com`

交互建议：

- 若命中“高置信 typo”，后端返回明确错误和建议域名
- 前端可展示“你是不是想填 `gmail.com`”
- 不要静默自动替换，避免改错真实企业域名

### 第四层：可选的 MX / DNS 校验

这一层不建议作为注册阻断条件，只建议作为增强项。

原因：

- 测试环境和内网环境可能无法稳定查 DNS
- 某些企业邮箱配置复杂，容易误伤
- 会让注册接口响应变慢

建议：

- 生产环境可异步做域名可达性检查并打日志
- 不把 DNS 查询作为同步注册必过条件

## 5.5 后端校验函数设计

建议把邮箱校验从 HTTP 层表单模型中抽离成独立函数或组件，避免：

- 注册
- 修改邮箱
- 重新激活
- 关闭账户前二次验证

各自重复实现一套规则。

推荐结构：

```python
@dataclass(slots=True)
class EmailValidationResult:
    normalized_email: str
    domain: str
    suggestion: str | None = None


class EmailValidationError(Exception):
    def __init__(self, code: str, message: str, suggestion: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.suggestion = suggestion


def validate_email_address(raw_email: str) -> EmailValidationResult:
    ...
```

建议执行顺序：

1. 空值和首尾空格处理
2. 归一化
3. 成熟库基础格式校验
4. 域名 label/TLD 补充规则校验
5. typo 域名映射检查
6. 返回 `normalized_email`

建议组件边界：

- `app/email_validation.py`
- `app/service.py` 中的 `AccountService` 调用它
- `app/http_app.py` 只负责把异常转成统一错误响应

### 建议保留的常量

```python
COMMON_EMAIL_DOMAINS = {
    "gmail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "icloud.com",
    "yahoo.com",
    "qq.com",
    "163.com",
    "126.com",
    "foxmail.com",
}

COMMON_EMAIL_DOMAIN_TYPOS = {
    "gamil.com": "gmail.com",
    "gmial.com": "gmail.com",
    "hotnail.com": "hotmail.com",
    "outllok.com": "outlook.com",
    "icloud.con": "icloud.com",
    "qq.con": "qq.com",
    "163.con": "163.com",
}
```

说明：

- 这些常量应集中维护，不要散落在多个请求模型里。
- 误拼写表建议只放“高置信度、误伤率低”的映射。
- 后续如果前端也要复用提示文案，可通过元数据接口暴露 suggestion 文案模板，而不是暴露全部 typo 表。

## 5.6 错误码与错误文案约定

建议邮箱校验错误不要只返回一条字符串，而是统一结构，便于前端做精确提示。

响应结构建议：

```json
{
  "error": {
    "code": "EMAIL_DOMAIN_TYPO",
    "message": "邮箱域名可能有误，你是不是想输入 gmail.com",
    "suggestion": "gmail.com"
  }
}
```

推荐错误码：

| code | 场景 | 建议文案 |
| --- | --- | --- |
| `EMAIL_REQUIRED` | 邮箱为空 | `请输入邮箱地址` |
| `EMAIL_INVALID_FORMAT` | 基础格式错误 | `邮箱格式不正确` |
| `EMAIL_INVALID_DOMAIN` | 域名结构不合法 | `邮箱域名不正确` |
| `EMAIL_DOMAIN_TYPO` | 命中主流域名误拼写 | `邮箱域名可能有误，你是不是想输入 {suggestion}` |
| `EMAIL_ALREADY_REGISTERED` | 邮箱已注册 | `该邮箱已被注册` |
| `EMAIL_PENDING_VERIFICATION` | 已存在待验证账户 | `该邮箱已发送验证码，请先完成验证` |
| `EMAIL_SEND_RATE_LIMITED` | 发码频控 | `验证码发送过于频繁，请稍后再试` |
| `EMAIL_CODE_INVALID` | 验证码错误 | `验证码不正确` |
| `EMAIL_CODE_EXPIRED` | 验证码过期 | `验证码已过期，请重新获取` |
| `EMAIL_CODE_LOCKED` | 输错次数过多 | `验证码已失效，请重新获取` |

设计建议：

- `message` 给用户直接展示
- `code` 给前端做逻辑分支
- `suggestion` 仅在 typo 场景返回
- 不把底层库原始异常直接透出到接口层

## 5.7 HTTP 层处理建议

在现有 `app/http_app.py` 风格下，推荐增加专门的邮箱校验异常转换：

- `EmailValidationError` -> `400 Bad Request`
- 已注册/已占用 -> `409 Conflict`
- 发码频控 -> `429 Too Many Requests`

建议不要把所有错误都压成统一 400，否则前端体验会比较弱。

建议接口返回风格统一：

```json
{
  "error": {
    "code": "EMAIL_INVALID_FORMAT",
    "message": "邮箱格式不正确"
  }
}
```

如果为了兼容当前项目已有错误结构，过渡方案可以是：

```json
{
  "error": "邮箱格式不正确",
  "error_code": "EMAIL_INVALID_FORMAT",
  "suggestion": null
}
```

后续再统一升级。

## 6. 服务与接口规划

## 6.1 Service 层

建议新增 `AccountService`，主要职责：

- 发起注册
- 发送注册验证码
- 校验注册验证码
- 查询账户资料
- 发起修改邮箱
- 确认修改邮箱
- 关闭账户
- 重新激活账户
- 彻底注销账户
- 对外提供 `assert_card_accessible(user_uid)` 供 `UserCardService` 调用

## 6.2 Repository 层

建议在 `app/repository.py` 中新增：

- `AccountRepository`
- 可选 `VerificationAuditRepository`

仓储方法示例：

- `create_pending_user(...)`
- `get_user_by_email(...)`
- `get_user_by_uid(...)`
- `activate_user(...)`
- `set_pending_email(...)`
- `confirm_email_change(...)`
- `update_push_email_enabled(...)`
- `close_user(...)`
- `delete_user(...)`

## 6.3 HTTP 接口

建议新增以下接口：

### 注册

- `POST /api/auth/register/request-code`
  - 入参：`email`
  - 行为：创建或复用待验证账户，发送注册验证码

- `POST /api/auth/register/verify`
  - 入参：`email`, `code`
  - 行为：校验成功后激活账户
  - 返回：`user_uid`, `status`

### 账户资料

- `GET /api/account/profile`
  - 返回当前账户邮箱、状态、push 配置

### 修改邮箱

- `POST /api/account/email/request-change`
  - 入参：`new_email`
  - 行为：发送新邮箱验证码

- `POST /api/account/email/confirm-change`
  - 入参：`new_email`, `code`
  - 行为：验证成功后切换主邮箱

### Push 联系方式

- `PATCH /api/account/push-preferences`
  - 入参：`push_email_enabled`
  - 行为：开启/关闭邮箱 push

### 关闭与注销

- `POST /api/account/close`
  - 可要求再次验证码确认

- `POST /api/account/reactivate/request-code`
- `POST /api/account/reactivate/verify`

- `DELETE /api/account`
  - 要求二次确认，可复用邮箱验证码

## 7. 与用户卡模块的联动

这是最关键的业务闸门。

在 `UserCardService` 的下列方法前增加账户检查：

- `create_user_card`
- `update_user_card`
- `delete_user_card`
- 可选：`list_user_cards`

规则：

- `PENDING_VERIFICATION`: 拒绝新增/编辑/删除，返回 “account is not active”
- `CLOSED`: 拒绝所有写操作
- `DELETED`: 视为不存在
- `ACTIVE`: 允许

实现方式建议：

- `UserCardService` 构造器新增可选依赖 `account_service`
- 写操作前调用 `account_service.assert_card_accessible(user_id)`

这样可以最小代价接入现有代码，不需要先重写全部接口。

## 8. Push 联系方式设计

既然邮箱可以作为 push 联系方式，建议不要把“注册邮箱”和“推送渠道”硬编码成同一个概念。

建议拆成：

- `users.email`: 主邮箱
- `users.push_email_enabled`: 是否允许邮箱推送

后续如果扩展 Bark、Discord，也可以升级为独立表：

- `user_push_channels`

本仓库已有 push 设计文档，后续可让匹配和发送逻辑只选择：

- `status = ACTIVE`
- `email_verified = true`
- `push_email_enabled = true`

的用户。

## 9. 安全与风控建议

- 验证码只存哈希，不存明文。
- 邮箱统一转小写并去首尾空格。
- 邮箱基础校验优先使用成熟库，例如 `email-validator`，避免只靠手写正则。
- 对主流公共邮箱域名增加 typo 提示，但不要自动纠正。
- 验证码校验失败要做次数限制。
- 发码接口必须有节流。
- 删除账户前建议再次验证码确认。
- 邮箱变更成功后，旧邮箱应收到安全通知。
- 所有状态切换保留审计日志。

## 10. 实施顺序建议

建议按 4 个迭代做：

### Phase 1

- 建 `users` 表
- 建 `AccountService`
- 完成注册验证码发送与验证
- 用户卡写操作增加 `ACTIVE` 校验

### Phase 2

- 支持修改邮箱
- 支持邮箱 push 开关
- 增加账户状态日志

### Phase 3

- 支持关闭账户、重新激活
- push 侧过滤非激活用户

### Phase 4

- 支持彻底注销
- 增加匿名化/清理策略
- 完善审计与补偿任务

## 11. 测试策略

建议分三层测试：

### 11.1 单元测试

对象：

- `AccountService`
- `VerificationCodeStore` 的 in-memory fake
- `EmailSender` fake

目标：

- 验证业务规则，不依赖 HTTP，不依赖真实 Redis

### 11.2 仓储测试

对象：

- SQLite `AccountRepository`

目标：

- 校验建表、唯一约束、状态更新、软删/硬删逻辑

### 11.3 HTTP 验收测试

对象：

- `create_app(...)`

目标：

- 验证协议层、状态码、错误消息、注册后卡片准入联动

## 12. 关键 Test Cases

以下用例建议作为最小可上线集合。

### A. 注册验证码发送

1. 新邮箱请求注册验证码成功
   - 前置：邮箱未注册
   - 期望：创建 `PENDING_VERIFICATION` 用户；验证码写入 store；email sender 被调用

2. 邮箱格式非法被拒绝
   - 输入示例：`abc`、`a@b`、`test@.com`
   - 期望：返回 400，不创建用户，不发送验证码

3. 主流邮箱 typo 被拦截并给出建议
   - 输入示例：`foo@gamil.com`
   - 期望：返回错误，例如 “email domain looks invalid, did you mean gmail.com”

4. 企业自定义域名格式正确时允许发码
   - 输入示例：`user@company-example.com`
   - 期望：允许继续，不因不在公共邮箱名单中被拒绝

5. 已存在待验证账户再次请求验证码
   - 前置：同邮箱已有 `PENDING_VERIFICATION`
   - 期望：不重复建用户；旧验证码失效；生成新验证码

6. 已激活邮箱再次请求注册验证码
   - 前置：邮箱已是 `ACTIVE`
   - 期望：返回冲突或幂等提示 “email already registered”

7. 发码频率超限
   - 前置：60 秒内已发送一次
   - 期望：返回 429 或业务错误，不重复发送

### B. 注册验证码校验

8. 正确验证码激活成功
   - 前置：存在未过期验证码
   - 期望：用户状态改为 `ACTIVE`；验证码标记 consumed

9. 验证码错误
   - 期望：attempt_count +1；用户仍为 `PENDING_VERIFICATION`

10. 验证码过期
   - 期望：返回错误；状态不变

11. 验证码重复使用
   - 前置：同验证码已成功验证过
   - 期望：再次提交失败

12. 连续输错超过阈值
   - 期望：该验证码记录锁定或失效

### C. 用户卡准入联动

13. 未验证账户新增卡被拒绝
   - 前置：用户状态 `PENDING_VERIFICATION`
   - 期望：`POST /api/user/cards` 返回 403 或 409

14. 已激活账户新增卡成功
   - 前置：用户状态 `ACTIVE`
   - 期望：沿用现有卡创建成功路径

15. 已关闭账户新增/修改/删除卡均被拒绝
   - 前置：`CLOSED`
   - 期望：所有写操作失败

### D. 修改邮箱

16. 发起修改邮箱成功
   - 前置：当前用户为 `ACTIVE`
   - 期望：`pending_email` 写入；新邮箱收到验证码；旧邮箱不变

17. 修改邮箱验证码正确后切换成功
   - 期望：`email = pending_email`；`pending_email = null`

18. 修改为已被占用邮箱
   - 期望：请求失败

19. 修改邮箱验证失败不污染主邮箱
   - 期望：旧邮箱仍可用

20. 修改邮箱时命中主流邮箱 typo
   - 输入示例：`new_mail@hotnail.com`
   - 期望：返回建议，不写入 `pending_email`

### E. Push 联系方式

21. 默认激活后邮箱 push 开启
   - 或根据产品决定默认关闭；需固定规则并测试

22. 用户关闭邮箱 push
   - 期望：`push_email_enabled = false`

23. 邮箱未验证时不可开启邮箱 push
   - 期望：失败或自动置灰

### F. 关闭账户

24. 用户关闭账户成功
   - 期望：状态 `ACTIVE -> CLOSED`；停止 push；卡片写操作拒绝

25. 已关闭账户重复关闭
   - 期望：幂等返回，不重复污染日志

26. 已关闭账户重新激活
   - 期望：通过验证码验证后回到 `ACTIVE`

### G. 彻底注销

27. 删除账户前要求二次校验
   - 期望：无验证码不能删除

28. 彻底注销成功
   - 期望：用户状态 `DELETED`；邮箱释放或匿名化；push 联系方式移除；验证码清理

29. 注销后访问账户资料
   - 期望：返回不存在或已删除

30. 注销后用户卡不可再访问
   - 期望：列表为空或返回无权限，取决于最终产品定义

### H. Mock 依赖相关

31. `InMemoryVerificationCodeStore` 可替代真实存储跑通注册流程
   - 期望：测试不依赖 Redis

32. `FakeEmailSender` 可断言发送目标邮箱和验证码场景
   - 期望：无需真实邮件服务

33. 当 store 返回空记录时，服务能正确处理
   - 期望：返回 “code not found or expired”

34. 当 store 抛出异常时，HTTP 层返回可控错误
   - 期望：不泄露底层存储实现细节

## 13. 验收口径

功能验收通过的最低标准：

- 用户必须完成邮箱验证后才能录卡
- 邮箱变更必须二次验证
- 邮箱可独立作为 push 联系方式启停
- 关闭账户后功能受限但数据可恢复
- 彻底注销后个人联系信息不可恢复
- 测试环境不依赖真实 Redis/邮件服务也能完整跑通流程
