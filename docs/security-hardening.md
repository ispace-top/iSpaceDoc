# 安全加固与升级说明

本版本集中修复了安全审查中的 P0/P1 级问题，升级前请阅读以下变更。

## 升级步骤

1. 备份数据库与 media。
2. 拉取新版本后执行迁移：`python manage.py migrate`（新增权限缓存版本、分片上传归属、文档/分享口令哈希迁移）。
   历史明文访问密码/分享口令会在迁移中自动转为 PBKDF2 哈希。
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

## 新增环境变量

| 变量 / 配置 | 默认 | 说明 |
|---|---|---|
| `ISDOC_SETUP_TOKEN` / `[site] setup_token` | 空 | 非空时安装向导必须携带 `?token=` 或 `X-Setup-Token`。Docker entrypoint 未设置时自动生成到 `data/.setup_token` 并打印 URL |
| `ISDOC_ALLOW_PRIVATE_OUTBOUND` | false | 设为 true 才允许 WebHook / URL 图片抓取访问内网地址（仅在可信内网集成时开启） |
| `ISDOC_SEARCH_INDEX_ASYNC` / `[search] index_async` | false | true 时索引更新交给 Celery；未配置 Redis/Celery 时保持同步 |
| `[search.elasticsearch] use_ik` | false | true 需要 ES 已安装 IK 插件；默认 standard 分词器可直接建索引 |
| `DATABASE_URL`（FastAPI） | - | 需同时设置 `ISDOC_CONFIG=config-docker.ini`，否则 FastAPI 的 Django ORM 桥接会回退到 SQLite |

## 建议的安全部署设置

- 使用 HTTPS 反向代理，并在 `config.ini` 中设置 `cookie_secure = true`；建议在代理层开启 HSTS、强制 HTTPS。
- `ALLOWED_HOSTS` 设置为实际域名，不要使用 `*`。
- 更新 `SECRET_KEY`（足够长随机串），不要在不同环境复用。
- 生产使用全栈 Compose（Redis + Celery + PostgreSQL + ES），并限制数据库/Redis/ES 端口仅内网访问。
- 定期运行 `python manage.py check --deploy` 复核安全配置。

## 已知限制（后续优化）

- Attachment 仍未与 Doc 建立关联，跨用户共享文档的附件预览需要后续模型改造。
- WebHook 在无 Celery/Redis 的轻量模式下不会投递（事件仅记录日志）；如需 WebHook 请使用全栈模式或本地启动 Celery。
- 前端静态资源尚未构建化（依赖 vendored 库），CSP 与打包体积优化在后续迭代处理。
- Python 侧最低版本为 3.10（代码使用 `str | None` 语法），请在部署环境使用 3.10+。
