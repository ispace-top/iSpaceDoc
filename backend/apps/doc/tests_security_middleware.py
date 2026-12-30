"""安全响应头与同源守卫中间件测试。"""
from django.contrib.auth.models import User
from django.test import TestCase


class SecurityMiddlewareTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_superuser('mwroot', 'mwroot@example.com', 'pass123456')
        self.user = User.objects.create_user('mwuser', 'mwuser@example.com', 'pass123456')

    def test_security_headers_present(self):
        resp = self.client.get('/login/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(resp['Referrer-Policy'], 'same-origin')
        self.assertIn("frame-ancestors 'self'", resp['Content-Security-Policy'])
        self.assertIn("object-src 'none'", resp['Content-Security-Policy'])
        self.assertIn("script-src-attr 'unsafe-inline'", resp['Content-Security-Policy'])

    def test_csp_nonce_matches_inline_scripts(self):
        import re
        resp = self.client.get('/login/')
        csp = resp['Content-Security-Policy']
        m = re.search(r"script-src 'self' 'nonce-([^']+)'", csp)
        self.assertIsNotNone(m, csp)
        nonce = m.group(1)
        body = resp.content.decode('utf-8')
        self.assertIn(f'nonce="{nonce}"', body)
        # script-src 中不再允许 unsafe-inline（内联事件单独由 script-src-attr 控制）
        self.assertNotIn("script-src 'self' 'unsafe-inline'", csp)

    def test_cross_origin_write_rejected_even_if_csrf_exempt(self):
        self.client.force_login(self.user)
        # /files/attachments/ 是 csrf_exempt 的 Cookie 会话接口
        resp = self.client.post(
            '/files/attachments/', data={'types': '999'},
            HTTP_ORIGIN='https://evil.example',
        )
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(
            '/files/attachments/', data={'types': '999'},
            HTTP_REFERER='https://evil.example/phish',
        )
        self.assertEqual(resp.status_code, 403)

    def test_same_origin_and_token_requests_not_blocked(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            '/files/attachments/', data={'types': '999'},
            HTTP_ORIGIN='http://testserver',
        )
        self.assertNotEqual(resp.status_code, 403)
        resp = self.client.post(
            '/files/attachments/', data={'types': '999'},
            HTTP_ORIGIN='https://evil.example',
            HTTP_AUTHORIZATION='Token api-token',
        )
        self.assertNotEqual(resp.status_code, 403)

    def test_admin_pages_redirect_to_shell_but_spa_fragments_are_served(self):
        """后台直接访问应收口到 SPA 外壳；SPA 片段请求必须跳过重定向。"""
        self.client.force_login(self.root)
        resp = self.client.get('/admin/documents/')
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp['Location'].startswith('/admin/dashboard/?page='))

        resp = self.client.get('/admin/documents/', HTTP_X_ADMIN_FRAGMENT='1')
        self.assertEqual(resp.status_code, 200)

        # 后台外壳本身、API 和认证辅助页不能被重定向。
        self.assertEqual(self.client.get('/admin/dashboard/').status_code, 200)
        self.assertEqual(self.client.get('/admin/api/audit-logs/').status_code, 200)
