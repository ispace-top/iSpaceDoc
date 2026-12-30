"""把管理后台的直接访问统一收口到后台外壳。

后台子页面既可以被 SPA 外壳以 XHR 片段方式加载，也可以被用户直接打开/收藏/
刷新。直接打开时若沿用普通页面布局，会丢失后台导航并绕过移动端提示，因此
对普通 GET/HEAD 请求重定向到 ``/admin/dashboard/?page=<path>``。

SPA 内部请求会携带 ``X-Admin-Fragment: 1``，此中间件不拦截。
"""
from urllib.parse import quote

from django.shortcuts import redirect


class AdminShellRedirectMiddleware:
    # API、认证辅助页、备份/上传等 POST 专用接口不属于后台页面外壳。
    EXCLUDED_PREFIXES = (
        '/admin/api/',
        '/admin/dashboard/menu/',
        '/admin/password/',
        '/admin/email/',
        '/admin/system/backup',
        '/admin/system/logo/upload/',
        '/admin/system/cache/clear/',
        '/admin/system/index/rebuild/',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        user = getattr(request, 'user', None)
        if (
            user is not None
            and user.is_authenticated
            and user.is_superuser
            and request.method in ('GET', 'HEAD')
            and path.startswith('/admin/')
            and request.headers.get('X-Admin-Fragment') != '1'
        ):
            if path == '/admin/':
                return redirect('/admin/dashboard/')
            if path == '/admin/dashboard/':
                return self.get_response(request)
            if not path.startswith(self.EXCLUDED_PREFIXES):
                page = quote(path, safe='')
                return redirect('/admin/dashboard/?page=' + page)
        return self.get_response(request)
