from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('app_doc', '0064_chunkedupload_user'),
    ]

    operations = [
        migrations.AddField(
            model_name='doc',
            name='perm_version',
            field=models.PositiveIntegerField(default=1, verbose_name='权限缓存版本'),
        ),
    ]
