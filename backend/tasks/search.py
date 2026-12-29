"""搜索索引异步更新任务。"""
from celery import shared_task
from celery.utils.log import get_task_logger

logger = get_task_logger(__name__)


@shared_task
def update_search_index(doc_id: int, action: str = "index"):
    """异步索引/删除文档。

    action: index / delete
    """
    from backend.apps.doc.search.signals import index_document_now, delete_document_now
    if action == "delete":
        delete_document_now(doc_id)
        return "deleted"
    from backend.apps.doc.models import Doc
    doc = Doc.objects.filter(pk=doc_id).first()
    if doc is None:
        delete_document_now(doc_id)
        return "missing"
    if doc.is_deleted or doc.status != 1:
        delete_document_now(doc_id)
        return "deleted"
    index_document_now(doc)
    return "indexed"
