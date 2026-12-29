"""WebHook 异步投递任务。

- 信号只负责发现存在启用的 WebHook 后投递任务，不在请求线程里做任何 HTTP 请求；
- 任务按文档权限过滤接收者（配置创建者必须能访问该文档）；
- 失败重试由 Celery 调度（1min → 5min → 15min），不阻塞 Web 请求。
"""
import logging
import threading
import time

from django.db import close_old_connections
from celery import shared_task
from celery.utils.log import get_task_logger

logger = get_task_logger(__name__)

# 与 WebHookEngine 保持一致的退避策略
RETRY_DELAYS = [60, 300, 900]


def _config_can_receive(config, event_value: str, data: dict) -> bool:
    """配置创建者是否有权接收该事件对应的文档。"""
    user = getattr(config, "created_by", None)
    if user is None or not user.is_active:
        return False
    if event_value not in (config.events or []):
        return False
    if user.is_superuser:
        return True

    if event_value.startswith("doc."):
        doc_id = data.get("id")
    elif event_value.startswith("comment."):
        doc_id = data.get("doc_id")
    else:
        # user.* 等全局事件仅超管接收
        return False
    if not doc_id:
        return False

    from backend.apps.doc.models import Doc
    from backend.apps.doc.services import PermissionService

    doc = Doc.objects.filter(pk=doc_id).first()
    if doc is None:
        return False
    if doc.create_user_id == user.id:
        return True
    return PermissionService.get_effective_permission(user, doc) is not None


@shared_task
def dispatch_webhook_event(event_value: str, data: dict):
    """按权限范围展开事件到每个订阅配置，再逐条异步投递。"""
    from backend.apps.doc.webhook.engine import WebHookEvent
    from backend.apps.doc.webhook.models import WebHookConfig

    try:
        WebHookEvent(event_value)
    except ValueError:
        logger.warning("忽略未知 WebHook 事件: %s", event_value)
        return 0

    configs = WebHookConfig.objects.filter(is_enabled=True).select_related("created_by")
    count = 0
    for cfg in configs:
        if not _config_can_receive(cfg, event_value, data):
            continue
        deliver_webhook_event.delay(cfg.pk, event_value, data)
        count += 1
    return count


def _deliver_webhook_attempt(config_id: int, event_value: str, data: dict,
                             attempt: int = 1):
    """执行一次投递并落库；返回 delivery 对象或字符串状态。"""
    from backend.apps.doc.webhook.engine import (
        WebHookConfig as EngineConfig, WebHookEngine, WebHookEvent, build_payload,
    )
    from backend.apps.doc.webhook.models import WebHookConfig, WebHookDelivery

    cfg = (
        WebHookConfig.objects.filter(pk=config_id, is_enabled=True)
        .select_related("created_by").first()
    )
    if cfg is None or cfg.created_by is None or not cfg.created_by.is_active:
        return "skipped"
    if not _config_can_receive(cfg, event_value, data):
        logger.info("WebHook 配置 %s 无权接收事件 %s，跳过", config_id, event_value)
        return "forbidden"

    event = WebHookEvent(event_value)
    payload = build_payload(event, data)
    engine_cfg = EngineConfig(
        id=str(cfg.id), name=cfg.name, url=cfg.url, events=cfg.events,
        secret=cfg.secret, is_enabled=cfg.is_enabled,
    )
    engine = WebHookEngine(
        get_configs=lambda: [], on_delivery=lambda delivery: None, request_timeout=10,
    )
    delivery = engine._deliver_one(engine_cfg, event, payload, attempt=attempt)
    WebHookDelivery.objects.create(
        config_id=cfg.pk,
        event=delivery.event,
        target_url=delivery.target_url,
        request_body=delivery.request_body,
        response_status=delivery.response_status,
        response_body=delivery.response_body,
        success=delivery.success,
        duration_ms=delivery.duration_ms,
        attempt=delivery.attempt,
    )
    return delivery


@shared_task(bind=True, max_retries=3)
def deliver_webhook_event(self, config_id: int, event_value: str, data: dict):
    """单条 WebHook 投递（每次尝试都会留下投递记录）。"""
    attempt = (self.request.retries or 0) + 1
    delivery = _deliver_webhook_attempt(config_id, event_value, data, attempt=attempt)
    if isinstance(delivery, str):
        return delivery
    if not delivery.success and self.request.retries < self.max_retries:
        delay = RETRY_DELAYS[min(self.request.retries, len(RETRY_DELAYS) - 1)]
        logger.info(
            "WebHook 投递失败，%ss 后重试 (%s/%s) config=%s",
            delay, attempt, self.max_retries + 1, config_id,
        )
        raise self.retry(countdown=delay)
    return "ok" if delivery.success else "failed"


def _dispatch_local(event_value: str, data: dict) -> None:
    """无 Celery/Redis 时的后台线程降级：不阻塞请求，按同样退避策略重试。"""
    try:
        from backend.apps.doc.webhook.engine import WebHookEvent
        from backend.apps.doc.webhook.models import WebHookConfig

        try:
            WebHookEvent(event_value)
        except ValueError:
            logger.warning("忽略未知 WebHook 事件: %s", event_value)
            return
        configs = WebHookConfig.objects.filter(is_enabled=True).select_related("created_by")
        for cfg in configs:
            if not _config_can_receive(cfg, event_value, data):
                continue
            for attempt in range(1, len(RETRY_DELAYS) + 2):
                try:
                    close_old_connections()
                    delivery = _deliver_webhook_attempt(
                        cfg.pk, event_value, data, attempt=attempt
                    )
                except Exception:
                    logger.exception("WebHook 本地降级投递异常 config=%s", cfg.pk)
                    delivery = None
                if isinstance(delivery, str):
                    break
                if delivery is not None and delivery.success:
                    break
                if attempt <= len(RETRY_DELAYS):
                    time.sleep(RETRY_DELAYS[attempt - 1])
    except Exception:
        logger.exception("WebHook 本地降级分发失败 event=%s", event_value)
    finally:
        close_old_connections()


def enqueue_event(event_value: str, data: dict) -> None:
    """信号入口：仅当存在启用的 WebHook 且 broker 可用时投递任务。

    任何异常都只记录日志，绝不影响文档保存等主流程。
    """
    try:
        from backend.apps.doc.webhook.models import WebHookConfig
        if not WebHookConfig.objects.filter(is_enabled=True).exists():
            return
        # retry=False：broker 不可用时立即失败并记录日志，不阻塞文档保存请求
        dispatch_webhook_event.apply_async(args=[event_value, data], retry=False)
    except Exception:
        # Celery/Redis 不可用（如轻量单容器模式）：退化为后台线程投递，仍不阻塞请求
        logger.warning("WebHook 事件入队失败，降级为后台线程投递 event=%s", event_value)
        try:
            threading.Thread(
                target=_dispatch_local, args=(event_value, data), daemon=True,
            ).start()
        except Exception:
            logger.exception("WebHook 后台线程降级失败 event=%s", event_value)
