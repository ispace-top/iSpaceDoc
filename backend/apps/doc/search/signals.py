"""搜索索引同步信号。

- 默认同步更新索引（无 Redis 环境也可靠）；
- 配置 SEARCH_INDEX_ASYNC（或 [search] index_async=true）时交给 Celery；
- 不再使用裸 threading.Thread，避免 SQLite 表锁与不可追踪的后台任务。
"""
import logging

from django.conf import settings
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver

from backend.apps.doc.models import Doc
from backend.apps.doc.search.backends.base import SearchDocument
from backend.apps.doc.search.backends.config import get_search

logger = logging.getLogger(__name__)

# 被忽略的状态：草稿和已删除文档不索引
_EXCLUDED_STATUSES = {"draft"}


def _doc_to_search_document(doc: Doc) -> SearchDocument:
    """将 Doc 实例转换为 SearchDocument。"""
    tags = list(doc.doctag_set.values_list("tag__name", flat=True)) if hasattr(doc, "doctag_set") else []
    author_name = doc.create_user.username if doc.create_user else ""
    status_str = _get_status_str(doc)

    return SearchDocument(
        id=str(doc.id),
        title=doc.name or "",
        content=doc.content or doc.pre_content or "",
        author=author_name,
        author_id=doc.create_user_id or 0,
        tags=tags,
        created_at=doc.create_time.isoformat() if doc.create_time else "",
        updated_at=doc.modify_time.isoformat() if doc.modify_time else "",
        status=status_str,
        extra={"is_public": bool(doc.is_public), "doc_id": doc.pk},
    )


def _get_status_str(doc: Doc) -> str:
    """将 Doc.status 整数转为字符串。"""
    if doc.is_deleted:
        return "deleted"
    if doc.status == 1:
        return "published"
    if doc.status == 0:
        return "draft"
    return "draft"


def _should_index(doc: Doc) -> bool:
    if doc.is_deleted:
        return False
    return _get_status_str(doc) not in _EXCLUDED_STATUSES


def index_document_now(doc: Doc):
    """同步更新单个文档索引。"""
    try:
        search = get_search()
        search.index_doc(_doc_to_search_document(doc))
        logger.debug("搜索索引已更新: doc=%s", doc.id)
    except Exception:
        logger.exception("搜索索引同步失败: doc=%s", doc.id)


def delete_document_now(doc_id):
    """同步删除文档索引。"""
    try:
        search = get_search()
        search.delete_doc(str(doc_id))
        logger.debug("搜索索引已删除: doc=%s", doc_id)
    except Exception:
        logger.exception("搜索索引删除失败: doc=%s", doc_id)


def _sync_or_enqueue(doc_id, should_index: bool):
    if getattr(settings, "SEARCH_INDEX_ASYNC", False):
        try:
            from backend.tasks.search import update_search_index
            update_search_index.delay(
                int(doc_id), "index" if should_index else "delete"
            )
            return
        except Exception:
            logger.exception("搜索索引任务入队失败，回退为同步更新: doc=%s", doc_id)
    if should_index:
        doc = Doc.objects.filter(pk=doc_id).first()
        if doc is not None and _should_index(doc):
            index_document_now(doc)
        elif doc is None:
            delete_document_now(doc_id)
    else:
        delete_document_now(doc_id)


@receiver(post_save, sender=Doc)
def on_doc_saved(sender, instance, created, **kwargs):
    """Doc 保存后更新索引（同步或 Celery，取决于配置）。"""
    _sync_or_enqueue(instance.id, _should_index(instance))


@receiver(post_delete, sender=Doc)
def on_doc_deleted(sender, instance, **kwargs):
    """Doc 删除后从索引中移除。"""
    _sync_or_enqueue(instance.id, False)
