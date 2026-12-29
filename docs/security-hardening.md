# 安全加固与升级说明

本版本集中修复了安全审查中的 P0/P1 级问题，升级前请阅读以下变更。

## 升级步骤

1. 备份数据库与 media。**升级后请检查 `.env` / `config.ini` 的 `ALLOWED_HOSTS`（默认仅 localhost）；如使用域名/IP 访问请显式配置，否则会 400。**
2. 拉取新版本后执行迁移：`python manage.py migrate`（新增权限缓存版本、分片上传归属、文档/分享口令哈希迁移）。
   历史明文访问密码/分享口令会在迁移中自动转为 PBKDF2 哈希。
   **迁移 `0068` 会删除 v2 实验表（`isp_documents`、`isp_attachments` 等）；如曾启用实验 v2 API 并需保留数据，请先备份。**
3. **重建搜索索引**：Whoosh 使用 `python manage.py rebuild_index --noinput`；Elasticsearch 使用 `python manage.py rebuild_search_index`（会按新 mapping 重建）。
   新的索引包含 `is_public/owner_id/doc_id/status` 字段，旧索引无法用于权限过滤。
   若使用 Elasticsearch，需删除旧索引后由新代码重新创建（旧 mapping 的 `ik_*` 分词器已改为可配置：
   默认使用内置 `standard`，只有安装 IK 插件后才在 `config.ini` 中设置 `use_ik = true`）。
4. 如使用 WebHook：请确保运行了 Celery Worker（全栈 Compose 已包含）。
   WebHook 改为 Celery 异步投递，失败重试 1/5/15 分钟；轻量单容器没有 Redis/Celery 时事件无法入队（仅记录日志）。
5. 重建/重启容器：安装状态以数据库为准；首次安装令牌会自动生成到 `data/.setup_token` 并打印在启动日志。

## 行为变更（需要管理员知晓）

- **第三方登录不再按邮箱/用户名自动关联本地账号**：仅使用 `provider + provider_uid` 的既有绑定。
  旧版本通过邮箱自动关联的账号，用户需先登录原账号，再在个人中心绑定对应 IdP；否则会创建一个新用户。
  这是为了避免同名 LDAP/IdP 用户接管本地超级管理员账号。
- **附件预览仅上传者本人或超管可访问**。当前 Attachment 未关联文档，无法按文档权限授权他人预览；
  如共享文档内嵌附件需要跨用户预览，请后续补充文档-附件关联模型。
- **访问密码开始真正生效**：公开文档设置访问密码后，未经授权用户会看到密码验证页；创建者/管理员/编辑权限者免验证。
  修改或清空密码会使已解锁会话失效。API 不再返回密码明文/哈希，仅返回 `has_access_password`。
- **分享链接**：token 改为随机生成、同一文档重新分享会使旧链接失效；私密分享口令哈希存储，验证状态改放服务端 session，
  不再把口令写入 cookie；验证接口限制每 IP 5 次/5 分钟。
- **评论/划词评论/点赞/子文档数量/表格列宽/标签图谱** 均要求对文档至少有查看权限；表格列宽写入要求编辑权限。
  文档标签关系图只基于当前用户可见文档生成。
- **安装向导**：已存在超管或已安装标记时永久拒绝；禁止修改已有超级管理员或提权同名用户；支持一次性安装令牌。
- **WebHook**：默认拒绝私网/环回/链路本地地址（SSRF 防护），每次投递前重新解析校验、禁止重定向；
  只有配置创建者对该文档有访问权限时才会收到事件，不再全站广播；投递不再在请求线程 sleep 重试。
- **URL 图片抓取**：改为同样拒绝内网地址、禁止重定向、带超时和 20MB 上限。
- **分片上传**：需要登录且仅本人可操作；限制大小（跟随后台附件大小设置）、后缀白名单、分片大小/数量；
  完成后校验实际大小、文件头类型与 ZIP 炸弹。
- **旧 Token API**：新 Token 使用 CSPRNG（64 位十六进制）；支持 `Authorization: Token <token>` / `X-API-Token` 头，
  查询参数 `?token=` 仍兼容但有泄露风险，请尽快改用请求头。`/api/oauth0/` 校验时间戳双向偏差、randstr 一次性使用、
  redirecturl 仅允许站内相对路径。
- **分享链接路由**：分享页为 `/shared-links/create/?token=<token>`，验证页为 `/shared-links/verify/?surl=<token>`。
  旧文档里生成的 `.../<token>/` 链接已修正为查询参数形式。
- **审计日志**：所有成功的 POST/PUT/PATCH/DELETE 请求会自动写入 AuditLog（用户、IP、方法、路径、状态码），
  视图也可继续通过 `request._audit_log` 写入更详细的信息。
- **文档/分片上传** 的 `SEARCH_INDEX_ASYNC`：默认同步更新索引（无 Redis 也能工作）；全栈 Compose 使用 Celery 任务。
- **v2/FastAPI 架构清理（优化）**：主站 `Doc` 为唯一数据主线。已移除 FastAPI 独立服务、v2 Django REST API
  及 `IspDocument/IspAttachment` 等全部实验模型与对应数据表（迁移 `0068`，会删除 `isp_*` 实验表）；
  仅保留 `IspOAuthBinding`（移入 `models.py`，表 `isp_oauth_bindings` 不变）供第三方登录使用。
  Compose 不再包含 fastapi 服务，`requirements.txt` 也移除了 FastAPI/SQLAlchemy/JWT 等不再使用的依赖。
- **Attachment 关联文档（优化）**：`Attachment.doc` 与分片上传 `ChunkedUpload.doc` 新增关联；编辑器上传自动带 `doc_id`。
  附件预览权限 = 上传者本人/超管，或对所属文档有查看权限；历史附件（doc 为空）仍仅上传者/超管可见。
- **WebHook 轻量模式（优化）**：Celery/Redis 不可用时自动降级为后台线程投递（同样按 1/5/15 分钟重试），
  不再依赖全栈模式；请求线程始终不做 HTTP 投递。
- **HTTP 安全配置（优化）**：默认 `ALLOWED_HOSTS=localhost,127.0.0.1`；`ISDOC_HTTPS=true` 一键开启
  SSL 跳转/HSTS/安全 Cookie/代理 SSL 头；新增安全响应头（X-Content-Type-Options、Referrer-Policy、
  Permissions-Policy、CSP，可用 `ISDOC_CSP=off` 关闭）；新增同源校验中间件为 CSRF 豁免的 Cookie 会话写请求兜底。
- **静态资源瘦身（优化）**：删除未引用的 11MB 思源宋体字体、未使用的 highlight.js ES/全语言包与多余主题、
  重复 clipboard/highlightjs 备份，`frontend/static` 约 91MB → 68MB。
- **前端构建流水线**：新增 npm + esbuild 构建（`npm run build:frontend`），自研 JS/CSS 压缩 + 内容哈希 +
  `frontend/static/dist/manifest.json`；模板通过 `{% built_static %}` 读取（未构建时自动回退原路径）；
  Docker 增加 Node 前端构建阶段，CI 增加 npm 构建步骤。详见 `docs/frontend-build.md`。
- **CSP nonce**：每次请求生成随机 nonce 并注入响应头，全部 `<script>` 标签（118 个）携带
  `nonce="{{ csp_nonce }}"`；`script-src` 已移除 `'unsafe-inline'`，内联事件处理器由
  `script-src-attr 'unsafe-inline'` 单独兼容（后续可继续把 254 处内联事件外链化后移除）。
  另修复 Django 5.x `STORAGES` 静态资源预压缩配置。详见 `docs/frontend-build.md`。
- **代码质量（优化）**：后端裸 `except:` 全部替换为 `except Exception:`；N+1 关键路径（文档首页可见性查询、
  文档页标签 join）已优化。

## 新增环境变量

| 变量 / 配置 | 默认 | 说明 |
|---|---|---|
| `ISDOC_SETUP_TOKEN` / `[site] setup_token` | 空 | 非空时安装向导必须携带 `?token=` 或 `X-Setup-Token`。Docker entrypoint 未设置时自动生成到 `data/.setup_token`，并在终端日志打印安装令牌与安装地址，用户在安装页手动填入；轻量 Compose 与全栈模式默认均自动生成。`off` 表示显式关闭（仅本机/可信内网，会打印安全警告） |
| `ISDOC_ALLOW_PRIVATE_OUTBOUND` | false | 设为 true 才允许 WebHook / URL 图片抓取访问内网地址（仅在可信内网集成时开启） |
| `ISDOC_SEARCH_INDEX_ASYNC` / `[search] index_async` | false | true 时索引更新交给 Celery；未配置 Redis/Celery 时保持同步 |
| `[search.elasticsearch] use_ik` | false | true 需要 ES 已安装 IK 插件；默认 standard 分词器可直接建索引 |
| `ALLOWED_HOSTS` / `[site] allowed_hosts` | `localhost,127.0.0.1` | 必须包含实际访问域名/IP；生产不要使用 `*` |
| `ISDOC_HTTPS` / `[site] https` | false | true 时开启 SSL 跳转、HSTS、Secure Cookie、代理 SSL 头 |
| `ISDOC_COOKIE_SECURE` | false | 单独强制 Session/CSRF Secure Cookie |
| `ISDOC_HSTS_SECONDS` / `ISDOC_HSTS_PRELOAD` / `ISDOC_SSL_REDIRECT` | 31536000 / false / true | HSTS 与跳转细项（仅 ISDOC_HTTPS=true 生效） |
| `ISDOC_CSP` | 内置宽松策略 | 设为 `off` 关闭 CSP；也可填自定义策略 |

## 建议的安全部署设置

- 使用 HTTPS 反向代理，并设置 `ISDOC_HTTPS=true`；建议在代理层也开启 HSTS、强制 HTTPS。
- `ALLOWED_HOSTS` 设置为实际域名/IP（默认只允许 localhost）；不要使用 `*`。
- 更新 `SECRET_KEY`（足够长随机串），不要在不同环境复用。
- 生产使用全栈 Compose（Redis + Celery + PostgreSQL + ES），并限制数据库/Redis/ES 端口仅内网访问。
- 定期运行 `python manage.py check --deploy` 复核安全配置。

## 已知限制（后续可继续优化）

- 前端自研 JS/CSS 已走 npm + esbuild 构建与内容哈希；第三方库仍以 vendored 静态文件提供。
  CSP 已对内联 `<script>` 强制 nonce，但模板中的 `onclick`/`onchange` 等内联事件仍通过
  `script-src-attr 'unsafe-inline'` 兼容，后续可外链化后收紧；`style-src` 仍允许内联样式。
- 仍有部分 `csrf_exempt` 接口（会话写请求已由同源校验中间件兜底）；建议后续统一改为 Token/CSRF 头并移除豁免。
- 文档树祖先链等剩余 N+1、全文搜索主链路仍可进一步优化。
- Python 侧最低版本为 3.10（代码使用 `str | None` 语法），请在部署环境使用 3.10+。
