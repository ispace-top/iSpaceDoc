#!/bin/sh
set -e

echo "Starting iSpaceDoc container..."

# 确保持久化目录存在（必须在 migrate 之前，SQLite 需要）
mkdir -p /app/iSpaceDoc/data /app/iSpaceDoc/media /app/iSpaceDoc/log /app/iSpaceDoc/whoosh_index

# 以 root 启动时修正持久卷权限并降权到非特权 app 用户
if [ "$(id -u)" = "0" ] && id app >/dev/null 2>&1; then
    chown -R app:app /app/iSpaceDoc/data /app/iSpaceDoc/media /app/iSpaceDoc/log \
        /app/iSpaceDoc/whoosh_index /app/iSpaceDoc/config/conf 2>/dev/null || true
    chown app:app /app/iSpaceDoc 2>/dev/null || true
    exec su-exec app "$0" "$@"
fi

# 初始化持久化配置文件（首次部署时从镜像默认配置复制）
for _cfg in config-lite.ini config-docker.ini; do
    _cfg_path="/app/iSpaceDoc/config/conf/${_cfg}"
    if [ -d "$_cfg_path" ]; then
        # Docker bind mount 的空目录，删除后从镜像模板复制
        echo "Replacing directory ${_cfg_path} with default config file..."
        rm -rf "$_cfg_path"
    fi
    if [ ! -f "$_cfg_path" ] && [ -f "/app/iSpaceDoc/config/conf-templates/${_cfg}" ]; then
        cp "/app/iSpaceDoc/config/conf-templates/${_cfg}" "$_cfg_path"
        echo "Created ${_cfg} from default template."
    fi
done

# 未显式提供 SECRET_KEY 时，生成并持久化到 data 卷（避免每次重启随机变化）
if [ -z "${SECRET_KEY:-}" ]; then
    SECRET_KEY_FILE="/app/iSpaceDoc/data/.secret_key"
    if [ ! -s "$SECRET_KEY_FILE" ]; then
        (umask 077; python -c "import secrets; print(secrets.token_urlsafe(50))" > "$SECRET_KEY_FILE")
    fi
    SECRET_KEY="$(cat "$SECRET_KEY_FILE")"
    export SECRET_KEY
    echo "SECRET_KEY loaded from ${SECRET_KEY_FILE}"
fi

# 生成/加载安装引导令牌（仅首次安装需要；已安装后由数据库中的安装状态拦截）
_SETUP_TOKEN_RAW="${ISDOC_SETUP_TOKEN:-}"
case "$_SETUP_TOKEN_RAW" in
    off|Off|OFF|false|False|0|disabled|disable|none)
        # 显式关闭：仅适用于本机/可信内网的快速体验部署，需自行限制端口绑定
        unset ISDOC_SETUP_TOKEN
        echo "WARNING: setup token disabled by ISDOC_SETUP_TOKEN=${_SETUP_TOKEN_RAW}; do NOT expose this instance to untrusted networks before installation completes."
        ;;
    "")
        SETUP_TOKEN_FILE="/app/iSpaceDoc/data/.setup_token"
        if [ ! -s "$SETUP_TOKEN_FILE" ]; then
            (umask 077; python -c "import secrets; print(secrets.token_urlsafe(24))" > "$SETUP_TOKEN_FILE")
        fi
        ISDOC_SETUP_TOKEN="$(cat "$SETUP_TOKEN_FILE")"
        export ISDOC_SETUP_TOKEN
        echo "Setup token saved to ${SETUP_TOKEN_FILE}"
        echo "======================================================================"
        echo " iSpaceDoc 首次安装令牌"
        echo "----------------------------------------------------------------------"
        echo " 安装令牌: ${ISDOC_SETUP_TOKEN}"
        echo " 安装地址: /setup/?token=${ISDOC_SETUP_TOKEN}"
        echo " 本机访问（默认端口 8000）: http://127.0.0.1:8000/setup/?token=${ISDOC_SETUP_TOKEN}"
        echo "----------------------------------------------------------------------"
        echo " 使用说明："
        echo "   1. 打开上面的安装地址会自动填入令牌；也可以直接打开 /setup/，"
        echo "      在弹出的“安装令牌”输入框中手动粘贴上面的令牌。"
        echo "   2. 令牌同时保存在容器内 /app/iSpaceDoc/data/.setup_token"
        echo "   3. 以后再次查看本提示："
        echo "      docker logs <容器名> 2>&1 | grep -A15 'iSpaceDoc 首次安装令牌'"
        echo "   4. 安装完成后令牌即失效，无需再次使用。"
        echo "======================================================================"
        echo "First-time setup URL: /setup/?token=${ISDOC_SETUP_TOKEN}"
        ;;
    *)
        export ISDOC_SETUP_TOKEN
        echo "Using custom setup token from ISDOC_SETUP_TOKEN environment variable."
        echo "======================================================================"
        echo " iSpaceDoc 首次安装令牌（来自 ISDOC_SETUP_TOKEN 环境变量）"
        echo " 安装地址: /setup/?token=${ISDOC_SETUP_TOKEN}"
        echo " 也可直接打开 /setup/，在“安装令牌”输入框中手动粘贴该令牌。"
        echo " 安装完成后令牌即失效。"
        echo "======================================================================"
        ;;
esac

# 仅主应用（uwsgi）执行数据库迁移，避免多个容器并发迁移竞争；
# 其他服务（celery）应等待 app 完成迁移。可显式设置 RUN_MIGRATIONS=1 强制迁移。
SHOULD_MIGRATE=false
case "${1:-}" in
    uwsgi) SHOULD_MIGRATE=true ;;
esac
if [ "${RUN_MIGRATIONS:-}" = "1" ] || [ "${RUN_MIGRATIONS:-}" = "true" ]; then
    SHOULD_MIGRATE=true
fi

if [ "$SHOULD_MIGRATE" = "true" ] && [ ! -f "/app/iSpaceDoc/.initialized" ]; then
    echo "First time running — running database migrations..."
    python /app/iSpaceDoc/manage.py migrate --noinput
    if [ $? -ne 0 ]; then
        echo "ERROR: Database migration failed"
        exit 1
    fi
    touch /app/iSpaceDoc/.initialized
    echo "Initialization completed."
else
    echo "Skipping migrations for this service/run."
fi

# 执行传入的命令，如果 uwsgi ini 文件缺失则回退到命令行参数
if [ "$1" = "uwsgi" ] && [ "$2" = "--ini" ]; then
    UWSGI_INI="$3"
    if [ ! -f "$UWSGI_INI" ]; then
        echo "WARNING: $UWSGI_INI not found, falling back to inline config."
        echo "Contents of /app/iSpaceDoc/config/conf/:"
        ls -la /app/iSpaceDoc/config/conf/ 2>&1 || echo "(directory not found)"
        exec uwsgi \
            --master \
            --processes 5 \
            --chdir /app/iSpaceDoc \
            --wsgi-file /app/iSpaceDoc/backend/core/wsgi.py \
            --http-socket "0.0.0.0:${LISTEN_PORT:-8000}" \
            --logto /app/iSpaceDoc/log/uwsgi.log \
            --log-maxsize 3000000 \
            --chmod-socket 664 \
            --vacuum \
            --enable-threads \
            --max-requests 1000 \
            --buffer-size 65536 \
            --die-on-term
    fi
fi

exec "$@"
