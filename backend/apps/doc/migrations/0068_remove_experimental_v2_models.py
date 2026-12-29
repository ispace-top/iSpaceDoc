# 移除 v2 实验模型（对应数据表一并删除；IspOAuthBinding 已迁移到 models.py，表保留）
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('app_doc', '0067_attachment_chunkedupload_doc'),
    ]

    operations = [
        # 先删除引用 IspDocument 的模型
        migrations.DeleteModel(name='IspAttachment'),
        migrations.DeleteModel(name='IspBrowseRecord'),
        migrations.DeleteModel(name='IspComment'),
        migrations.DeleteModel(name='IspDocumentTagRef'),
        migrations.DeleteModel(name='IspDocPermission'),
        migrations.DeleteModel(name='IspDocumentLike'),
        migrations.DeleteModel(name='IspDocumentVersion'),
        migrations.DeleteModel(name='IspShareLink'),
        migrations.DeleteModel(name='IspDocument'),
        migrations.DeleteModel(name='IspContentTag'),
        migrations.DeleteModel(name='IspContentTemplate'),
        migrations.DeleteModel(name='IspImage'),
        migrations.DeleteModel(name='IspImageGroup'),
        migrations.DeleteModel(name='IspGroupMember'),
        migrations.DeleteModel(name='IspGroup'),
        migrations.DeleteModel(name='IspOrgUser'),
        migrations.DeleteModel(name='IspOrgNode'),
        migrations.DeleteModel(name='IspNotification'),
        migrations.DeleteModel(name='IspUserBookmark'),
        migrations.DeleteModel(name='IspUserProfile'),
    ]
