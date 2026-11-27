# 账号与登录

## 1. 登录方式

**用户名 + 密码**。没有 magic link，没有注册验证码。

| 场景 | 接口 | 说明 |
|---|---|---|
| 注册 | `POST /api/auth/register` `{username, password, email?}` | 注册即激活，同时下发会话 cookie |
| 登录 | `POST /api/auth/login` `{username, password}` | 用户名大小写不敏感 |
| 当前账户 | `GET /api/account/profile` | 会话自省：前端启动时用它判断"我是谁、登录了没有"。不接受 `user_id` |
| 退出 | `POST /api/auth/logout` | 撤销会话并清 cookie |
| 改密码 | `POST /api/account/password` `{current_password, new_password}` | — |

规则：

- 用户名：3-32 位，字母/数字/`_`/`.`/`-`，必须以字母或数字开头；唯一（大小写不敏感）。
- 密码：8-128 位，首尾不能有空格；PBKDF2-SHA256（20 万轮 + 16 字节随机盐）存储。
- 密码错误统一返回 `LOGIN_INVALID`（不区分"用户不存在"和"密码错"），避免用户名枚举。

## 2. 邮箱是可选的

注册时 `email` 可省略。不填的账户可以正常绑卡、看活动，只是**收不到推送**。

绑定既有两种时机：

1. 注册时一起填 → 落库但 `email_verified = 0`，仍不能开推送。
2. 之后在账户页绑定 → 走验证码，验证通过后 `email_verified = 1` 并自动开启 `push_email_enabled`。

```
POST /api/account/email/request-bind   {email}        -> 发验证码，写入 pending_email
POST /api/account/email/confirm-bind   {email, code}  -> 绑定成功，email_verified=1
PATCH /api/account/push-preferences    {push_email_enabled, push_min_value_amount?}
```

`push_email_enabled=1` 的前置条件是 `email` 非空且 `email_verified=1`，否则返回 409。

## 3. 会话

- Cookie：`bonusraders_session`，HttpOnly、SameSite=Lax，30 天有效。
- 服务端只存 token 的 SHA256（`auth_sessions.session_token_hash`），可从 `auth_sessions` 直接吊销。
- 身份只来自会话：所有用户接口一律忽略匿名请求里的 `user_id`，未登录直接 401。
- 会话用户与请求里的 `user_id` 不一致时返回 403 `AUTH_USER_MISMATCH`；系统没有任何角色可以代看他人数据。
- 唯一的"我是谁"接口是 `GET /api/account/profile`，它只读会话，不读 `user_id`。
- 系统没有自助关闭/注销账户的接口：`/api/account/close`、`/api/account/reactivate`、`DELETE /api/account` 都已删除。

## 4. 生命周期

目前**不提供**任何自助账户生命周期接口：

| 已删除 | 说明 |
|---|---|
| `POST /api/account/close` | 关闭账户 |
| `POST /api/account/reactivate` | 重新激活 |
| `DELETE /api/account` | 彻底注销 |

`AccountStatus.CLOSED` / `DELETED` 仍保留在枚举里，仅用于兼容历史数据；服务端没有任何路径会写入这两个状态。

## 5. 相关表

```sql
users(
  id, user_uid, username UNIQUE, password_hash,
  email NULL, email_verified, status,
  push_email_enabled, push_min_value_amount, activity_submission_permission,
  pending_email, pending_email_verified, closed_at, deleted_at, created_at, updated_at
)

auth_sessions(id, session_token_hash UNIQUE, user_uid, session_type, status,
              created_at, expires_at, revoked_at, last_seen_at, ip_address, user_agent)

verification_codes(...)   -- 只服务邮箱绑定，不再用于注册
```

`auth_challenges` 表（magic link 一次性令牌）已删除。
