from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('app_doc', '0063_hash_access_passwords'),
    ]

    operations = [
        migrations.AddField(
            model_name='chunkedupload',
            name='user',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
                related_name='chunked_uploads', to=settings.AUTH_USER_MODEL,
                verbose_name='上传用户',
            ),
        ),
    ]
