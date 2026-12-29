# 前端构建流水线与 CSP nonce

## 1. 构建方式（npm + esbuild）

项目自研 JS/CSS 通过 esbuild 构建：压缩、内容哈希文件名、生成 manifest。
不改变脚本执行语义（保留顶层全局变量/函数名，不包裹成 IIFE，不改变加载顺序），
因此现有内联脚本与跨文件全局调用无需改写。

```bash
npm ci
npm run build:frontend
```

构建产物输出到 `frontend/static/dist/`（已在 `.gitignore` / `.dockerignore` 中忽略）：

- `dist/<原相对路径>/<name>.<hash>.js|css`
- `dist/manifest.json`：原始路径 → 带哈希路径的映射

模板中使用：

```django
{% load doc_filter %}
<link rel="stylesheet" href="{% built_static 'css/theme/tokens.css' %}">
<script src="{% built_static 'js/theme/core.js' %}" defer></script>
```

`built_static` 读取 manifest；**未执行前端构建时自动回退到原始静态路径**，所以本地开发
与未安装 Node 的部署仍可运行（只是没有压缩/哈希缓存失效）。

### 构建入口

入口列表维护在 `scripts/build-frontend.mjs` 的 `ENTRIES` 中，当前覆盖：

- `js/theme/*.js`（core/components/spa-nav/notification/author-card/doc-settings/table-resize/code-formatter/theme-manager）
- `js/attachment-preview.js`、`js/icon-picker.js`、`js/inline-comments.js`、`js/sidebar-tree.js`、`js/recent-views.js`
- `css/theme/*.css`、`css/md-themes/*.css`

第三方库（Vditor、Luckysheet、Layui、marked、highlight.js、ECharts 等）本身已压缩，
继续作为静态资源直接提供，不经过 npm 打包（避免破坏其动态 CDN 路径加载逻辑）。

### 接入位置

- **Docker**：`config/docker/Dockerfile` 新增 `frontend-builder`（node:24-alpine）阶段，
  `npm ci && node scripts/build-frontend.mjs`；最终镜像复制 `frontend/static/dist` 后再 `collectstatic`。
- **CI**：`.github/workflows/ci.yml` 增加 Node 24、`npm ci`、`npm run build:frontend`，
  然后才执行 Django 测试。
- **Django 静态资源**：`STORAGES["staticfiles"]` 使用 WhiteNoise
  `CompressedStaticFilesStorage`（Django 5.x 已不再读取旧的 `STATICFILES_STORAGE`）。
  未启用 ManifestStaticFilesStorage：部分 vendored 文件引用了缺失的 `.map`，会导致 collectstatic 失败。

## 2. CSP nonce

- `SecurityHeadersMiddleware` 为每次请求生成 16 字节随机 nonce，写入 `request.csp_nonce`，
  并在响应头写入 `Content-Security-Policy`。
- 上下文处理器 `backend.apps.doc.context_processors.csp_nonce` 把 `csp_nonce` 暴露给模板。
- 模板中的 `<script>` 标签已统一加 `nonce="{{ csp_nonce }}"`（含内联脚本与外链脚本），共 118 个。
- 默认 CSP（`backend/core/settings.py`）：

```text
default-src 'self';
img-src 'self' data: blob: http: https:;
media-src 'self' blob: http: https:;
style-src 'self' 'unsafe-inline';
script-src 'self' 'nonce-{nonce}' 'unsafe-eval';
script-src-attr 'unsafe-inline';
font-src 'self' data:;
connect-src 'self';
frame-src 'self' blob: http: https:;
object-src 'none';
base-uri 'self';
form-action 'self';
frame-ancestors 'self'
```

说明：

- `script-src` 已移除 `'unsafe-inline'`：内联 `<script>` 必须携带当次请求的 nonce。
- `'unsafe-eval'` 仍保留：Vditor/Luckysheet 等第三方编辑器在部分模式下会使用动态执行。
- `script-src-attr 'unsafe-inline'` 用于兼容现有模板中的 `onclick`/`onchange` 等内联事件处理器
  （共约 254 处，分散在 44 个模板）。这是后续可继续收敛项：将内联事件改为
  `data-*` + 事件委托/外链脚本后，可删除该指令并把 `script-src-attr` 收紧为 `'none'`。
- `style-src` 仍允许 `'unsafe-inline'`（大量 `<style>` 区块与内联 `style=` 属性）。
- 可通过环境变量 `ISDOC_CSP` 自定义策略（支持 `{nonce}` 占位符），设为 `off` 可关闭 CSP。
- 文档中支持外链视频 iframe 与图片/音视频，所以 `frame-src`/`img-src`/`media-src` 允许 http/https。

## 3. 本地开发

```bash
npm ci
npm run build:frontend
python manage.py runserver
```

如果只改后端或没有 Node 环境，可以跳过构建，`built_static` 会回退原始文件路径。
