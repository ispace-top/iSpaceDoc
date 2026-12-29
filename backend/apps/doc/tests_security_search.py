"""搜索可见性回归测试（P0-4）。

使用临时 Whoosh 索引，验证：
- /api/search/ 不会返回他人私有文档/草稿；
- 有显式授权（DocPermission）的文档可被检索；
- related 接口不泄露无权限文档；
- 旧 Haystack 搜索页对匿名用户只返回公开文档。
"""
import shutil
import tempfile

from django.contrib.auth.models import User
from django.db.models.signals import post_save, post_delete
from django.test import TestCase

from backend.apps.doc.models import Doc, DocPermission
from backend.apps.doc.search.signals import on_doc_saved, on_doc_deleted


class SearchVisibilityTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from haystack import connections
        cls._connections = connections
        cls._old_path = connections.connections_info['default']['PATH']
        cls._tmpdir = tempfile.mkdtemp(prefix='isdoc_whoosh_test_')
        connections.connections_info['default']['PATH'] = cls._tmpdir
        connections.reload('default')
        # 断开后台线程索引信号，测试中手动建立索引
        post_save.disconnect(on_doc_saved, sender=Doc)
        post_delete.disconnect(on_doc_deleted, sender=Doc)

    @classmethod
    def tearDownClass(cls):
        from haystack import connections
        connections.connections_info['default']['PATH'] = cls._old_path
        connections.reload('default')
        post_save.connect(on_doc_saved, sender=Doc)
        post_delete.connect(on_doc_deleted, sender=Doc)
        shutil.rmtree(cls._tmpdir, ignore_errors=True)
        super().tearDownClass()

    @classmethod
    def _index(cls, doc):
        from haystack import connections
        from backend.apps.doc.search_indexes import DocIndex
        backend = connections['default'].get_backend()
        backend.update(DocIndex(), [doc])

    def setUp(self):
        self.owner = User.objects.create_superuser('searchowner', 'so@example.com', 'pass123456')
        # 超管用于避免 SetupCheckMiddleware 重定向；viewer 是普通用户
        self.viewer = User.objects.create_user('searchviewer', 'sv@example.com', 'pass123456')
        def mk(name, is_public=True, status=1):
            return Doc.objects.create(
                name=name, pre_content=f'{name} 内容', content=f'<p>{name}</p>',
                create_user=self.owner, is_public=is_public, status=status,
            )
        self.public = mk('needle public')
        self.private = mk('needle private', is_public=False)
        self.draft = mk('needle draft', status=0)
        self.granted = mk('needle granted', is_public=False)
        self.other_private = mk('needle other', is_public=False)
        self.owner.is_superuser = False
        self.owner.is_staff = False
        self.owner.save(update_fields=['is_superuser', 'is_staff'])
        # 保留一个独立超管用于 setup 中间件
        User.objects.create_superuser('searchroot', 'sr@example.com', 'pass123456')
        DocPermission.objects.create(
            doc=self.granted, target_type='user', target_id=self.viewer.id,
            permission='view', granted_by=self.owner,
        )
        for d in (self.public, self.private, self.draft, self.granted, self.other_private):
            self._index(d)

    def test_api_search_filters_private_and_draft(self):
        self.client.force_login(self.viewer)
        resp = self.client.get('/api/search/', {'q': 'needle', 'page_size': 50})
        self.assertEqual(resp.status_code, 200, resp.content[:500])
        data = resp.json()
        ids = {str(h['id']) for h in data['hits']}
        self.assertIn(str(self.public.id), ids)
        self.assertIn(str(self.granted.id), ids)
        self.assertNotIn(str(self.private.id), ids)
        self.assertNotIn(str(self.other_private.id), ids)
        self.assertNotIn(str(self.draft.id), ids)
        self.assertGreaterEqual(data['total'], 2)

    def test_api_search_requires_login(self):
        resp = self.client.get('/api/search/', {'q': 'needle'})
        self.assertIn(resp.status_code, (302, 401, 403))

    def test_related_denies_private_doc_and_filters_hits(self):
        self.client.force_login(self.viewer)
        resp = self.client.get(f'/api/search/related/{self.private.id}/')
        self.assertEqual(resp.status_code, 404)

        resp = self.client.get(f'/api/search/related/{self.granted.id}/?limit=50')
        self.assertEqual(resp.status_code, 200, resp.content[:500])
        titles = {h.get('title') for h in resp.json()['related']}
        self.assertNotIn('needle private', titles)
        self.assertNotIn('needle other', titles)

    def test_legacy_search_page_only_public_for_anonymous(self):
        resp = self.client.get('/search/query/', {'q': 'needle'})
        self.assertEqual(resp.status_code, 200)
        from django.utils.html import strip_tags
        body = strip_tags(resp.content.decode('utf-8', errors='ignore'))
        self.assertIn('needle public', body)
        self.assertNotIn('needle private', body)
        self.assertNotIn('needle other', body)
        self.assertNotIn('needle granted', body)
        self.assertIn('共找到 1 条结果', ' '.join(body.split()))
