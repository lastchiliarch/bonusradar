# Resend 接入指引

## 1. 当前已完成的能力

当前仓库已经接入：

- `ResendEmailSender`
- `EmailSender` 抽象，可切换 provider
- `POST /api/webhooks/resend` webhook 接口
- webhook 签名校验
- webhook 原始事件落库
- 重复 webhook 幂等处理

对应代码位置：

- [app/account_support.py](/Users/siconghuang/src/bonusradar/app/account_support.py)
- [app/service.py](/Users/siconghuang/src/bonusradar/app/service.py)
- [app/http_app.py](/Users/siconghuang/src/bonusradar/app/http_app.py)
- [app/sqlite_repository.py](/Users/siconghuang/src/bonusradar/app/sqlite_repository.py)

## 2. 你需要提供的信息

要让正式 Resend 链路可用，你需要准备这些信息：

### 必填

1. `RESEND_API_KEY`
   - 从 Resend 控制台生成的 API Key
   - 用于发送邮件

2. `EMAIL_FROM`
   - 发件人地址
   - 示例：`Bonusraders <no-reply@your-domain.com>`
   - 必须使用你在 Resend 中已验证的域名

3. `RESEND_WEBHOOK_SECRET`
   - Webhook 的 signing secret
   - 用于校验 Resend webhook 请求签名
   - 格式通常是 `whsec_...`

4. Webhook 公网地址
   - 例如：`https://your-domain.com/api/webhooks/resend`
   - 必须是 Resend 可以回调到的 HTTPS 地址

### 推荐提供

5. 正式发送域名
   - 例如：`your-domain.com`
   - 需要在 Resend 中完成 domain verification

6. 本地联调用公网隧道
   - 例如 `ngrok` 或 `cloudflared`
   - 用于本地调试 webhook

## 3. 你需要在 Resend 控制台做的事

## 3.1 验证发信域名

在 Resend Dashboard 中：

1. 创建 Domain
2. 添加 DNS 记录
3. 等待验证通过
4. 确认你要使用的 `EMAIL_FROM` 地址属于这个域名

## 3.2 创建 Webhook

在 Resend Dashboard 中新增一个 webhook，目标地址填：

```text
https://your-domain.com/api/webhooks/resend
```

建议勾选这些事件：

- `email.sent`
- `email.delivered`
- `email.delivery_delayed`
- `email.bounced`
- `email.failed`
- `email.complained`
- `email.suppressed`

原因：

- `email.sent`：说明 API 请求成功并进入投递流程
- `email.delivered`：说明投递到对方邮件服务器成功
- `email.failed`：说明发送请求阶段失败
- `email.bounced`：说明被目标服务器永久拒绝
- `email.delivery_delayed`：说明临时投递问题
- `email.complained`：说明被用户标记为垃圾邮件
- `email.suppressed`：说明该地址被 Resend 抑制

创建完成后，记录 webhook secret，并填到：

```bash
export RESEND_WEBHOOK_SECRET=whsec_xxx
```

## 4. 服务端环境变量

正式环境至少需要：

```bash
export EMAIL_PROVIDER=resend
export RESEND_API_KEY=re_xxx
export EMAIL_FROM="Bonusraders <no-reply@your-domain.com>"
export RESEND_WEBHOOK_SECRET=whsec_xxx
```

然后启动：

```bash
.venv/bin/python -m app.main serve --host 127.0.0.1 --port 8000 --db local.db
```

## 5. 本地联调建议

如果你要本地调 webhook，推荐流程：

1. 本地启动服务
2. 用 `ngrok http 8000` 或 `cloudflared tunnel` 暴露本地端口
3. 把隧道生成的 HTTPS 地址填入 Resend webhook
4. 用真实测试邮箱触发注册验证码
5. 观察：
   - 服务端结构化日志
   - `resend_webhook_events` 表
   - Resend 控制台事件面板

## 6. 当前 webhook 的行为

当前 `POST /api/webhooks/resend` 会做这些事：

1. 读取原始 body
2. 校验 `svix-id` / `svix-timestamp` / `svix-signature`
3. 解析事件 payload
4. 将 webhook 事件写入 `resend_webhook_events`
5. 以 `svix_id` 做幂等去重

返回：

- 首次收到：`{"received": true, "duplicate": false}`
- 重复回放：`{"received": true, "duplicate": true}`

## 7. 当前落库内容

SQLite 表：

- `resend_webhook_events`

字段：

- `svix_id`
- `svix_timestamp`
- `event_type`
- `resend_email_id`
- `payload`
- `received_at`

这足够支持第一阶段排查：

- webhook 到没到
- 到了什么事件
- 是否重复回放
- 对应哪个 Resend email id

## 8. 建议你现在提供给我的信息

如果你要我继续推进到“可真实联调”的状态，请把这些信息给我：

1. 你准备用的发信域名
   - 示例：`mail.your-domain.com` 或 `your-domain.com`

2. 你计划使用的发件地址
   - 示例：`Bonusraders <no-reply@your-domain.com>`

3. 你希望的部署环境
   - 本地开发
   - 测试环境
   - 正式环境

4. 你的公网回调地址
   - 如果还没有，我可以先按本地隧道方案给你准备

5. 你是否希望我下一步继续补：
   - webhook 事件到业务状态映射
   - 邮件发送记录表
   - Resend message id 与业务动作关联
   - OpenTelemetry trace 接入点

## 9. 推荐的下一步

我建议按这个顺序继续：

1. 先拿到 `RESEND_API_KEY`
2. 先验证发信域名和 `EMAIL_FROM`
3. 配置 `RESEND_WEBHOOK_SECRET`
4. 跑一次真实验证码发送
5. 确认 webhook 能回到 `/api/webhooks/resend`
6. 再补“邮件发送记录表”和“业务状态映射”
