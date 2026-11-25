# Bonusraders

当前仓库已落地 Bonusraders 第一版活动服务骨架，特点：

- 基于 FastAPI 提供 HTTP 服务与协议层校验
- 仓储接口可注入，开发期默认用内存 SQLite
- 已补充 MySQL 仓储实现，便于上线切正式库
- 已内置后台管理前端页面和用户活动详情页
- 内置可重复执行的验收测试

## 安装依赖

```bash
.venv/bin/pip install -r requirements.txt
```

## 启动服务

```bash
.venv/bin/python -m app.main serve --host 127.0.0.1 --port 8000 --db :memory:
```

应用启动时会自动读取项目根目录下的 `.env` 文件。

`app.main` 当前使用子命令式 CLI，服务启动命令必须带 `serve`。如果省略 `serve`，`argparse` 会把 `--host` 后面的值误判为子命令，从而出现 `invalid choice: '127.0.0.1'` 这类错误。

## 数据库配置

当前主入口默认使用 SQLite 仓储，`--db` 参数传给 SQLite：

- `--db :memory:`：内存数据库，进程退出后数据丢失，只适合本地临时开发和测试。
- `--db local.db`：文件型 SQLite，数据会持久化到本地文件，适合单机演示、灰度验证或早期小规模部署。

例如启动一个本地持久化实例：

```bash
.venv/bin/python -m app.main serve --host 127.0.0.1 --port 8000 --db local.db
```

仓库内已经有 MySQL 仓储和 schema 草案，但当前 `app.main` 还没有提供通过环境变量直接切换 MySQL 的生产入口。因此现在不能只改 `.env` 就无缝切到正式 MySQL；如果要上正式多实例环境，需要先补齐 MySQL repository wiring、连接配置、迁移/初始化流程和生产部署说明。

验证码存储已经独立支持切换，默认跟随 SQLite 主库：

```env
VERIFICATION_CODE_STORE=sqlite
```

如果正式环境希望先把验证码放到 MySQL，可以配置：

```env
VERIFICATION_CODE_STORE=mysql
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_DATABASE=bonusradar
MYSQL_USER=bonusradar_app
MYSQL_PASSWORD=replace_with_secret
MYSQL_CHARSET=utf8mb4
```

验证码表会自动 `CREATE TABLE IF NOT EXISTS verification_codes`。也可以在本地测试中显式使用内存版本：

```env
VERIFICATION_CODE_STORE=memory
```

推荐做法：

```bash
cp .env.example .env
```

然后编辑 `.env`。

邮件发送默认使用 `fake` provider，不会真的外发邮件。

如需切到 Resend：

```env
EMAIL_PROVIDER=resend
RESEND_API_KEY=re_xxx
APP_BASE_URL=https://mail.bonusradars.com
EMAIL_FROM="Bonusraders <no-reply@mail.bonusradars.com>"
RESEND_WEBHOOK_SECRET=whsec_xxx
```

如需切到腾讯云 SES API：

```env
EMAIL_PROVIDER=tencentcloud
TENCENTCLOUD_SECRET_ID=AKID_xxx
TENCENTCLOUD_SECRET_KEY=xxx
TENCENTCLOUD_SES_REGION=ap-guangzhou
APP_BASE_URL=https://mail.bonusradars.com
EMAIL_FROM="Bonusraders <no-reply@mail.bonusradars.com>"
EMAIL_REPLY_TO=help@your-domain.com
TENCENTCLOUD_SES_VERIFICATION_TEMPLATE_ID=100001
TENCENTCLOUD_SES_MAGIC_LINK_TEMPLATE_ID=100002
TENCENTCLOUD_SES_ACTIVITY_TEMPLATE_ID=100003
```

说明：

- 腾讯云邮件发送接口默认仅支持模板发信，所以三个 `TENCENTCLOUD_SES_*_TEMPLATE_ID` 建议都配置
- 如果你的账号已经开通过“非模板内容”能力，也可以额外配置 `TENCENTCLOUD_SES_ALLOW_SIMPLE_EMAIL=true`，让活动通知等场景直接发送纯文本内容
- `TENCENTCLOUD_SES_REGION` 当前仅支持 `ap-guangzhou` 或 `ap-hongkong`
- `EMAIL_PROVIDER` 也兼容 `ses` / `tencent_cloud_ses`

再启动服务：

```bash
.venv/bin/python -m app.main serve --host 127.0.0.1 --port 8000 --db :memory:
```

当前邮件层通过 `EmailSender` 接口抽象，默认支持：

- `EMAIL_PROVIDER=fake`
- `EMAIL_PROVIDER=resend`
- `EMAIL_PROVIDER=tencentcloud`

后续可继续扩展为 `postmark`、`ses` 等 provider，而不需要改业务服务层。

文件存储层也通过接口抽象，默认支持：

- `FILE_STORAGE_BACKEND=local`
- `FILE_STORAGE_BACKEND=cos`

其中腾讯云 COS 使用的 PyPI 包名是 `cos-python-sdk-v5`，代码导入名是 `qcloud_cos`，这是腾讯云官方 SDK 的标准用法。

本地开发推荐配置：

```env
FILE_STORAGE_BACKEND=local
LOCAL_FILE_STORAGE_ROOT=./storage
FILE_URL_SIGNING_SECRET=replace_with_a_long_random_string
FILE_URL_TTL_SECONDS=900
```

切换到腾讯云 COS 时：

```env
FILE_STORAGE_BACKEND=cos
FILE_URL_SIGNING_SECRET=replace_with_a_long_random_string
FILE_URL_TTL_SECONDS=900
COS_BUCKET_NAME=example-1250000000
COS_REGION=ap-shanghai
COS_SECRET_ID=AKID_xxx
COS_SECRET_KEY=xxx
COS_PREFIX=bonusradar
```

活动图片的访问策略：

- 上传后会生成文件资产记录
- 活动详情接口返回的是临时签名 `image_url` / `image_preview_url` / `image_download_url`
- 详情页预览和下载都走临时地址，不暴露永久公开地址
- 下载验收标准为原始字节大小和 `md5` 一致

活动截图智能预填通过 OpenAI-compatible Chat Completions 协议接入，不绑定具体模型服务商。未配置接口或模型时，系统会自动退回本地启发式解析。

```env
ACTIVITY_PARSE_PROVIDER=your_provider
ACTIVITY_PARSE_API_KEY=your_provider_api_key
ACTIVITY_PARSE_BASE_URL=https://your-provider.example.com/v1
ACTIVITY_PARSE_MODEL=your_vision_model
ACTIVITY_PARSE_PROXY=http://your-proxy-host:port
```

兼容变量：

- `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`
- `OPENAI_API_KEY` / `OPENAI_BASE_URL`

`ACTIVITY_PARSE_PROVIDER` 支持 `gemini` 和 `openai_compatible`。优先级为 `ACTIVITY_PARSE_*` > `LLM_*` > legacy `OPENAI_*`。其中接口地址、模型名和代理都必须通过环境变量显式配置，避免业务代码绑定到某个具体模型服务或网络出口。

## 腾讯云 COS 部署清单

推荐按下面顺序切换到腾讯云 COS：

1. 安装依赖

```bash
.venv/bin/pip install -r requirements.txt
```

2. 创建或确认 COS 桶

- 建议单独使用活动图片桶，避免和其他业务文件混放
- 建议桶保持私有读写，不要开启匿名公共读
- 建议提前确认所属地域，例如 `ap-shanghai`
- 建议规划对象前缀，例如 `bonusradar/activity-images/`

3. 准备服务端环境变量

```env
FILE_STORAGE_BACKEND=cos
FILE_URL_SIGNING_SECRET=replace_with_a_long_random_string
FILE_URL_TTL_SECONDS=900
COS_BUCKET_NAME=example-1250000000
COS_REGION=ap-shanghai
COS_SECRET_ID=AKID_xxx
COS_SECRET_KEY=xxx
COS_PREFIX=bonusradar/activity-images
```

说明：

- `FILE_URL_SIGNING_SECRET` 用于签发本站临时下载链接，不要和其他系统共用
- `FILE_URL_TTL_SECONDS` 是业务侧签名链接有效期，建议生产环境先用 `300` 到 `1800` 秒
- `COS_PREFIX` 只用于对象 key 归类，可为空，但线上建议配置

4. 配置桶权限

- 桶权限建议保持私有
- 不需要给前端浏览器直连 COS 的永久公开地址
- 应用服务端持有 `COS_SECRET_ID` / `COS_SECRET_KEY`，由后端上传和读取
- 如果使用子账号，建议只授予目标桶的最小必要权限，至少覆盖对象上传和对象读取

5. 启动服务并验证

```bash
.venv/bin/python -m app.main serve --host 127.0.0.1 --port 8000 --db local.db
```

6. 走一遍验收链路

- 在后台或投稿页上传一张图片
- 创建并上线活动
- 打开活动详情页，点击“下载活动图片”
- 校验下载后的文件大小与原图一致
- 校验下载后的文件 `md5` 与原图一致

建议直接运行自动化验证：

```bash
.venv/bin/python -m unittest tests.test_activity_draft_parser_flow tests.test_wool_activity_flow
```

排障建议：

- 如果启动时报 `qcloud_cos is required`，通常是依赖未安装
- 如果启动时报 `COS_BUCKET_NAME/COS_REGION/COS_SECRET_ID/COS_SECRET_KEY must be configured`，说明环境变量未配齐
- 如果上传成功但下载失败，优先检查 `FILE_URL_SIGNING_SECRET` 是否在所有应用实例上一致
- 如果 COS 上传报权限错误，优先检查桶地域是否正确、子账号策略是否只放行了错误资源

Resend webhook 回调地址：

- `POST /api/webhooks/resend`

如需完整接入说明，参考：

- [docs/resend-integration-guide.md](/Users/siconghuang/src/bonusradar/docs/resend-integration-guide.md)
- [docs/observability-plan.md](/Users/siconghuang/src/bonusradar/docs/observability-plan.md)
- [docs/auth-magic-link-plan.md](/Users/siconghuang/src/bonusradar/docs/auth-magic-link-plan.md)

启动后访问：

- 后台管理台：`http://127.0.0.1:8000/`
- 用户详情页：`http://127.0.0.1:8000/activities/{id}`

## 运行验收测试

```bash
./scripts/run_acceptance_tests.sh
```

如果只想验证图片上传与签名下载链路，可以运行：

```bash
.venv/bin/python -m unittest tests.test_activity_draft_parser_flow tests.test_wool_activity_flow
```

## 核心文档

- `docs/wool-activity-api.md`
- `docs/wool-activity-schema.sql`
- `docs/user-card-api.md`
- `docs/user-registration-plan.md`
- `docs/auth-magic-link-plan.md`

## TODO

- 用户卡录入页的发卡行编码、卡产品编码当前按字符串保存并限制长度，后续补输入联想推荐与标准码归一化能力
- 接入 OpenTelemetry trace 能力，并将 HTTP 请求、外部邮件调用、后续异步任务统一纳入可观测链路
- 为注册/改邮箱/注销邮件补充 Resend webhook 接收、投递状态落库与失败排查能力
- 为邮件发送接入结构化日志与 `X-Request-Id` 请求追踪
