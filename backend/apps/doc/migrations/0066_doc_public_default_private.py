from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('app_doc', '0065_doc_perm_version'),
    ]

    operations = [
        migrations.AlterField(
            model_name='doc',
            name='is_public',
            field=models.BooleanField(default=False, verbose_name='允许公开访问'),
        ),
    ]
