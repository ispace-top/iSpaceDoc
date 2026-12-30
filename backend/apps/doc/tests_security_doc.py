"""文档核心功能对象级授权回归测试（P0-7）。"""
import os
import tempfile

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from backend.apps.doc.models import (
    Attachment, Doc, DocComment, DocPermission, DocTag, InlineComment, Tag,
)
from backend.apps.doc.services import PermissionService


class DocAuthorizationTests(TestCase):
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

    def setUp(self):
        self.root = User.objects.create_superuser('docroot', 'docroot@example.com', 'pass123456')
        self.owner = User.objects.create_user('docowner', 'do@example.com', 'pass123456')
        self.viewer = User.objects.create_user('docviewer', 'dv@example.com', 'pass123456')
        self.granted = User.objects.create_user('docgranted', 'dg@example.com', 'pass123456')
        self.private = Doc.objects.create(
            name='secret-doc-title', pre_content='secret body', content='secret html',
            create_user=self.owner, is_public=False, status=1,
        )
        self.public = Doc.objects.create(
            name='public-doc', pre_content='public', content='public',
            create_user=self.owner, is_public=True, status=1,
        )
        self.private_comment = DocComment.objects.create(
            doc=self.private, user=self.owner, content='private comment body'
        )
        self.private_inline = InlineComment.objects.create(
            doc=self.private, user=self.owner, content='private inline body',
            anchor_start=0, anchor_end=5, anchor_hash='x', selected_text='secret',
        )
        DocPermission.objects.create(
            doc=self.private, target_type='user', target_id=self.granted.id,
            permission='view', granted_by=self.owner,
        )
        PermissionService.invalidate_cache(self.private.id)
        self.tag = Tag.objects.create(name='secret-tag', create_user=self.owner)
        DocTag.objects.create(tag=self.tag, doc=self.private)

    def test_edit_page_preloads_vditor_icon_sprite_with_nonce(self):
        """Vditor 图标精灵必须以带 nonce 的外部脚本预加载，避免 CSP 拦截无 nonce 内联注入。"""
        import re
        self.client.force_login(self.owner)
        resp = self.client.get(f'/pages/{self.private.id}/?edit=1')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        m = re.search(
            r'<script nonce="([^"]+)" id="vditorIconScript" src="([^"]*vditor/dist/js/icons/ant\.js[^"]*)">',
            html,
        )
        self.assertIsNotNone(m, '编辑页未预加载带 nonce 的 Vditor 图标精灵')
        self.assertIn(f"script-src 'self' 'nonce-{m.group(1)}'", resp['Content-Security-Policy'])
        # 关闭 Vditor 自带同步 XHR 图标注入；同时页面不应泄露模板注释原文。
        self.assertIn('icon: false', html)
        self.assertNotIn('Vditor 内置图标精灵（', html)

    def test_document_comments_require_doc_view_permission(self):
        self.client.force_login(self.viewer)
        # 新版 URL（单参数）不再因缺少参数 500，而是按权限拒绝
        resp = self.client.get(f'/pages/{self.private.id}/comments/')
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(
            f'/pages/{self.private.id}/comments/',
            data={'content': 'viewer comment'}, content_type='application/x-www-form-urlencoded',
        )
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(DocComment.objects.filter(content='viewer comment').exists())

        self.client.force_login(self.granted)
        resp = self.client.get(f'/pages/{self.private.id}/comments/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['status'])
        # 新版 URL POST 也可正常发表评论
        resp = self.client.post(
            f'/pages/{self.private.id}/comments/', data={'content': 'granted comment'}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(DocComment.objects.filter(content='granted comment').exists())

    def test_inline_comments_and_like_require_doc_view_permission(self):
        self.client.force_login(self.viewer)
        self.assertEqual(
            self.client.get(f'/pages/{self.private.id}/inline-comments/').status_code, 403
        )
        self.assertEqual(
            self.client.post(f'/documents/{self.private.id}/like/').status_code, 403
        )
        self.client.force_login(self.granted)
        resp = self.client.get(f'/pages/{self.private.id}/inline-comments/')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('private inline body', resp.content.decode('utf-8', errors='ignore'))

    def test_table_widths_require_edit_permission(self):
        self.client.force_login(self.viewer)
        resp = self.client.post(
            f'/api/docs/{self.private.id}/table-widths/save/',
            data={'widths': [100, 200]}, content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)
        # 只有 view 权限的人也不能写入
        self.client.force_login(self.granted)
        resp = self.client.post(
            f'/api/docs/{self.private.id}/table-widths/save/',
            data={'widths': [100, 200]}, content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(
            self.client.get(f'/api/docs/{self.private.id}/table-widths/load/').status_code, 200
        )
        # 创建者可以保存
        self.client.force_login(self.owner)
        resp = self.client.post(
            f'/api/docs/{self.private.id}/table-widths/save/',
            data={'widths': [100, 200]}, content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)

    def test_access_mode_get_requires_doc_admin(self):
        # 该 API 使用 {code, data, message} 约定（forbidden → HTTP 200 + code=2）
        self.client.force_login(self.viewer)
        resp = self.client.get(f'/api/docs/{self.private.id}/access/')
        self.assertEqual(resp.json().get('code'), 2)
        self.assertNotIn('access_password', resp.json().get('data') or {})
        self.client.force_login(self.owner)
        resp = self.client.get(f'/api/docs/{self.private.id}/access/')
        self.assertEqual(resp.json().get('code'), 0)

    def test_children_count_requires_doc_view_permission(self):
        self.client.force_login(self.viewer)
        self.assertEqual(
            self.client.get(f'/documents/{self.private.id}/children/').status_code, 403
        )

    def test_tag_graph_does_not_leak_private_doc_title(self):
        self.client.force_login(self.viewer)
        resp = self.client.get(f'/content-tags/{self.tag.id}/documents/')
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode('utf-8', errors='ignore')
        self.assertNotIn('secret-doc-title', body)
        # 匿名访问也不泄露
        self.client.logout()
        body = self.client.get(f'/content-tags/{self.tag.id}/documents/').content.decode(
            'utf-8', errors='ignore')
        self.assertNotIn('secret-doc-title', body)

    def test_attachment_preview_only_owner_or_superuser(self):
        tmpdir = tempfile.mkdtemp(prefix='isdoc_media_test_')
        os.makedirs(os.path.join(tmpdir, 'attachment'), exist_ok=True)
        with open(os.path.join(tmpdir, 'attachment', 'private.txt'), 'w', encoding='utf-8') as f:
            f.write('private attachment content')
        with override_settings(MEDIA_ROOT=tmpdir):
            attachment = Attachment.objects.create(
                file_name='private.txt', file_size='10B',
                file_path='attachment/private.txt', user=self.owner,
            )
            self.client.force_login(self.viewer)
            self.assertEqual(
                self.client.get(f'/api/preview/text/{attachment.id}/').status_code, 404
            )
            self.assertEqual(
                self.client.get(f'/api/preview/info/{attachment.id}/').status_code, 404
            )
            self.client.force_login(self.owner)
            resp = self.client.get(f'/api/preview/text/{attachment.id}/')
            self.assertEqual(resp.status_code, 200)
            self.assertIn('private attachment content', resp.json()['text'])

    def test_attachment_preview_via_linked_doc_permission(self):
        tmpdir = tempfile.mkdtemp(prefix='isdoc_media_test2_')
        os.makedirs(os.path.join(tmpdir, 'attachment'), exist_ok=True)
        with open(os.path.join(tmpdir, 'attachment', 'linked.txt'), 'w', encoding='utf-8') as f:
            f.write('linked attachment content')
        with override_settings(MEDIA_ROOT=tmpdir):
            attachment = Attachment.objects.create(
                file_name='linked.txt', file_size='10B',
                file_path='attachment/linked.txt', user=self.owner, doc=self.private,
            )
            # 无任何权限的 viewer 仍不可访问
            self.client.force_login(self.viewer)
            self.assertEqual(
                self.client.get(f'/api/preview/text/{attachment.id}/').status_code, 404
            )
            # granted 拥有该文档 view 权限，可通过文档权限访问附件
            self.client.force_login(self.granted)
            resp = self.client.get(f'/api/preview/text/{attachment.id}/')
            self.assertEqual(resp.status_code, 200)
            self.assertIn('linked attachment content', resp.json()['text'])

    def test_relocate_requires_target_parent_permission(self):
        source = Doc.objects.create(
            name='viewer-source', pre_content='x', content='', create_user=self.viewer,
            is_public=True, status=1,
        )
        self.client.force_login(self.viewer)
        resp = self.client.post('/documents/move/', data={
            'doc_id': source.id, 'pro_id': 0, 'move_type': '1',
            'parent_id': self.private.id,
        })
        self.assertEqual(resp.status_code, 403)
        source.refresh_from_db()
        self.assertEqual(source.parent_doc, 0)
