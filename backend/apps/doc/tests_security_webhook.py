"""WebHook 安全回归测试（P0-6）。"""
import time
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from backend.apps.doc.models import Doc, DocPermission
from backend.apps.doc.outbound import OutboundURLValidationError, validate_outbound_url
from backend.apps.doc.webhook.engine import (
    WebHookConfig as EngineConfig, WebHookEngine, WebHookEvent, build_payload,
)
from backend.apps.doc.webhook.models import WebHookConfig
from backend.tasks.webhook import _config_can_receive, enqueue_event


class WebhookSecurityTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # 避免文档保存时的后台搜索线程与测试事务争用 SQLite
        from django.db.models.signals import post_save, post_delete
        from backend.apps.doc.search.signals import on_doc_saved, on_doc_deleted
        post_save.disconnect(on_doc_saved, sender=Doc)
        post_delete.disconnect(on_doc_deleted, sender=Doc)

    @classmethod
    def tearDownClass(cls):
        from django.db.models.signals import post_save, post_delete
        from backend.apps.doc.search.signals import on_doc_saved, on_doc_deleted
        post_save.connect(on_doc_saved, sender=Doc)
        post_delete.connect(on_doc_deleted, sender=Doc)
        super().tearDownClass()

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.root = User.objects.create_superuser('hookroot', 'hookroot@example.com', 'pass123456')
        self.alice = User.objects.create_user('hookalice', 'a@example.com', 'pass123456')
        self.bob = User.objects.create_user('hookbob', 'b@example.com', 'pass123456')
        self.private_doc = Doc.objects.create(
            name='private', pre_content='x', content='', create_user=self.alice,
            is_public=False, status=1,
        )
        self.public_doc = Doc.objects.create(
            name='public', pre_content='x', content='', create_user=self.alice,
            is_public=True, status=1,
        )

    def test_private_loopback_urls_are_rejected(self):
        for url in ('http://127.0.0.1/hook', 'http://localhost/hook',
                    'http://169.254.169.254/latest/meta-data', 'http://[::1]/'):
            with self.assertRaises(OutboundURLValidationError):
                validate_outbound_url(url)

    def test_public_url_and_private_opt_in(self):
        with patch('socket.getaddrinfo', return_value=[
            (2, 1, 6, '', ('93.184.216.34', 80)),
        ]):
            self.assertEqual(
                validate_outbound_url('http://example.com/hook'), 'http://example.com/hook'
            )
        with override_settings(ALLOW_PRIVATE_OUTBOUND=True):
            self.assertEqual(
                validate_outbound_url('http://127.0.0.1/hook'), 'http://127.0.0.1/hook'
            )

    def test_config_create_rejects_private_url(self):
        self.client.force_login(self.alice)
        resp = self.client.post(
            '/api/webhook/configs/create/',
            data={'name': 'evil', 'url': 'http://127.0.0.1:8080/x', 'events': ['doc.created']},
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(WebHookConfig.objects.filter(name='evil').exists())

    def test_webhook_receiver_scope_requires_doc_permission(self):
        cfg = WebHookConfig.objects.create(
            name='bob-hook', url='http://example.com/hook', events=['doc.updated'],
            created_by=self.bob,
        )
        self.assertFalse(_config_can_receive(cfg, 'doc.updated', {'id': self.private_doc.id}))
        self.assertTrue(_config_can_receive(cfg, 'doc.updated', {'id': self.public_doc.id}))
        DocPermission.objects.create(
            doc=self.private_doc, target_type='user', target_id=self.bob.id,
            permission='view', granted_by=self.alice,
        )
        from backend.apps.doc.services import PermissionService
        PermissionService.invalidate_cache(self.private_doc.id)
        self.assertTrue(_config_can_receive(cfg, 'doc.updated', {'id': self.private_doc.id}))
        # 未订阅的事件不接收
        self.assertFalse(_config_can_receive(cfg, 'doc.created', {'id': self.private_doc.id}))

    def test_enqueue_event_never_blocks_and_uses_task(self):
        WebHookConfig.objects.create(
            name='hook', url='http://example.com/hook', events=['doc.created'],
            created_by=self.alice,
        )
        with patch('backend.tasks.webhook.dispatch_webhook_event.apply_async') as mocked_delay:
            start = time.monotonic()
            enqueue_event('doc.created', {'id': self.private_doc.id})
            elapsed = time.monotonic() - start
        self.assertLess(elapsed, 1.0)
        mocked_delay.assert_called_once()

    def test_enqueue_event_falls_back_to_background_thread_without_broker(self):
        WebHookConfig.objects.create(
            name='hook-local', url='http://example.com/hook', events=['doc.created'],
            created_by=self.alice,
        )
        import threading
        with patch('backend.tasks.webhook.dispatch_webhook_event.apply_async',
                   side_effect=ConnectionError('no broker')), \
                patch('backend.tasks.webhook._dispatch_local') as local, \
                patch('backend.tasks.webhook.threading.Thread') as thread_cls:
            enqueue_event('doc.created', {'id': self.private_doc.id})
        local.assert_not_called()
        thread_cls.assert_called_once()
        _, kwargs = thread_cls.call_args
        self.assertTrue(kwargs.get('daemon'))

    def test_delivery_failure_does_not_sleep_in_execution_path(self):
        with override_settings(ALLOW_PRIVATE_OUTBOUND=True):
            cfg = EngineConfig(
                id='1', name='hook', url='http://127.0.0.1:6553/hook',
                events=['doc.updated'], is_enabled=True,
            )
            engine = WebHookEngine(get_configs=lambda: [], on_delivery=lambda d: None,
                                   request_timeout=1)
            payload = build_payload(WebHookEvent.DOC_UPDATED, {'id': 1})
            import requests
            with patch.object(requests, 'post', side_effect=requests.ConnectionError('down')) as post:
                start = time.monotonic()
                delivery = engine._deliver_one(cfg, WebHookEvent.DOC_UPDATED, payload)
                elapsed = time.monotonic() - start
            self.assertFalse(delivery.success)
            self.assertEqual(post.call_count, 1)
            self.assertLess(elapsed, 1.0)
            # 不应递归重试（否则 mock 调用会 >1 次且耗时 >= 60s）
