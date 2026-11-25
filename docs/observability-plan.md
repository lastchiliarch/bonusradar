# 日志与 Trace 技术方案

## 1. 当前现状

基于当前代码检查，现状非常明确：

- 代码里没有使用 Python `logging` 模块输出应用日志
- 没有自定义请求中间件记录请求开始、结束、耗时、异常
- 没有 `trace_id` / `request_id` / `correlation_id`
- 没有按请求把 service、repository、外部邮件调用串起来
- 当前运行时主要只会看到 Uvicorn 默认日志

这意味着：

- 现在只能依赖 Uvicorn 的 access log 看“某个请求来了”
- 但无法用同一个 ID 把“请求入口 -> 业务处理 -> 数据库 -> 外部邮件调用”串起来
- 也没有可视化 trace 能力

结论：

- 当前有“基础接入日志”，但几乎没有“应用可排查日志”
- 当前没有“一条请求可视化 trace 追踪”

## 2. 目标

日志和追踪的目标不是“全都打很多日志”，而是让后期排查问题时能快速回答：

- 这次注册请求是谁发起的
- 请求有没有命中邮箱 typo/频控/验证码错误
- 有没有调用 Resend
- Resend 调用是否成功，失败码是什么
- 这条请求总耗时多少
- 同一个请求在 service/repository/email sender 里发生了什么

## 3. 设计原则

- 先做“单服务内可追踪”，再做“分布式 trace”
- 先保证结构化日志，再接 trace 平台
- 日志必须默认脱敏，不能泄露验证码、完整邮箱、API Key
- 业务日志和 access log 使用同一组 `request_id`
- 未来兼容 OpenTelemetry，但第一阶段不强依赖完整 OTEL 日志体系

## 4. 推荐总体方案

推荐分两层：

### 第一层：立刻落地

- 标准库 `logging`
- JSON 结构化日志
- FastAPI 中间件生成 `request_id`
- 每次请求返回 `X-Request-Id`
- 业务代码显式打关键事件日志
- 外部调用日志统一记录 provider、目标、结果、耗时

### 第二层：正式可视化 tracing

- OpenTelemetry for Python + FastAPI
- OTLP exporter
- 后端可接 Jaeger / Tempo / Grafana Cloud / Sentry Performance

当前项目最适合：

- 先做第一层并立即上线
- 第二层作为 Phase 2 接入

原因：

- OpenTelemetry Python 的 traces 和 metrics 是稳定的，但 logs 在官方文档里仍处于 development 状态
- 所以不建议现在就把“所有日志采集”强依赖在 OTel logs 上
- 更稳的方式是：日志走 Python logging，trace 走 OTel

参考：

- [OpenTelemetry Python 状态页](https://opentelemetry.io/docs/languages/python/)
- [OpenTelemetry Python instrumentation](https://opentelemetry.io/docs/languages/python/instrumentation/)
- [FastAPI instrumentation 包](https://pypi.org/project/opentelemetry-instrumentation-fastapi/)
- [Uvicorn logging settings](https://www.uvicorn.org/settings/)

## 5. Phase 1 方案：结构化日志 + Request ID

## 5.1 请求 ID 设计

每个请求进入应用时：

- 优先读取上游传入的 `X-Request-Id`
- 如果没有，则在服务端生成一个 UUID
- 写入：
  - `request.state.request_id`
  - `contextvars`
  - 响应头 `X-Request-Id`

这样后续日志都能自动带上同一个 `request_id`。

## 5.2 日志格式

建议统一输出 JSON Lines，一行一条，字段固定。

推荐字段：

| 字段 | 说明 |
| --- | --- |
| `ts` | UTC 时间 |
| `level` | 日志级别 |
| `event` | 事件名 |
| `message` | 人类可读消息 |
| `request_id` | 请求 ID |
| `trace_id` | 预留给 OTel |
| `span_id` | 预留给 OTel |
| `path` | 请求路径 |
| `method` | HTTP 方法 |
| `status_code` | 响应码 |
| `duration_ms` | 请求耗时 |
| `user_id` | 业务用户 ID，可选 |
| `email_masked` | 脱敏邮箱 |
| `provider` | 外部服务供应商，例如 resend |
| `error_code` | 业务错误码 |
| `exception` | 异常类名 |

示例：

```json
{
  "ts": "2026-04-03T07:10:00.123Z",
  "level": "INFO",
  "event": "account.register.requested",
  "message": "register verification code requested",
  "request_id": "req_2a5b0f",
  "path": "/api/auth/register/request-code",
  "method": "POST",
  "status_code": 200,
  "duration_ms": 38,
  "email_masked": "u***@example.com"
}
```

## 5.3 日志级别约定

- `INFO`
  - 请求开始/结束
  - 注册发码成功
  - 验证码校验成功
  - 邮箱变更成功
  - 账户关闭/恢复/注销成功
  - 外部邮件发送成功

- `WARNING`
  - typo 域名拦截
  - 发码频控
  - 验证码错误
  - 验证码锁定
  - 非激活账户尝试加卡
  - Resend 4xx

- `ERROR`
  - 未捕获异常
  - Resend 5xx
  - 数据库异常
  - 状态机出现不一致

## 5.4 脱敏规则

必须默认脱敏：

- 邮箱：`user@example.com` -> `u***@example.com`
- 验证码：绝不进日志
- `RESEND_API_KEY`：绝不进日志
- 请求体不做整包打印

建议只打印白名单字段，不打印原始 body。

## 5.5 关键事件日志清单

### 请求级

- `http.request.started`
- `http.request.completed`
- `http.request.failed`

### 账户域

- `account.register.requested`
- `account.register.verified`
- `account.email.change_requested`
- `account.email.change_confirmed`
- `account.push_preference.updated`
- `account.closed`
- `account.reactivated`
- `account.deleted`

### 验证码域

- `verification.code.generated`
- `verification.code.rate_limited`
- `verification.code.invalid`
- `verification.code.expired`
- `verification.code.locked`
- `verification.code.consumed`

### 邮件域

- `email.send.started`
- `email.send.succeeded`
- `email.send.failed`
- `email.webhook.received`
- `email.webhook.delivered`
- `email.webhook.bounced`

## 6. Phase 1 实现建议

建议新增：

- `app/logging_config.py`
- `app/request_context.py`

### `request_context.py`

职责：

- 维护 `contextvars`
- 提供 `get_request_id()`
- 提供 `get_trace_context()`

### `logging_config.py`

职责：

- 初始化根 logger
- 注入 JSON formatter
- 自动把 `request_id`、`trace_id`、`span_id` 填进日志

推荐方式：

- 使用 Python 标准库 `logging`
- 自定义 `logging.Formatter`
- 不急着引入 `structlog`

原因：

- 当前仓库轻量
- 用标准库最稳
- 后续要接 OTel/Sentry 也不会冲突

## 7. 请求中间件方案

建议在 `create_app(...)` 里增加一个最外层中间件：

职责：

- 生成或读取 `request_id`
- 记录开始时间
- 在请求完成时打结束日志
- 把 `request_id` 写回响应头
- 捕获未处理异常并记录 `ERROR` 级别日志

推荐中间件记录的结束日志字段：

- `request_id`
- `method`
- `path`
- `status_code`
- `duration_ms`
- `client_ip`

## 8. Resend 接入日志方案

既然我们已经开始接正式邮件，Resend 是第一优先级。

`ResendEmailSender` 建议补这些日志：

- 调用前
  - `event=email.send.started`
  - `provider=resend`
  - `scene`
  - `email_masked`

- 调用成功
  - `event=email.send.succeeded`
  - `provider=resend`
  - `status_code`
  - `duration_ms`
  - 可选 `resend_message_id`

- 调用失败
  - `event=email.send.failed`
  - `provider=resend`
  - `status_code`
  - `duration_ms`
  - `exception`

注意：

- 不记录完整请求 body
- 不记录验证码明文

## 9. 一条请求能否可视化追踪

### 当前答案

不能。

原因：

- 现在没有 trace_id/span_id
- 也没有 trace backend
- 请求内部没有 span 结构

### Phase 1 之后

可以做到“日志维度可追踪”：

- 通过 `request_id` 可以把一条请求的所有日志串起来
- 但这还不是标准 distributed tracing

### Phase 2 之后

可以做到“可视化 trace”：

- 每个请求有 `trace_id`
- 每个操作有 `span`
- 在 Jaeger / Tempo / Sentry 中可视化查看整条链路

## 10. Phase 2 方案：OpenTelemetry Trace

推荐方案：

- `opentelemetry-sdk`
- `opentelemetry-exporter-otlp`
- `opentelemetry-instrumentation-fastapi`
- `opentelemetry-instrumentation-httpx`
- 可选 `opentelemetry-instrumentation-sqlite3` 或数据库层手工 span

用途：

- 自动采集 HTTP 请求 span
- 自动采集对 Resend 的 HTTP 调用 span
- 可把 trace 发送到 OTLP backend

推荐后端选择：

- 本地/自建：Jaeger 或 Grafana Tempo
- SaaS：Sentry Performance / Grafana Cloud

对于当前阶段，我更建议：

- 如果你想快速落地：`OTel + Jaeger`
- 如果你也想接错误监控：`Sentry`

## 11. 推荐演进路径

### Phase 1

- 结构化 JSON 日志
- Request ID 中间件
- 响应头回传 `X-Request-Id`
- 账户/验证码/邮件关键事件日志

### Phase 2

- OTel FastAPI instrumentation
- OTel httpx instrumentation
- 导出到 Jaeger / Tempo / Sentry
- 日志中补 `trace_id` / `span_id`

### Phase 3

- Resend webhook 事件入库
- 邮件投递状态看板
- 异步任务链路也加入 trace

## 12. 验收标准

这个方案落地后，至少要满足：

1. 每个 HTTP 响应都带 `X-Request-Id`
2. 每条请求至少有开始和结束两条日志
3. 每次发验证码和发邮件都有独立事件日志
4. 业务异常日志能带上 `request_id`
5. 排查某个注册失败问题时，可以用 `request_id` 串出完整链路
6. 后续接 OTel 后，可以在 trace 平台上看到请求和外部邮件调用 span

## 13. 当前建议结论

就当前项目阶段，我建议：

- 先不要直接上“全量 OTel logs”
- 先做 `request_id + JSON logging`
- 同时预留 `trace_id/span_id` 字段
- 下一步再接 OTel traces

这是最稳、投入产出比最高的一条路。

## 14. 项目 Todo

- `TODO`: 接入 OpenTelemetry trace，覆盖 FastAPI 请求入口、`httpx -> Resend` 外部调用，以及后续 webhook/异步任务链路
- `TODO`: 在接入 OTel 前，先落地 `request_id + JSON logging + X-Request-Id`，作为排障最小闭环
