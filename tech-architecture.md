# 撸毛助手 Demo 版技术架构建议

## 1. 目标

这份文档的目标不是追求“最先进”的架构，而是选出一套：

- 迭代速度快
- 维护成本低
- 对移动端友好
- 页面能做得美观
- 能支撑活动审核、精准推送、后台管理和队列任务

结合你熟悉 Python / Go、但不熟悉前端的情况，我现在更建议采用：

**前端用 Next.js，后端与异步任务用 Python，数据库用 MySQL，队列用 Redis。**

这是当前我最推荐的主方案。

## 2. 最终推荐方案

## 2.1 技术栈总览

### 前端

- `Next.js`
- `TypeScript`
- `Tailwind CSS`
- `shadcn/ui`
- `TanStack Query`
- `React Hook Form`
- `Zod`

### 后端

- `FastAPI`
- `SQLAlchemy 2.0`
- `Pydantic`
- `Alembic`

### 数据与任务

- `MySQL 8.0`
- `Redis`
- `Celery`
- `Celery Beat`

### 推送集成

- `Discord Webhook`
- `Bark HTTP API`
- `Resend` 或 SMTP 邮件服务

### 部署

- 单台云服务器
- `Docker Compose`
- `Caddy` 或 `Nginx`

## 2.2 为什么推荐这套

### 适合当前阶段

- 你现在最重要的是快速验证产品，而不是提前做重架构
- Python 在业务逻辑频繁变化时，改动成本更低

### 适合你的开发体验

- Python 后端开发反馈更快
- 不需要频繁编译，写完就能跑，适合需求快速迭代

### 前端更容易做好看

- `Next.js + Tailwind + shadcn/ui` 很适合快速做出美观、现代、移动端友好的页面
- 对不熟悉前端的人来说，成品质量更有保障

### Push 链路自然

- 活动审核上线
- 匹配计算
- 推送任务生成
- 多渠道异步发送
- 自动下线和重算资格

这些都很适合交给 `Celery + Redis`。

## 3. 关键选型结论

## 3.1 后端框架：选 `FastAPI`，不选 `Django`

### 为什么选 FastAPI

- API 开发快
- 类型提示和数据校验体验好
- 跟前后端分离的网站形态很契合
- 写 webhook、后台接口、推送接口都顺手

### 为什么不把 Django 作为主方案

Django 不是不能做，而是对你当前项目来说不够“轻”：

- 你前端会用 Next.js，Django 模板优势用不上
- ORM、Admin、模板一整套都上，会有点重
- 项目重点是 API、任务、推送，不是传统管理系统

### 什么时候可以考虑 Django

如果你后面强烈希望：

- 用现成 Admin 快速管理后台
- 团队几乎不写前端
- 网站主要是后台工具而不是用户体验导向

那 Django 会更合适。

但不是你当前这版最优先的路线。

## 3.2 异步任务：选 `Celery`，不选 `RQ`

### 为什么选 Celery

- 功能更完整
- 支持定时任务
- 重试、延迟、路由、任务链更成熟
- 更适合你的 push 和审核链路

### 为什么不选 RQ

RQ 更轻，但也更偏简单：

- 如果只是做少量后台任务，它很好
- 但你这里已经有多渠道推送、重试、延迟发送、自动下线、资格重算
- 用 Celery 会更稳一些

### 对你的项目最关键的 Celery 场景

- `activity.match_targets`
- `push.generate_deliveries`
- `push.send_bark`
- `push.send_email`
- `push.send_discord`
- `activity.recompute_user_eligibility`
- `activity.auto_suspend`

## 3.3 前端框架：选 `Next.js`

这部分不变，仍然最推荐 `Next.js`。

原因：

- 页面更容易做得好看
- SEO 更好
- 移动端友好
- 适合活动列表、活动详情、用户中心和管理后台

## 4. 整体架构图

```mermaid
flowchart TD
    A["Web / Mobile Browser"] --> B["Next.js Web"]
    B --> C["FastAPI Service"]
    C --> D["MySQL"]
    C --> E["Redis"]
    E --> F["Celery Queue"]
    F --> G["Celery Worker"]
    G --> D
    G --> H["Discord Webhook"]
    G --> I["Bark API"]
    G --> J["Email Provider"]
    K["Celery Beat"] --> F
```

## 5. 前端详细选型

## 5.1 为什么前端仍然是重点

你不熟前端，所以技术选型必须尽量保证：

- 容易搭
- 不容易做丑
- 移动端适配容易

## 5.2 推荐前端栈

- `Next.js App Router`
- `TypeScript`
- `Tailwind CSS`
- `shadcn/ui`
- `TanStack Query`
- `React Hook Form`
- `Zod`

## 5.3 各组件职责

### `Next.js`

- 页面路由
- SSR / SSG
- 活动页首屏渲染
- 管理后台页面承载

### `Tailwind CSS`

- 快速写响应式样式
- 降低 CSS 维护成本

### `shadcn/ui`

- 提供表单、弹窗、表格、抽屉、筛选等基础组件
- 帮你快速做出比较现代的界面

### `TanStack Query`

- 请求缓存
- 列表刷新
- 后台管理分页和状态更新

### `React Hook Form + Zod`

- 登录注册表单
- 活动录入表单
- 持卡信息和关注条件表单

## 5.4 前端页面设计建议

### 访客端

- 首页
- 活动列表
- 活动详情
- 登录注册

要求：

- 信息清晰
- 时间和状态醒目
- 适合手机扫读

### 用户端

- 我的关注
- 我的持卡
- 我的活动
- 账号设置

要求：

- 表单简单
- 操作路径短
- 手机端输入成本低

### 管理后台

- 活动管理
- 活动审核
- 推送任务
- 用户查看

要求：

- 桌面优先
- 手机端至少可应急查看和简单操作

## 6. 后端详细选型

## 6.1 为什么选 FastAPI

FastAPI 对你这个项目最合适的点有：

- 开发快
- 文档自动生成
- 参数校验体验好
- 非常适合前后端分离

## 6.2 推荐后端栈

- `FastAPI`
- `SQLAlchemy 2.0`
- `Pydantic`
- `Alembic`
- `PyMySQL` 或 `mysqlclient`

## 6.3 为什么不是 Flask

Flask 也能做，但我不优先推荐：

- 需要自己补很多工程化约定
- 大一点后容易风格发散

FastAPI 更适合作为“开箱即用的 API 工程底座”。

## 6.4 ORM 选择建议

建议：

- 以 `SQLAlchemy 2.0` 为主
- 简单 CRUD 用 ORM
- 匹配计算和复杂筛选用原生 SQL

原因：

- ORM 适合后台和管理类接口
- 精准匹配这块你已经有较强的 SQL 需求，不建议全靠 ORM 拼接

## 6.5 数据校验

建议：

- API 输入输出都走 `Pydantic`

这样好处是：

- 字段定义清晰
- 前后端联调更顺
- 后续文档更统一

## 6.6 数据库迁移

建议：

- 用 `Alembic`

不要手工维护所有 SQL 变更。

`mysql-demo-push-schema.sql` 更适合作为初版建模参考和初始化脚本。

## 7. 鉴权与权限设计

## 7.1 鉴权方式

Demo 阶段建议先用：

- 邮箱 + 密码登录
- HttpOnly Cookie Session

不建议一开始就做：

- JWT 全家桶
- OAuth 多平台登录

原因：

- 你现在是网站，不是开放 API 平台
- Session 更适合用户中心和管理后台
- 风险更低，维护更轻

## 7.2 权限模型

建议先做两类角色：

- `user`
- `admin`

后续如果需要，再拆：

- `operator`
- `reviewer`

## 8. 异步任务与 Push 架构

## 8.1 推荐任务体系

使用：

- `Celery Worker`
- `Celery Beat`
- `Redis Broker`

## 8.2 推荐任务列表

- `activity.publish`
- `activity.match_targets`
- `push.generate_deliveries`
- `push.send_bark`
- `push.send_email`
- `push.send_discord`
- `activity.recompute_user_eligibility`
- `activity.auto_suspend`

## 8.3 任务流程建议

### 活动审核通过后

1. 管理员审核活动
2. API 更新活动状态为 `published`
3. 投递 `activity.match_targets`
4. 计算 `activity_target_users`
5. 判断是否超过精准阈值
6. 创建 `push_jobs`
7. 投递发送任务

### 用户删卡后

1. API 更新 `user_cards`
2. 投递 `activity.recompute_user_eligibility`
3. 刷新 `user_match_profiles`
4. 标记相关 `activity_target_users` 失效
5. 取消未发送的 `push_deliveries`

### 定时任务

由 `Celery Beat` 负责：

- 检查即将结束的活动
- 自动把自然过期活动切到 `expired`
- 定时清理失效 delivery
- 扫描需要重试的发送任务

## 9. 推送服务选型

## 9.1 Discord

建议：

- `Discord Webhook`

原因：

- 实现简单
- 适合频道广播

## 9.2 Bark

建议：

- Worker 直接调用 Bark API

原因：

- 简单直接
- 适合 1v1 实时推送

## 9.3 Email

建议优先：

- `Resend`

备选：

- SMTP

我的建议是先不要自建邮件发送能力。

## 10. 数据层与缓存

## 10.1 数据库

- `MySQL 8.0`

## 10.2 缓存与 Broker

- `Redis`

作用：

- Celery broker
- Celery result backend
- 限流键
- 简单缓存

## 10.3 文件存储

若需要活动截图、附件：

- 腾讯云 COS
- 阿里云 OSS
- Cloudflare R2

不要把图片直接塞数据库。

## 11. 部署建议

Demo 阶段建议尽量简单。

## 11.1 推荐部署方式

- 单机部署
- Docker Compose

容器建议：

- `web`：Next.js
- `api`：FastAPI
- `worker`：Celery Worker
- `beat`：Celery Beat
- `mysql`
- `redis`
- `caddy`

## 11.2 为什么不建议一开始拆微服务

- 团队规模和阶段不需要
- 运维复杂度会明显升高
- 当前重点是验证产品闭环

## 11.3 服务器建议

初期可用：

- 2C4G
- 或 4C8G

先跑起来，后面再拆。

## 12. 仓库结构建议

建议用单仓库。

```text
cardwool/
  apps/
    web/              # Next.js 前端
    api/              # FastAPI
    worker/           # Celery tasks
  docs/
    demo.md
    demo-pages-flow.md
    demo-push-architecture.md
    demo-push-schema.md
    tech-architecture.md
  deploy/
    docker-compose.yml
    Caddyfile
  sql/
    mysql-demo-push-schema.sql
```

## 13. 为什么这是当前最优解

这套组合：

**Next.js + FastAPI + MySQL + Redis + Celery**

我认为最适合你现在的原因是：

- 你写业务会更快
- 页面更容易做得好看
- 移动端适配压力低
- Push 任务链路能自然落地
- 后期也不会太难维护

## 14. 下一步建议

如果你认可这套技术选型，接下来最值得继续做的是：

1. 输出项目初始化目录结构和模块边界
2. 设计 API 清单
3. 直接开始搭第一版脚手架
