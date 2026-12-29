"""文档应用中间件。"""
import base64
import os

from django.conf import settings
from django.http import JsonResponse


DEFAULT_CSP = (
    "default-src 'self'; "
    "img-src 'self' data: blob: http: https:; "
    "media-src 'self' blob: http: https:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'nonce-{nonce}' 'unsafe-eval'; "
    "script-src-attr 'unsafe-inline'; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-src 'self' blob: http: https:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'self'"
)


class SecurityHeadersMiddleware:
    """补充基础安全响应头，并为每次请求生成 CSP nonce。

    CSP 可通过 ISDOC_CSP 环境变量覆盖（设为 off 关闭）；{nonce} 会被替换为本次请求随机值。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        nonce = base64.b64encode(os.urandom(16)).decode('ascii')
        request.csp_nonce = nonce
        response = self.get_response(request)
        try:
            if not response.has_header('X-Content-Type-Options'):
                response['X-Content-Type-Options'] = 'nosniff'
            if not response.has_header('Referrer-Policy'):
                response['Referrer-Policy'] = 'same-origin'
            if not response.has_header('Permissions-Policy'):
                response['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
            if not response.has_header('Cross-Origin-Opener-Policy'):
                response['Cross-Origin-Opener-Policy'] = 'same-origin'
            csp = getattr(settings, 'CONTENT_SECURITY_POLICY', '')
            if csp == '__off__':
                csp = ''
            if csp and not response.has_header('Content-Security-Policy'):
                response['Content-Security-Policy'] = csp.replace('{nonce}', nonce)
        except Exception:
            pass
        return response


class SameOriginGuardMiddleware:
    """为 CSRF 豁免接口补一层同源校验（Cookie 会话的写请求）。

    浏览器跨站请求通常带 Origin/Referer；与当前 Host 不一致时拒绝。
    """

    UNSAFE_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in self.UNSAFE_METHODS and getattr(request, 'user', None) \
                and request.user.is_authenticated:
            # 明确使用 API Token 的请求不受浏览器同源策略约束
            if not (request.headers.get('Authorization') or request.headers.get('X-API-Token')):
                from urllib.parse import urlparse
                origin = request.headers.get('Origin')
                referer = request.headers.get('Referer')
                source_host = ''
                if origin:
                    if origin == 'null':
                        return JsonResponse({'error': '跨站请求被拒绝'}, status=403)
                    source_host = urlparse(origin).netloc
                elif referer:
                    source_host = urlparse(referer).netloc
                if source_host and source_host != request.get_host():
                    trusted = [
                        urlparse(x).netloc for x in getattr(settings, 'CSRF_TRUSTED_ORIGINS', []) or []
                    ]
                    if source_host not in trusted:
                        return JsonResponse({'error': '跨站请求被拒绝'}, status=403)
        return self.get_response(request)
