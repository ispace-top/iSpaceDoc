"""WebHook Django 信号处理 — 将文档事件转换为 WebHook 推送。

连接 Django 模型信号，当文档/评论/用户发生变更时，自动触发 WebHook 分发。
"""
import logging

from django.db.models.signals import post_save, post_delete, pre_save
from django.dispatch import receiver

from .engine import WebHookEvent

logger = logging.getLogger(__name__)


def _enqueue(event: WebHookEvent, data: dict):
    """异步投递事件（不在请求线程做 HTTP 请求）。"""
    from backend.tasks.webhook import enqueue_event

    enqueue_event(event.value, data)


@receiver(post_save, sender="app_doc.Doc")
def on_doc_save(sender, instance, created, **kwargs):
    """文档保存时触发的 WebHook 事件（仅入队，不阻塞请求）。"""
    if instance.status not in (0, 1) and not instance.is_deleted:
        return

    data = {
        "id": instance.id,
        "name": instance.name,
        "status": instance.status,
        "create_user_id": instance.create_user_id,
        "modify_time": instance.modify_time.isoformat() if instance.modify_time else "",
    }

    if instance.is_deleted:
        _enqueue(WebHookEvent.DOC_DELETED, data)
    elif created:
        _enqueue(WebHookEvent.DOC_CREATED, data)
    else:
        _enqueue(WebHookEvent.DOC_UPDATED, data)


@receiver(post_save, sender="app_doc.DocComment")
def on_comment_save(sender, instance, created, **kwargs):
    """评论创建时触发 WebHook。"""
    if not created:
        return

    data = {
        "id": instance.id,
        "doc_id": instance.doc_id,
        "author": instance.user.username if instance.user else "",
        "content": instance.content[:200] if instance.content else "",
    }
    _enqueue(WebHookEvent.COMMENT_CREATED, data)
