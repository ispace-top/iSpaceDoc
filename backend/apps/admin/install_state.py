"""安装状态持久化辅助。

历史实现只依赖代码目录下的 `.ispace_installed` 标记文件；容器每次重建都会丢失
该文件，导致安装向导重新暴露，甚至可重置已有超级管理员密码。现改为：
- 数据库 `SysConfig(key='ispace_installed')` 或存在超级管理员 → 已安装（主判断）；
- 标记文件仅作为兼容缓存；
- 一旦安装，任何情况下不再允许通过安装接口修改已有账号。
"""
import logging
import os

from django.conf import settings

logger = logging.getLogger(__name__)

INSTALL_KEY = "ispace_installed"


def marker_path() -> str:
    return os.path.join(settings.BASE_DIR, ".ispace_installed")


def is_installed() -> bool:
    """系统是否已完成安装。数据库不可用时回退到标记文件判断。"""
    if os.path.exists(marker_path()):
        return True
    try:
        installed = False
        from django.contrib.auth.models import User
        if User.objects.filter(is_superuser=True).exists():
            installed = True
        else:
            from backend.apps.admin.models import SysConfig
            installed = SysConfig.objects.filter(key=INSTALL_KEY).exists()
        if installed and not getattr(settings, "TESTING", False):
            # 数据库已确认安装：顺便恢复兼容标记文件，后续请求不再查库
            try:
                with open(marker_path(), "w", encoding="utf-8") as f:
                    f.write("installed")
            except OSError:
                pass
        return installed
    except Exception:
        # 首次启动数据库可能尚未迁移，按未安装处理（由安装向导执行迁移）
        return False


def mark_installed() -> bool:
    """持久化安装完成状态。优先写数据库，其次写兼容标记文件。"""
    ok = False
    try:
        from backend.apps.admin.models import SysConfig
        SysConfig.objects.update_or_create(
            key=INSTALL_KEY,
            defaults={"value": "1", "description": "系统安装完成标记"},
        )
        ok = True
    except Exception:
        logger.exception("写入安装状态到数据库失败")
    try:
        with open(marker_path(), "w", encoding="utf-8") as f:
            f.write("installed")
        ok = True
    except OSError:
        logger.exception("写入安装标记文件失败")
    return ok
