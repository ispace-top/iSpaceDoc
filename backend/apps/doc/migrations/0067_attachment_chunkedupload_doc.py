from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('app_doc', '0066_doc_public_default_private'),
    ]

    operations = [
        migrations.AddField(
            model_name='attachment',
            name='doc',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='attachments', to='app_doc.doc', verbose_name='所属文档',
            ),
        ),
        migrations.AddField(
            model_name='chunkedupload',
            name='doc',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='chunked_uploads', to='app_doc.doc', verbose_name='所属文档',
            ),
        ),
    ]
