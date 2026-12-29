"""附件与文档的关联权限辅助。"""
from django.db.models import Q

from backend.apps.doc.models import Doc


def doc_for_upload(user, doc_id, level='edit'):
    """校验用户是否可以对文档上传附件（需要 edit/admin 权限）。

    Returns:
        (doc, error_message)
    """
    if not doc_id:
        return None, None
    try:
        doc = Doc.objects.get(pk=int(doc_id), status__in=[0, 1], is_deleted=False)
    except (Doc.DoesNotExist, TypeError, ValueError):
        return None, '文档不存在'
    if not user or not getattr(user, 'is_authenticated', False):
        return None, '无权在该文档下上传附件'
    if user.is_superuser or doc.create_user_id == user.id:
        return doc, None
    from backend.apps.doc.services import PermissionService
    perm = PermissionService.get_effective_permission(user, doc)
    if perm in ('edit', 'admin'):
        return doc, None
    return None, '无权在该文档下上传附件'


def user_can_view_attachment(user, attachment) -> bool:
    """上传者本人/超管，或拥有附件所关联文档的查看权限。"""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or attachment.user_id == user.id:
        return True
    doc = attachment.doc
    if doc is None or doc.is_deleted:
        return False
    if doc.status == 0 and doc.create_user_id != user.id:
        return False
    if doc.create_user_id == user.id:
        return True
    from backend.apps.doc.services import PermissionService
    return PermissionService.get_effective_permission(user, doc) is not None
