"""High-fidelity workbench and reader regression tests."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from backend.apps.doc.models import BrowseHistory, Doc, DocTemp, MyCollect


class HighFidelityUiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            'hfviewer', 'hfviewer@example.com', 'pass123456', first_name='测试用户'
        )
        self.parent = Doc.objects.create(
            name='高保真测试指南',
            pre_content='测试指南',
            content='<p>测试指南</p>',
            create_user=self.user,
            is_public=True,
            status=1,
            sort=1,
        )
        self.doc = Doc.objects.create(
            name='工作台测试文档',
            pre_content='# 工作台测试文档\n\n这是用于验证高保真界面的示例内容。',
            content='<h1>工作台测试文档</h1><p>这是用于验证高保真界面的示例内容。</p>',
            create_user=self.user,
            is_public=True,
            status=1,
            parent_doc=self.parent.id,
            top_doc=self.parent.id,
            sort=2,
        )
        self.sibling = Doc.objects.create(
            name='相关文档示例',
            pre_content='相关文档内容',
            content='<p>相关文档内容</p>',
            create_user=self.user,
            is_public=True,
            status=1,
            parent_doc=self.parent.id,
            top_doc=self.parent.id,
            sort=3,
        )
        BrowseHistory.objects.create(
            user=self.user, content_type='doc', content_id=self.doc.id
        )

    def test_authenticated_workbench_uses_new_shell_and_real_continue_doc(self):
        self.client.force_login(self.user)
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')

        self.assertIn('ispace-hf-shell', html)
        self.assertIn('ispace-hf-shell' in html and 'has-mobile-nav', html)
        self.assertIn('hf-continue-card', html)
        self.assertIn('continueReadingClose', html)
        self.assertIn('hf-doc-grid', html)
        self.assertIn('hf-mobile-nav', html)
        self.assertIn('hf-mobile-search', html)
        self.assertIn('name="kw"', html)
        self.assertIn('class="hf-workspace-card', html)
        self.assertIn('href="/my/overview/"', html)
        self.assertNotIn('hf-sidebar-footer', html)
        self.assertEqual(html.count('class="hf-mobile-tab'), 5)
        self.assertNotIn('quick-card', html)
        self.assertNotIn('usage-card', html)

        self.assertIsNotNone(resp.context['continue_doc'])
        self.assertEqual(resp.context['continue_doc']['doc_id'], self.doc.id)
        self.assertGreaterEqual(len(resp.context['recent_docs']), 1)
        self.assertIn(resp.context['greeting'], ('上午好', '下午好', '晚上好', '你好'))

    def test_reader_has_toc_drawer_progress_related_and_mobile_nav(self):
        self.client.force_login(self.user)
        resp = self.client.get(f'/pages/{self.doc.id}/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')

        self.assertIn('id="hfReadingProgress"', html)
        self.assertIn('id="hfOutlineBtn"', html)
        self.assertIn('id="outlineBackdrop"', html)
        self.assertIn('id="outlinePanel"', html)
        self.assertIn('aria-hidden="true"', html)
        self.assertIn('hf-doc-mobile-bar', html)
        self.assertIn('id="hfMobileCollect"', html)
        self.assertIn('hf-mobile-nav', html)
        self.assertEqual(html.count('class="hf-mobile-tab'), 5)
        self.assertTrue(
            'hf-related-section' in html,
            '文档应由上一页/下一页生成相关文档区块（位于评论区上方）',
        )
        if 'id="doc-related"' in html and 'id="comments-section"' in html:
            self.assertLess(html.index('id="doc-related"'), html.index('id="comments-section"'))

    def test_search_page_uses_unified_shell_filters_and_highlighted_results(self):
        self.client.force_login(self.user)
        landing = self.client.get('/search/')
        self.assertEqual(landing.status_code, 200)
        landing_html = landing.content.decode('utf-8')
        self.assertIn('ispace-hf-shell', landing_html)
        self.assertIn('ispace-hf-search', landing_html)
        self.assertIn('hf-search-form', landing_html)
        self.assertIn('name="kw"', landing_html)
        self.assertIn('搜索你的知识库', landing_html)

        resp = self.client.get('/search/', {'kw': '工作台', 'type': 'doc'})
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('ispace-hf-search', html)
        self.assertIn('hf-search-chips', html)
        self.assertIn('hf-search-result', html)
        self.assertIn('ispace-search-hit', html)
        self.assertIn('d_range=recent7', html)

    def test_guest_recent_views_ignore_non_document_session_entries(self):
        session = self.client.session
        session['recent_views'] = [['other', '1'], ['doc', self.doc.id]]
        session.save()

        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        recent_views = resp.context['recent_views']
        self.assertEqual(len(recent_views), 1)
        self.assertEqual(recent_views[0]['doc_id'], self.doc.id)

    def test_personal_center_uses_workspace_shell_and_syncs_workspace_tabs(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('user_center'), {'tab': 'my_docs'})
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('ispace-hf-shell', html)
        self.assertIn('id="globalSidebar"', html)
        self.assertNotIn('id="userCenterTabs"', html)
        self.assertIn('<div class="ispace-page-main uc-workspace-page">', html)
        self.assertIn('uc-workspace-head', html)
        self.assertIn('<title>我的文档 - ', html)
        self.assertIn('hf-header-create', html)
        self.assertNotIn('id="userCenterSidebar"', html)

        for tab in ('my_docs', 'my_collects', 'history', 'my_templates'):
            resp = self.client.get(reverse('user_center'), {'tab': tab})
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode('utf-8')
            self.assertIn('uc-workspace-page', html)
            self.assertRegex(
                html,
                rf'<a href="/my/\?tab={tab}" class="hf-nav-item is-active"[^>]*aria-current="page"',
            )

        resp = self.client.get(reverse('user_center'), {'tab': 'profile'})
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('id="userCenterTabs"', html)
        self.assertIn('<div class="ispace-page-main">', html)
        self.assertIn('<title>个人中心 - ', html)

    def test_personal_space_overview_uses_real_counts_and_quick_draft(self):
        self.client.force_login(self.user)
        MyCollect.objects.create(
            collect_type=1, collect_id=self.doc.id, create_user=self.user
        )
        DocTemp.objects.create(
            name='空间模板', content='# 模板', create_user=self.user
        )
        Doc.objects.create(
            name='已删除的空间文档',
            pre_content='已删除',
            content='<p>已删除</p>',
            create_user=self.user,
            is_public=True,
            status=1,
            is_deleted=True,
        )

        resp = self.client.get(reverse('manage_overview'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('ispace-hf-shell', html)
        self.assertIn('ps-page', html)
        self.assertIn('ps-stats', html)
        self.assertIn('快速草稿', html)
        self.assertIn('id="save_doc"', html)
        self.assertIn('id="pre_content"', html)
        self.assertIn('class="hf-workspace-card is-active"', html)
        self.assertIn('工作台测试文档', html)
        self.assertEqual(resp.context['doc_cnt'], 3)
        self.assertEqual(resp.context['favorite_cnt'], 1)
        self.assertEqual(resp.context['template_cnt'], 1)

    def test_admin_dashboard_uses_real_activity_context_and_shell(self):
        admin = User.objects.create_superuser(
            'hfadmin', 'hfadmin@example.com', 'pass123456'
        )
        self.client.force_login(admin)
        resp = self.client.get(reverse('admin_overview'), HTTP_X_ADMIN_FRAGMENT='1')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('adm-kpis', html)
        self.assertIn('内容活跃', html)
        self.assertIn('运行状态', html)
        self.assertIn('存储使用', html)
        self.assertIn('adm-activity-row', html)
        self.assertIn('最近 14 天有新增或编辑的文档数', html)

        shell = self.client.get(reverse('admin_center'))
        shell_html = shell.content.decode('utf-8')
        self.assertIn('ispace-admin-shell', shell_html)
        self.assertIn('ispace-admin-mobile-banner', shell_html)
        self.assertNotIn('ispace-admin-mobile-notice', shell_html)
