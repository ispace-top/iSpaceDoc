"""
v1.0 审计日志中间件

记录文档 CUD 操作、权限变更、角色变更到 AuditLog 表。
"""

import json

from django.utils.deprecation import MiddlewareMixin
from backend.apps.admin.models import AuditLog


class AuditLogMiddleware(MiddlewareMixin):
    """捕获标记的请求并写入审计日志。

    视图通过 request._audit_log 字典标记需要记录的操作：
        request._audit_log = {
            'action': 'delete',
            'target_type': 'doc',
            'target_id': 123,
            'detail': '删除文档《xxx》',
        }
    """

    def process_response(self, request, response):
        audit_data = getattr(request, '_audit_log', None)
        if audit_data is None and request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            # 自动审计所有成功的写请求，避免业务视图漏记审计日志
            user = getattr(request, 'user', None)
            status_code = getattr(response, 'status_code', 200)
            if user and user.is_authenticated and status_code < 400:
                action = {
                    'POST': 'create', 'PUT': 'update', 'PATCH': 'update', 'DELETE': 'delete',
                }.get(request.method, 'update')
                path = (request.path or '')[:500]
                audit_data = {
                    'action': action,
                    'target_type': 'request',
                    'target_id': None,
                    'detail': f'{request.method} {path} -> {status_code}',
                }
        if audit_data and request.user and request.user.is_authenticated:
            try:
                AuditLog.objects.create(
                    user=request.user,
                    action=audit_data.get('action', ''),
                    target_type=audit_data.get('target_type', ''),
                    target_id=audit_data.get('target_id'),
                    detail=audit_data.get('detail', ''),
                    ip_address=AuditLogMiddleware._get_ip(request),
                )
            except Exception:
                import logging
                logging.getLogger(__name__).exception("写入审计日志失败")
        return response

    @staticmethod
    def _get_ip(request):
        x_forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded:
            return x_forwarded.split(',')[0].strip()
        return request.META.get('REMOTE_ADDR')
