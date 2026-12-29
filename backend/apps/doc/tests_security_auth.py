"""第三方登录账号绑定安全回归测试（P0-1）。"""
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from backend.apps.doc.auth.base import AuthResult, OAuthUserInfo
from backend.apps.doc.models_v2 import IspOAuthBinding


def _result(provider='oidc', uid='sub-1', username='admin',
            email='admin@example.com', nickname='attacker'):
    return AuthResult(user_info=OAuthUserInfo(
        provider=provider,
        provider_uid=uid,
        username=username,
        nickname=nickname,
        email=email,
    ))


class OAuthBindingSecurityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'pass')
        self.alice = User.objects.create_user('alice', 'alice@example.com', 'pass')

    def _set_state(self, provider='oidc', state='state-123'):
        session = self.client.session
        session[f'oauth_state_{provider}'] = state
        session.save()

    def _callback(self, provider='oidc', result=None):
        self._set_state(provider)
        with patch('backend.apps.doc.auth.views.get_enabled_backends', return_value=[provider]), \
                patch('backend.apps.doc.auth.views.get_auth_backend') as mocked:
            mocked.return_value.authenticate.return_value = result or _result()
            return self.client.get(
                f'/auth/{provider}/callback/', {'code': 'code', 'state': 'state-123'}
            )

    def test_oauth_callback_does_not_link_by_username_or_email(self):
        resp = self._callback()
        self.assertEqual(resp.status_code, 302)
        # 绝不能登录成已存在的 admin / alice
        self.assertNotEqual(
            int(self.client.session['_auth_user_id']), self.admin.pk
        )
        new_user = User.objects.exclude(pk__in=[self.admin.pk, self.alice.pk]).get()
        self.assertEqual(new_user.username, 'admin_1')
        self.assertFalse(new_user.is_superuser)
        self.assertEqual(int(self.client.session['_auth_user_id']), new_user.pk)
        binding = IspOAuthBinding.objects.get(provider='oidc', provider_user_id='sub-1')
        self.assertEqual(binding.user_id, new_user.pk)

    def test_existing_binding_logs_in_bound_user(self):
        IspOAuthBinding.objects.create(
            user=self.alice, provider='oidc', provider_user_id='sub-1'
        )
        resp = self._callback()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(int(self.client.session['_auth_user_id']), self.alice.pk)
        self.assertEqual(User.objects.count(), 2)

    def test_inactive_bound_user_cannot_login(self):
        self.alice.is_active = False
        self.alice.save(update_fields=['is_active'])
        IspOAuthBinding.objects.create(
            user=self.alice, provider='oidc', provider_user_id='sub-1'
        )
        resp = self._callback()
        self.assertEqual(resp.status_code, 403)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_disabled_provider_rejected(self):
        with patch('backend.apps.doc.auth.views.get_enabled_backends', return_value=[]):
            resp = self.client.get('/auth/oidc/login/')
        self.assertEqual(resp.status_code, 400)

    def test_ldap_form_does_not_link_by_username_or_email(self):
        with patch('backend.apps.doc.auth.views.get_enabled_backends', return_value=['ldap']), \
                patch('backend.apps.doc.auth.views.get_auth_backend') as mocked:
            mocked.return_value.authenticate.return_value = _result(
                provider='ldap', uid='ldap:uid=admin,dc=example,dc=com'
            )
            resp = self.client.post(
                '/auth/ldap/login/form/',
                data=json.dumps({'username': 'admin', 'password': 'whatever'}),
                content_type='application/json',
            )
        self.assertEqual(resp.status_code, 200)
        self.assertNotEqual(int(self.client.session['_auth_user_id']), self.admin.pk)
        new_user = User.objects.exclude(pk__in=[self.admin.pk, self.alice.pk]).get()
        self.assertFalse(new_user.is_superuser)
        self.assertEqual(int(self.client.session['_auth_user_id']), new_user.pk)

    def test_wecom_sso_does_not_link_by_username(self):
        with patch('backend.apps.doc.auth.views.get_enabled_backends', return_value=['wecom']), \
                patch('backend.apps.doc.auth.views.get_auth_backend') as mocked:
            mocked.return_value.authenticate_sso.return_value = _result(
                provider='wecom', uid='wecom:corp:attacker'
            )
            resp = self.client.get('/auth/wecom/sso/', {'code': 'code'})
        self.assertEqual(resp.status_code, 302)
        self.assertNotEqual(int(self.client.session['_auth_user_id']), self.admin.pk)
        new_user = User.objects.exclude(pk__in=[self.admin.pk, self.alice.pk]).get()
        self.assertFalse(new_user.is_superuser)
