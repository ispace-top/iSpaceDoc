"""FastAPI v2 文档接口鉴权回归测试（P0-2）。"""
import os
from unittest.mock import AsyncMock, patch

from django.contrib.auth.models import User
from django.test import TransactionTestCase
from fastapi.testclient import TestClient

from backend.apps.doc.models_v2 import IspDocument

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-fastapi-tests-0123456789")
os.environ.setdefault("ISDOC_CONFIG", "config.ini")

from backend.fastapi_app import config as fastapi_config  # noqa: E402
from backend.fastapi_app.auth import create_access_token  # noqa: E402
from backend.fastapi_app.main import app  # noqa: E402


class FastAPIDocumentSecurityTests(TransactionTestCase):
    def setUp(self):
        self.owner = User.objects.create_user('owner', 'owner@example.com', 'pass123456')
        self.other = User.objects.create_user('other', 'other@example.com', 'pass123456')
        self.private_doc = IspDocument.objects.create(
            title='private-doc', content='TOP SECRET', content_plain='TOP SECRET',
            created_by=self.owner, is_public=False, status=1,
        )
        self.public_doc = IspDocument.objects.create(
            title='public-doc', content='public', content_plain='public',
            created_by=self.owner, is_public=True, status=1,
        )
        self.draft_doc = IspDocument.objects.create(
            title='draft-doc', content='draft', content_plain='draft',
            created_by=self.owner, is_public=True, status=0,
        )

    def _client(self):
        return TestClient(app)

    def test_anonymous_cannot_list_or_read_documents(self):
        with patch.object(fastapi_config.settings, 'secret_key', 's' * 48), \
                patch('backend.fastapi_app.main.check_db_connection',
                      new=AsyncMock(return_value=True)), \
                self._client() as client:
            self.assertEqual(client.get('/api/documents/').status_code, 401)
            self.assertEqual(
                client.get(f'/api/documents/{self.private_doc.id}/').status_code, 401
            )
            self.assertEqual(
                client.get(f'/api/documents/{self.public_doc.id}/').status_code, 401
            )

    def test_login_and_visibility_filtering(self):
        with patch.object(fastapi_config.settings, 'secret_key', 's' * 48), \
                patch('backend.fastapi_app.main.check_db_connection',
                      new=AsyncMock(return_value=True)), \
                self._client() as client:
            resp = client.post('/api/auth/login/', json={
                'username': 'other', 'password': 'pass123456'
            })
            self.assertEqual(resp.status_code, 200, resp.text)
            token = resp.json()['access_token']
            headers = {'Authorization': f'Bearer {token}'}

            listing = client.get('/api/documents/', headers=headers)
            self.assertEqual(listing.status_code, 200)
            ids = {item['id'] for item in listing.json()['items']}
            self.assertIn(str(self.public_doc.id), ids)
            self.assertNotIn(str(self.private_doc.id), ids)
            self.assertNotIn(str(self.draft_doc.id), ids)

            # 他人私有文档/草稿按不存在处理
            self.assertEqual(
                client.get(f'/api/documents/{self.private_doc.id}/', headers=headers).status_code,
                404,
            )
            self.assertEqual(
                client.get(f'/api/documents/{self.draft_doc.id}/', headers=headers).status_code,
                404,
            )
            self.assertEqual(
                client.get(f'/api/documents/{self.public_doc.id}/', headers=headers).status_code,
                200,
            )

    def test_owner_can_read_own_private_document(self):
        with patch.object(fastapi_config.settings, 'secret_key', 's' * 48), \
                patch('backend.fastapi_app.main.check_db_connection',
                      new=AsyncMock(return_value=True)), \
                self._client() as client:
            token = client.post('/api/auth/login/', json={
                'username': 'owner', 'password': 'pass123456'
            }).json()['access_token']
            resp = client.get(
                f'/api/documents/{self.private_doc.id}/',
                headers={'Authorization': f'Bearer {token}'},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()['title'], 'private-doc')

    def test_inactive_user_token_rejected(self):
        token = create_access_token(user_id=self.other.id, username=self.other.username)
        self.other.is_active = False
        self.other.save(update_fields=['is_active'])
        with patch.object(fastapi_config.settings, 'secret_key', 's' * 48), \
                patch('backend.fastapi_app.main.check_db_connection',
                      new=AsyncMock(return_value=True)), \
                self._client() as client:
            resp = client.get('/api/documents/', headers={'Authorization': f'Bearer {token}'})
            self.assertEqual(resp.status_code, 401)

    def test_refuses_to_start_with_weak_secret(self):
        with patch.object(fastapi_config.settings, 'secret_key', ''):
            with self.assertRaises(RuntimeError):
                with self._client():
                    pass
