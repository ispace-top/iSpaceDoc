"""安装引导安全回归测试（P0-5）。"""
import os
import tempfile
from unittest.mock import patch

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from backend.apps.admin.models import SysConfig


def _payload(username='installer', password='initial-pass-123'):
    return {
        'step1': {'site_name': 'Test Site', 'site_desc': ''},
        'step2': {
            'username': username, 'email': f'{username}@example.com',
            'password': password, 'password2': password,
        },
        'step3': {}, 'step4': {}, 'step5': {},
    }


class SetupInstallerSecurityTests(TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix='isdoc_setup_test_')
        self.marker = os.path.join(self.tmpdir, '.ispace_installed')
        self.override = override_settings(SETUP_TOKEN='setup-secret-token')
        self.override.enable()
        self.patcher = patch(
            'backend.apps.admin.install_state.marker_path', return_value=self.marker
        )
        self.patcher.start()
        self.migrate_patcher = patch(
            'backend.apps.admin.views_setup.call_command'
        )
        self.migrate_patcher.start()

    def tearDown(self):
        self.migrate_patcher.stop()
        self.patcher.stop()
        self.override.disable()

    def test_install_requires_token_and_cannot_be_replayed(self):
        # 无令牌 → 403
        resp = self.client.post(
            '/api/setup/install/', data=_payload(), content_type='application/json'
        )
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(User.objects.filter(is_superuser=True).exists())
        # 错误令牌 → 403
        resp = self.client.post(
            '/api/setup/install/', data=_payload(), content_type='application/json',
            HTTP_X_SETUP_TOKEN='wrong',
        )
        self.assertEqual(resp.status_code, 403)
        # 正确令牌 → 安装成功
        resp = self.client.post(
            '/api/setup/install/', data=_payload(), content_type='application/json',
            HTTP_X_SETUP_TOKEN='setup-secret-token',
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.json()['status'])
        self.assertTrue(User.objects.filter(username='installer', is_superuser=True).exists())
        self.assertTrue(SysConfig.objects.filter(key='ispace_installed').exists())
        # 重放：即使带着正确令牌也拒绝
        resp = self.client.post(
            '/api/setup/install/',
            data=_payload('attacker', 'attacker-pass-123'),
            content_type='application/json', HTTP_X_SETUP_TOKEN='setup-secret-token',
        )
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(User.objects.filter(username='attacker').exists())
        # 安装完成后安装页不可访问
        self.assertEqual(self.client.get('/setup/?token=setup-secret-token').status_code, 404)

    def test_existing_superuser_password_cannot_be_reset(self):
        admin = User.objects.create_superuser('admin', 'admin@example.com', 'old-password-1')
        resp = self.client.post(
            '/api/setup/install/',
            data=_payload('admin', 'new-password-1'),
            content_type='application/json', HTTP_X_SETUP_TOKEN='setup-secret-token',
        )
        self.assertEqual(resp.status_code, 403)
        admin.refresh_from_db()
        self.assertTrue(admin.check_password('old-password-1'))
        self.assertFalse(admin.check_password('new-password-1'))

    def test_existing_non_superuser_is_not_promoted(self):
        user = User.objects.create_user('victim', 'victim@example.com', 'victim-old-pass')
        resp = self.client.post(
            '/api/setup/install/',
            data=_payload('victim', 'attacker-new-pass'),
            content_type='application/json', HTTP_X_SETUP_TOKEN='setup-secret-token',
        )
        self.assertEqual(resp.status_code, 409)
        user.refresh_from_db()
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.check_password('victim-old-pass'))

    def test_setup_page_allows_token_entry_but_api_requires_token(self):
        # 首次访问根路径会被重定向到 /setup/（无令牌），页面必须提供令牌输入框而不是 403 死路
        resp = self.client.get('/setup/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="setup_token"')
        self.assertNotContains(resp, 'setup-secret-token')
        # 错误令牌仍可打开页面并在步骤1提示，但 API 调用必须被拒绝
        resp = self.client.get('/setup/?token=wrong')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="setup_token"')
        self.assertEqual(self.client.get('/setup/?token=setup-secret-token').status_code, 200)
        resp = self.client.post(
            '/api/setup/check/', data={'step': 1, 'data': {'site_name': 'x'}},
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(
            '/api/setup/check/', data={'step': 1, 'data': {'site_name': 'x'}},
            content_type='application/json', HTTP_X_SETUP_TOKEN='setup-secret-token',
        )
        self.assertEqual(resp.status_code, 200)
