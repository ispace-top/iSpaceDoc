"""文档访问密码 / 分享口令的哈希与校验辅助。"""
import hmac

from django.contrib.auth.hashers import check_password, identify_hasher, make_password


def is_password_hash(value: str) -> bool:
    if not value:
        return False
    try:
        identify_hasher(value)
        return True
    except ValueError:
        return False


def hash_secret(raw: str) -> str:
    return make_password(raw) if raw else ''


def verify_secret(raw: str, stored: str) -> bool:
    """校验明文与存储值；兼容历史上尚未迁移的明文。"""
    if not stored:
        return False
    if is_password_hash(stored):
        try:
            return check_password(raw, stored)
        except Exception:
            return False
    return hmac.compare_digest(str(raw), str(stored))


def set_doc_access_password(doc, raw: str):
    raw = (raw or '').strip()
    doc.access_password = make_password(raw) if raw else ''


def doc_requires_password(doc) -> bool:
    return bool(doc.is_public and doc.access_password)


def check_doc_access_password(doc, raw: str) -> bool:
    return verify_secret(raw, doc.access_password)


def doc_unlock_session_key(doc_id: int) -> str:
    return f'doc_unlocked_{doc_id}'


def doc_password_bypassed(user, doc) -> bool:
    """创建者、超管以及拥有 edit/admin 显式权限的用户无需输入访问密码。"""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or doc.create_user_id == user.id:
        return True
    from backend.apps.doc.services import PermissionService
    return PermissionService.get_effective_permission(user, doc) in ('edit', 'admin')
