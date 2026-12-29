"""
安装检测中间件

首次访问时检测系统是否已完成初始化。
如果不存在任何超级管理员，且当前路径不是 /setup/ 相关，
则重定向到安装引导页面。
"""

from django.conf import settings
from django.shortcuts import redirect

from backend.apps.admin.install_state import is_installed


class SetupCheckMiddleware:
    """安装检测中间件。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(settings, 'TESTING', False):
            return self.get_response(request)
        path = request.path_info

        # 安装相关路径和白名单
        setup_prefixes = ('/setup', '/api/setup', '/static/', '/media/',
                          '/favicon.ico', '/login/', '/register/')

        if any(path.startswith(p) for p in setup_prefixes):
            return self.get_response(request)

        # 安装状态以数据库（已安装标记 / 是否存在超管）为准，兼容旧标记文件。
        # 容器重建不会丢失数据库，因此不会重新暴露安装向导。
        try:
            if is_installed():
                return self.get_response(request)
        except Exception:
            # 数据库可能未迁移，交由安装向导处理
            pass

        # 未安装，重定向
        return redirect('setup_index')
