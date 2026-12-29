"""搜索建议/自动补全。

基于 SearchBackend.suggest() 提供前缀搜索建议。
当搜索后端不支持 suggest 时，使用简单的基于搜索的降级方案。
"""
import logging

from backend.apps.doc.search.backends.config import get_search

logger = logging.getLogger(__name__)


def suggest(prefix: str, limit: int = 5, filters: dict | None = None) -> list[str]:
    """获取搜索建议。

    搜索建议同样受文档可见性约束：只有没有可见性限制（如超管）时才使用
    后端 completion suggester；否则统一走带权限过滤的搜索接口。
    """
    search = get_search()
    visibility_filtered = bool(
        filters
        and filters.get("viewer_id") is not None
        and not filters.get("viewer_is_superuser")
    )

    if not visibility_filtered:
        try:
            result = search.suggest(prefix, limit=limit)
            if result.suggestions:
                return result.suggestions[:limit]
        except Exception:
            logger.debug("搜索后端 suggest 不可用，降级为搜索匹配")

    # 降级：用前缀搜索获取结果标题（带可见性过滤）
    try:
        result = search.search(
            query=prefix,
            page=1,
            page_size=limit,
            filters=filters or {"status": "published"},
            highlight=False,
        )
        titles = [h.get("title", "") for h in result.hits if h.get("title")]
        return list(dict.fromkeys(titles))[:limit]
    except Exception:
        logger.exception("搜索建议降级方案失败")
        return []
