"""v2 Django REST API 对象级授权回归测试（P0-3）。"""
from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from backend.apps.doc.models_v2 import (
    IspAttachment, IspComment, IspDocPermission, IspDocument,
)


@override_settings(ENABLE_V2_API=True)
class V2ApiAuthorizationTests(TestCase):
    def setUp(self):
        # 满足 SetupCheckMiddleware：系统需要已安装（存在超管）
        self.root = User.objects.create_superuser('v2root', 'v2root@example.com', 'pass123456')
        self.owner = User.objects.create_user('v2owner', 'v2owner@example.com', 'pass123456')
        self.other = User.objects.create_user('v2other', 'v2other@example.com', 'pass123456')
        self.private_doc = IspDocument.objects.create(
            title='v2-private', content='secret', content_plain='secret',
            created_by=self.owner, is_public=False, status=1,
        )
        self.public_doc = IspDocument.objects.create(
            title='v2-public', content='public', content_plain='public',
            created_by=self.owner, is_public=True, status=1,
        )
        IspComment.objects.create(
            document=self.private_doc, content='private comment', created_by=self.owner
        )
        IspDocPermission.objects.create(
            document=self.private_doc, target_type='user', target_id=self.other.id,
            permission='view', granted_by=self.owner,
        )
        self.private_attachment = IspAttachment.objects.create(
            document=self.private_doc, file_name='secret.txt', storage_key='att/secret.txt',
            uploaded_by=self.owner,
        )
        self.other_attachment = IspAttachment.objects.create(
            document=None, file_name='other.txt', storage_key='att/other.txt',
            uploaded_by=self.other,
        )

    def test_doc_list_and_detail_respect_visibility(self):
        # 先移除 setUp 中的 view 授权：私有文档不可见
        IspDocPermission.objects.filter(document=self.private_doc, target_id=self.other.id).delete()
        self.client.force_login(self.other)
        listing = self.client.get('/api/v2/documents/')
        self.assertEqual(listing.status_code, 200)
        ids = {item['id'] for item in listing.json()['items']}
        self.assertNotIn(str(self.private_doc.id), ids)  # 私有且未授权的不返回
        self.assertIn(str(self.public_doc.id), ids)
        # 被授予 view 权限后可见
        IspDocPermission.objects.create(
            document=self.private_doc, target_type='user', target_id=self.other.id,
            permission='view', granted_by=self.owner,
        )
        ids = {item['id'] for item in self.client.get('/api/v2/documents/').json()['items']}
        self.assertIn(str(self.private_doc.id), ids)
        self.assertEqual(
            self.client.get(f'/api/v2/documents/{self.private_doc.id}/').status_code, 200
        )

    def test_unauthorized_user_cannot_read_private_doc_or_comments(self):
        stranger = User.objects.create_user('v2stranger', 's@example.com', 'pass123456')
        IspDocPermission.objects.filter(document=self.private_doc).delete()
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(f'/api/v2/documents/{self.private_doc.id}/').status_code, 404)
        self.assertEqual(self.client.get(f'/api/v2/documents/{self.private_doc.id}/comments/').status_code, 404)
        # 也不能给私有文档发评论
        resp = self.client.post(
            f'/api/v2/documents/{self.private_doc.id}/comments/create/',
            data={'content': 'hack'}, content_type='application/json',
        )
        self.assertEqual(resp.status_code, 404)
        # 看不到私有文档的权限列表
        self.assertEqual(self.client.get(f'/api/v2/documents/{self.private_doc.id}/permissions/').status_code, 403)
        # 不能编辑/删除他人文档
        self.assertEqual(
            self.client.put(
                f'/api/v2/documents/{self.private_doc.id}/update/',
                data={'title': 'hacked'}, content_type='application/json',
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(f'/api/v2/documents/{self.private_doc.id}/delete/').status_code, 403
        )
        # 即使被授予 edit 权限，也不能撤销/管理权限（需要 admin）
        perm = IspDocPermission.objects.create(
            document=self.private_doc, target_type='user', target_id=stranger.id,
            permission='edit', granted_by=self.owner,
        )
        resp = self.client.delete(f'/api/v2/documents/{self.private_doc.id}/permissions/{perm.id}/revoke/')
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(IspDocPermission.objects.filter(pk=perm.id).exists())

    def test_edit_and_admin_permissions(self):
        editor = User.objects.create_user('v2editor', 'e@example.com', 'pass123456')
        IspDocPermission.objects.create(
            document=self.private_doc, target_type='user', target_id=editor.id,
            permission='edit', granted_by=self.owner,
        )
        self.client.force_login(editor)
        resp = self.client.put(
            f'/api/v2/documents/{self.private_doc.id}/update/',
            data={'title': 'edited-by-grant'}, content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        # edit 不能管理权限/删除
        self.assertEqual(self.client.get(f'/api/v2/documents/{self.private_doc.id}/permissions/').status_code, 403)

    def test_attachment_list_scoped(self):
        self.client.force_login(self.other)
        # setUp 已授予 view：通过文档接口可以拿到附件
        self.assertEqual(
            self.client.get(f'/api/v2/documents/{self.private_doc.id}/attachments/').status_code, 200
        )
        # 撤销授权后：附件列表不再泄露，文档附件接口按不存在处理
        IspDocPermission.objects.filter(document=self.private_doc, target_id=self.other.id).delete()
        resp = self.client.get('/api/v2/attachments/')
        self.assertEqual(resp.status_code, 200)
        names = {item['file_name'] for item in resp.json()['items']}
        self.assertIn('other.txt', names)
        self.assertNotIn('secret.txt', names)  # 私有文档附件不应泄露
        self.assertEqual(
            self.client.get(f'/api/v2/documents/{self.private_doc.id}/attachments/').status_code, 404
        )


class V2ApiDisabledTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_superuser('v2disabledroot', 'v2d@example.com', 'pass123456')

    def test_v2_routes_disabled_by_default(self):
        self.client.force_login(self.root)
        resp = self.client.get('/api/v2/documents/')
        self.assertEqual(resp.status_code, 404)
        self.assertIn('禁用', resp.json().get('error', ''))
