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
