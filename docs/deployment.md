# iSpaceDoc 部署指南

## 三种部署模式

| 模式 | 命令 | 数据库 | 适用场景 |
|------|------|--------|---------|
| **本地开发** | `python manage.py runserver` | SQLite | 开发调试、代码修改 |
| **Docker 单容器** | `docker run` | SQLite + Whoosh | 个人使用、快速体验 |
| **Docker 全栈** | `docker-compose up` | PostgreSQL + Redis + ES | 团队协作、生产环境 |

---

## 一、本地开发模式

```bash
cd iSpaceDoc
pip install -r requirements.txt
npm ci                           # 可选：安装前端构建依赖（需要 Node 18+）
npm run build:frontend           # 可选：构建压缩/哈希后的 JS/CSS 与 manifest
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

> 未执行 `npm run build:frontend` 时，模板会自动回退到原始静态文件路径，不影响开发运行。
> Docker 构建会自动执行前端构建阶段，无需手动操作。

访问 `http://127.0.0.1:8000`。

**DEBUG 开关**：编辑 `config/conf/config.ini`

```ini
[site]
debug = True   # 开发环境开启，自动提供静态文件，显示详细错误
```

本地开发时 `debug = True` 即可，Django runserver 自动处理静态文件，无需额外配置。

---

## 二、Docker 单容器模式（轻量）

使用内置 SQLite + Whoosh，无需 PostgreSQL/Redis/ES。

### 2.1 快速启动

```bash
docker run -d \
  --name ispacedoc \
  -p 8000:8000 \
  -e ISDOC_CONFIG=config-lite.ini \
  -e SECRET_KEY=your-secret-key \
  -e ALLOWED_HOSTS=localhost,127.0.0.1 \
  -v ~/ispacedoc/data:/app/iSpaceDoc/data \
  -v ~/ispacedoc/media:/app/iSpaceDoc/media \
  -v ~/ispacedoc/log:/app/iSpaceDoc/log \
  -v ~/ispacedoc/whoosh_index:/app/iSpaceDoc/whoosh_index \
  wapedkj/ispace-doc:latest
```

### 2.2 首次安装（从终端日志获取令牌）

容器首次启动时会自动生成一个随机**安装令牌**，并在终端日志中打印安装地址。安装向导第 1 步需要
在「安装令牌」输入框中手动填入这个令牌（直接打开带 `token` 的链接会自动填入）。

```bash
docker compose -f docker-compose.lite.yml up -d
docker compose -f docker-compose.lite.yml logs app 2>&1 | grep -A15 'iSpaceDoc 首次安装令牌'
```

日志示例：

```text
======================================================================
 iSpaceDoc 首次安装令牌
----------------------------------------------------------------------
 安装令牌: <随机令牌>
 安装地址: /setup/?token=<随机令牌>
 本机访问: http://127.0.0.1:8000/setup/?token=<随机令牌>
----------------------------------------------------------------------
 使用说明：
   1. 打开上面的安装地址会自动填入令牌；也可以直接打开 /setup/，
      在弹出的“安装令牌”输入框中手动粘贴上面的令牌。
   2. 令牌同时保存在容器内 /app/iSpaceDoc/data/.setup_token
   3. 以后再次查看本提示：
      docker logs <容器名> 2>&1 | grep -A15 'iSpaceDoc 首次安装令牌'
   4. 安装完成后令牌即失效，无需再次使用。
======================================================================
First-time setup URL: /setup/?token=<随机令牌>
```

也可以用以下任一方式获取令牌：

```bash
# 只取安装地址
docker compose -f docker-compose.lite.yml logs app | grep "First-time setup URL"

# 直接读取容器内持久化的令牌文件
docker compose -f docker-compose.lite.yml exec app cat /app/iSpaceDoc/data/.setup_token

# docker run 且 bind mount 了数据目录时，令牌文件在宿主机
cat ~/ispacedoc/data/.setup_token
```

打开 `http://<服务器地址>:8000/setup/`，在第 1 步粘贴令牌后按向导完成站点、数据库和管理员配置。
首次访问根路径 `/` 会自动跳转到 `/setup/`，同样在页面中手动填入令牌。

注意：

- 安装状态写入数据库，完成后 `/setup/` 返回 404，重启或重建容器不会重新开放安装向导；令牌随即失效。
- 如果提示「安装令牌无效或缺失」，请重新执行上面的日志命令，确认复制的是当前容器输出的令牌。
- 如需固定令牌，可在 `config/docker/.env`（与 Compose 文件同目录）设置 `ISDOC_SETUP_TOKEN=<随机字符串>`（`docker run` 用 `-e ISDOC_SETUP_TOKEN=...`）。
- `ISDOC_SETUP_TOKEN=off` 可显式关闭令牌校验并打印安全警告，**仅建议本机或严格隔离的可信内网使用**，
  同时应把端口限制在回环/内网地址；不要把关闭令牌的首次安装实例暴露到公网。

### 2.3 数据持久化

| 宿主机路径 | 容器内路径 | 内容 |
|-----------|-----------|------|
| `~/ispacedoc/data` | `/app/iSpaceDoc/data` | SQLite 数据库 |
| `~/ispacedoc/media` | `/app/iSpaceDoc/media` | 上传文件 |
| `~/ispacedoc/log` | `/app/iSpaceDoc/log` | 应用日志 |
| `~/ispacedoc/whoosh_index` | `/app/iSpaceDoc/whoosh_index` | 搜索索引 |

### 2.4 DEBUG 配置

轻量模式默认使用 `config-lite.ini`，`debug = False`。静态文件由 Whitenoise 中间件在构建时预收集并提供服务。

如需调试，可在启动后进入容器修改：

```bash
docker exec -it ispacedoc vi /app/iSpaceDoc/config/conf/config-lite.ini
# 将 debug = False 改为 debug = True
docker restart ispacedoc
```

---

## 三、Docker 全栈模式（完整）

使用 PostgreSQL + Redis + Elasticsearch + Celery，适合团队协作和生产环境。

### 3.1 使用在线镜像部署（推荐）

```bash
cd config/docker

# 创建 .env 配置
cat > .env << 'EOF'
DB_NAME=ispace
DB_USER=ispace
DB_PASSWORD=请修改为安全密码
SECRET_KEY=请修改为随机字符串
ELASTIC_PASSWORD=请修改为ES密码
# 允许访问的域名/IP（公网部署请改为实际域名，不要用 *）
ALLOWED_HOSTS=localhost,127.0.0.1
# 以下为可选配置
IMAGE_TAG=latest
APP_PORT=8000
EOF

# 也可以交互式生成 .env：会在 config/docker/.env 中自动生成 DB/SECRET/ELASTIC 密码
# ./deploy.sh init

# 拉取镜像并启动
docker pull wapedkj/ispace-doc:latest
docker-compose -f docker-compose.deploy.yml up -d
```

### 3.2 从源码构建部署

```bash
cd config/docker

cat > .env << 'EOF'
DB_NAME=ispace
DB_USER=ispace
DB_PASSWORD=请修改为安全密码
SECRET_KEY=请修改为随机字符串
ELASTIC_PASSWORD=请修改为ES密码
ALLOWED_HOSTS=localhost,127.0.0.1
EOF

docker-compose -f docker-compose.yml up -d --build
```

### 3.3 首次安装（重要）

全栈模式与轻量模式一样：容器首次启动时自动生成随机安装令牌，并在终端日志打印带分隔线的提示
「iSpaceDoc 首次安装令牌」，其中包含令牌、`/setup/?token=<随机令牌>` 安装地址以及手动填入说明。

```bash
cd config/docker

# 查看完整的首次安装令牌提示（同时给出容器内令牌文件位置）
docker compose -f docker-compose.deploy.yml logs app 2>&1 | grep -A15 'iSpaceDoc 首次安装令牌'

# 只取安装地址
docker compose -f docker-compose.deploy.yml logs app | grep "First-time setup URL"
# First-time setup URL: /setup/?token=<随机令牌>

# 或直接读取容器内持久化的令牌文件
docker compose -f docker-compose.deploy.yml exec app cat /app/iSpaceDoc/data/.setup_token
```

打开 `http://<你的域名>:8000/setup/`，在安装向导第 1 步的「安装令牌」输入框中粘贴令牌，再按向导完成安装；
也可以直接打开日志中的 `/setup/?token=<随机令牌>` 自动填入。首次访问根路径会跳转到不带令牌的 `/setup/`，
此时手动粘贴令牌即可，不会出现无法继续的死路。

- 全栈模式默认 `ISDOC_SETUP_TOKEN` 留空 → 自动生成令牌；可在 `.env` 中设置自定义令牌，或显式设为 `off` 关闭
  （仅建议可信内网/本机使用，并同步限制端口绑定；关闭时启动日志会打印安全警告）。
- 安装完成后状态写入数据库，**重启或重建容器不会重新开放安装向导**，令牌随即失效；任何情况下都不能通过安装接口修改已存在的超级管理员或同名用户。
- 提示「安装令牌无效或缺失」时，请重新查看当前容器日志并复制最新令牌。
- 本地开发（`runserver`）未设置 `ISDOC_SETUP_TOKEN` 时不需要令牌，但仍受「已存在超管/安装标记」保护。

### 3.4 HTTPS 与反向代理

生产环境建议在 `.env` 中设置 `ISDOC_HTTPS=true`（或配置 `[site] https = true`），并让反向代理传递
`X-Forwarded-Proto: https`。启用后会同时开启：HTTPS 强制跳转、HSTS（默认 1 年，可用
`ISDOC_HSTS_SECONDS` 调整）、Session/CSRF Cookie Secure，以及 Django 代理 SSL 头识别。
`ISDOC_COOKIE_SECURE=true` 可单独强制 Secure Cookie（例如 TLS 由外层网关终止时）。
`ALLOWED_HOSTS` 必须包含实际访问域名/IP；默认值仅为 `localhost,127.0.0.1`。

### 3.5 服务列表

| 服务 | 端口 | 说明 |
|------|------|------|
| App (uWSGI) | `8000` | Django 主应用 |
| PostgreSQL 16 | `5432` | 数据库 |
| Redis 7 | `6379` | 缓存 / 消息队列 |
| Elasticsearch 8 | `9200` | 全文搜索 |
| Celery Worker | — | 异步任务 |
| Celery Beat | — | 定时任务 |

### 3.6 DEBUG 配置

完整模式使用 `config-docker.ini`，默认 `debug = False`。不要在生产环境开启调试：

```bash
docker exec -it docker_app_1 vi /app/iSpaceDoc/config/conf/config-docker.ini
# 将 debug = True 改为 debug = False
docker-compose restart app
```

> `debug = True` 时 Django 详细错误页面会暴露敏感信息，**公网部署必须关闭**。

---

## 四、数据持久化与目录映射

Docker 容器删除后内部数据全部丢失，必须通过 Volume 持久化。

### 单容器模式

| 挂载 | 容器内路径 | 备份优先级 |
|------|-----------|:---:|
| `data` | `/app/iSpaceDoc/data` | ⭐⭐⭐ |
| `media` | `/app/iSpaceDoc/media` | ⭐⭐⭐ |
| `whoosh_index` | `/app/iSpaceDoc/whoosh_index` | ⭐⭐ |
| `log` | `/app/iSpaceDoc/log` | ⭐ |

### 全栈模式

| Volume | 容器内路径 | 备份优先级 |
|--------|-----------|:---:|
| `pgdata` | `/var/lib/postgresql/data` | ⭐⭐⭐ |
| `media` | `/app/iSpaceDoc/media` | ⭐⭐⭐ |
| `esdata` | `/usr/share/elasticsearch/data` | ⭐⭐ |
| `redisdata` | `/data` | ⭐ |
| `log` | `/app/iSpaceDoc/log` | ⭐ |

### Bind Mount 方式

将数据存储在宿主机指定目录：

```yaml
# docker-compose.yml
services:
  db:
    volumes:
      - /data/ispacedoc/pgdata:/var/lib/postgresql/data
  app:
    volumes:
      - /data/ispacedoc/media:/app/iSpaceDoc/media
```

---

## 五、备份与恢复

### 备份

```bash
# 数据库
docker exec docker_db_1 pg_dump -U ispace ispace > db_backup.sql

# 媒体文件（Bind Mount 方式）
cp -r /data/ispacedoc/media /backup/media

# Named Volume 方式
docker run --rm -v docker_media:/data -v /backup:/backup alpine tar czf /backup/media.tar.gz -C /data .
```

### 恢复

```bash
# 停止服务
docker-compose -f docker-compose.deploy.yml down

# 恢复数据库
docker-compose -f docker-compose.deploy.yml up -d db
docker exec -i docker_db_1 psql -U ispace ispace < db_backup.sql

# 恢复文件后重启
docker-compose -f docker-compose.deploy.yml up -d
```

---

## 六、无损更新流程

```bash
cd config/docker

# 拉取新镜像
docker pull wapedkj/ispace-doc:latest

# 滚动重启（不触碰 db/redis/es）
docker-compose -f docker-compose.deploy.yml up -d --no-deps --force-recreate app celery-worker celery-beat

# 如有数据库迁移
docker exec docker_app_1 python manage.py migrate
```

---

## 七、模式对比

| 维度 | 本地开发 | 单容器 | 全栈 |
|------|:---:|:---:|:---:|
| 数据库 | SQLite | SQLite | PostgreSQL 16 |
| 搜索引擎 | Whoosh | Whoosh | Elasticsearch 8 |
| 缓存 | 本地内存 | 本地内存 | Redis 7 |
| 任务队列 | 无 | 无 | Celery + Redis |
| 静态文件 | Django runserver | Whitenoise | Whitenoise |
| DEBUG 默认值 | True | False | True |
| 容器数 | 0 | 1 | 7 |
| 内存占用 | ~200MB | ~200MB | ~2GB+ |
