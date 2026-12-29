"""P1 修复回归测试：访问密码、分享口令、旧 API、URL 抓取、分片上传、格式化鉴权。"""
import io
import os
import tempfile
import zipfile
from unittest.mock import patch

from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings

from backend.apps.api.models import UserToken
from backend.apps.doc.access_control import hash_secret
from backend.apps.doc.models import Doc, DocShare


class _NoSearchSignalMixin:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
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


class AccessPasswordTests(_NoSearchSignalMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.root = User.objects.create_superuser('p1root', 'root@example.com', 'pass123456')
        self.owner = User.objects.create_user('p1owner', 'owner@example.com', 'pass123456')
        self.visitor = User.objects.create_user('p1visitor', 'visitor@example.com', 'pass123456')
        self.doc = Doc.objects.create(
            name='protected-doc', pre_content='protected markdown', content='protected html',
            create_user=self.owner, is_public=True, status=1,
        )
        from backend.apps.doc.access_control import set_doc_access_password
        set_doc_access_password(self.doc, 'open-sesame')
        self.doc.save(update_fields=['access_password'])

    def test_public_doc_requires_password(self):
        resp = self.client.get(f'/pages/{self.doc.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '该文档需要访问密码')
        self.assertNotContains(resp, 'protected markdown')

    def test_wrong_password_rejected_and_right_password_unlocks(self):
        url = f'/documents/{self.doc.id}/unlock/'
        resp = self.client.post(url, {'password': 'wrong'})
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(url, {'password': 'open-sesame'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], f'/pages/{self.doc.id}/')
        resp = self.client.get(f'/pages/{self.doc.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'protected markdown')

    def test_owner_bypasses_password(self):
        self.client.force_login(self.owner)
        resp = self.client.get(f'/pages/{self.doc.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'protected markdown')

    def test_access_password_is_hashed_and_not_returned(self):
        self.client.force_login(self.owner)
        resp = self.client.get(f'/api/docs/{self.doc.id}/access/')
        data = resp.json()['data']
        self.assertTrue(data['has_access_password'])
        self.assertNotIn('access_password', data)
        self.assertTrue(check_password('open-sesame', self.doc.access_password))
        # 更新密码：存储为哈希且旧会话解锁失效
        resp = self.client.post(
            f'/api/docs/{self.doc.id}/access/',
            data={'is_public': True, 'access_password': 'new-secret'},
            content_type='application/json',
        )
        self.assertEqual(resp.json()['code'], 0)
        self.doc.refresh_from_db()
        self.assertNotEqual(self.doc.access_password, 'new-secret')
        self.assertTrue(check_password('new-secret', self.doc.access_password))
        # 清空密码
        self.client.post(
            f'/api/docs/{self.doc.id}/access/',
            data={'is_public': True, 'access_password': ''},
            content_type='application/json',
        )
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.access_password, '')


class ShareSecurityTests(_NoSearchSignalMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.root = User.objects.create_superuser('sharep1root', 'sproot@example.com', 'pass123456')
        self.owner = User.objects.create_user('sharep1owner', 'spowner@example.com', 'pass123456')
        self.doc = Doc.objects.create(
            name='share-doc', pre_content='shared markdown', content='shared html',
            create_user=self.owner, is_public=False, status=1,
        )
        self.client.force_login(self.owner)

    def test_share_token_is_random_and_value_hashed(self):
        resp = self.client.post('/shared-links/create/', {
            'doc_id': self.doc.id, 'share_type': '1', 'share_value': '1234',
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.json()['data']
        token = data['doc']
        self.assertGreaterEqual(len(token), 32)
        share = DocShare.objects.get(token=token)
        self.assertNotEqual(share.share_value, '1234')
        self.assertTrue(check_password('1234', share.share_value))
        # 旧的可预测 token 无法访问
        import hashlib
        old_token = hashlib.md5(f'{self.doc.id}_{self.owner.username}'.encode()).hexdigest()
        self.assertFalse(DocShare.objects.filter(token=old_token).exists())
        resp = self.client.get(f'/shared-links/create/?token={old_token}')
        self.assertNotContains(resp, 'shared markdown')

    def test_private_share_requires_pin_and_uses_session(self):
        from backend.apps.doc.views import _upsert_doc_share
        share = _upsert_doc_share(self.doc, 1, '5678')
        self.client.logout()
        resp = self.client.get(f'/shared-links/create/?token={share.token}')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/shared-links/verify/', resp['Location'])
        check_url = f'/shared-links/verify/?surl={share.token}'
        resp = self.client.post(check_url, {'share_value': 'wrong'})
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(check_url, {'share_value': '5678'})
        self.assertEqual(resp.status_code, 302)
        resp = self.client.get(f'/shared-links/create/?token={share.token}')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'shared markdown')
        # 不再下发包含明文口令的 cookie
        self.assertNotIn(f'sharedoc-{share.token}', resp.cookies)

    def test_resharing_invalidates_previous_token(self):
        from backend.apps.doc.views import _upsert_doc_share
        first = _upsert_doc_share(self.doc, 1, '1111')
        old_token = first.token
        second = _upsert_doc_share(self.doc, 1, '2222')
        self.assertNotEqual(old_token, second.token)
        self.assertFalse(DocShare.objects.filter(token=old_token, is_enable=True).exists())
        self.client.logout()
        resp = self.client.get(f'/shared-links/create/?token={old_token}')
        self.assertNotContains(resp, 'shared markdown')


class LegacyApiSecurityTests(_NoSearchSignalMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.root = User.objects.create_superuser('legacyroot', 'lroot@example.com', 'pass123456')
        self.user = User.objects.create_user('legacyuser', 'luser@example.com', 'pass123456')

    def test_token_is_random_and_accepted_via_header(self):
        self.client.force_login(self.user)
        resp = self.client.post('/api/manage_token/')
        self.assertEqual(resp.status_code, 200)
        token = resp.json()['data']
        self.assertEqual(len(token), 64)
        self.client.logout()
        resp = self.client.get('/api/get_docs/', HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['status'])

    def test_oauth0_rejects_open_redirect_and_future_timestamp(self):
        import hashlib
        token = UserToken.objects.create(user=self.user, token='t' * 64)
        from backend.apps.api.views import _safe_local_redirect
        self.assertFalse(_safe_local_redirect('https://evil.example'))
        self.assertFalse(_safe_local_redirect('//evil.example'))
        self.assertTrue(_safe_local_redirect('/pages/1/'))

        import time
        from urllib.parse import unquote
        from django.urls import reverse
        ts = int(time.time()) + 7200
        randstr = 'nonce-future'
        sig = hashlib.md5(
            f'{randstr}{ts}{self.user.username}{token.token}'.encode()
        ).hexdigest()
        resp = self.client.get('/api/oauth0/', {
            'username': self.user.username, 'timestamp': ts, 'randstr': randstr,
            'hashstr': sig, 'redirecturl': '/pages/1/',
        })
        self.assertNotEqual(resp.status_code, 302)


class UrlUploadAndChunkedTests(_NoSearchSignalMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.root = User.objects.create_superuser('uploadroot', 'uproot@example.com', 'pass123456')
        self.user = User.objects.create_user('uploaduser', 'uuser@example.com', 'pass123456')
        self.other = User.objects.create_user('uploadother', 'uother@example.com', 'pass123456')
        self.tmpdir = tempfile.mkdtemp(prefix='isdoc_upload_test_')
        self._media_override = override_settings(MEDIA_ROOT=self.tmpdir)
        self._media_override.enable()

    def tearDown(self):
        self._media_override.disable()
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_validate_url_blocks_private_networks(self):
        from backend.apps.doc.utils import validate_url
        self.assertFalse(validate_url('http://127.0.0.1/a.png'))
        self.assertFalse(validate_url('http://169.254.169.254/latest/meta-data'))
        self.assertFalse(validate_url('ftp://example.com/a.png'))
        with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 80))]):
            self.assertEqual(validate_url('http://example.com/a.png'), 'http://example.com/a.png')

    def test_chunked_upload_limits_and_ownership(self):
        self.client.force_login(self.user)
        # 禁止后缀
        resp = self.client.post('/api/upload/chunked/init/', {
            'filename': 'malware.exe', 'file_size': 100, 'chunk_size': 65536,
        })
        self.assertEqual(resp.status_code, 400)
        # 分片大小过小
        resp = self.client.post('/api/upload/chunked/init/', {
            'filename': 'a.zip', 'file_size': 100, 'chunk_size': 1024,
        })
        self.assertEqual(resp.status_code, 400)
        # 正常初始化（zip，小文件）
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr('hello.txt', 'hello')
        content = buf.getvalue()
        resp = self.client.post('/api/upload/chunked/init/', {
            'filename': 'a.zip', 'file_size': len(content), 'chunk_size': 65536,
        })
        self.assertEqual(resp.status_code, 200, resp.content)
        upload_id = resp.json()['upload_id']
        from django.core.files.uploadedfile import SimpleUploadedFile
        chunk = SimpleUploadedFile('chunk', content)
        resp = self.client.post(f'/api/upload/chunked/{upload_id}/', {
            'chunk_index': 0, 'file': chunk,
        })
        self.assertEqual(resp.status_code, 200, resp.content)
        # 其他用户不能读取/上传/完成/取消
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(f'/api/upload/chunked/{upload_id}/status/').status_code, 400
        )
        self.assertEqual(
            self.client.post(f'/api/upload/chunked/{upload_id}/abort/').status_code, 400
        )

    @override_settings()
    def test_format_code_requires_login(self):
        resp = self.client.post(
            '/api/format-code/', data={'code': 'x=1', 'language': 'python'},
            content_type='application/json',
        )
        self.assertIn(resp.status_code, (302, 401, 403))


class FormatCodeAuthTests(TestCase):
    def setUp(self):
        from django.core.cache import cache as _cache
        _cache.clear()
        User.objects.create_superuser('fmtroot', 'fmtroot@example.com', 'pass123456')

    def test_format_code_requires_login(self):
        resp = self.client.post(
            '/api/format-code/', data={'code': 'x=1', 'language': 'python'},
            content_type='application/json',
        )
        self.assertIn(resp.status_code, (302, 401, 403))
