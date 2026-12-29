from django.contrib.auth.hashers import make_password
from django.db import migrations, models

from backend.apps.doc.access_control import is_password_hash


def hash_existing_secrets(apps, schema_editor):
    Doc = apps.get_model('app_doc', 'Doc')
    for doc in Doc.objects.exclude(access_password='').iterator():
        value = doc.access_password or ''
        if value and not is_password_hash(value):
            Doc.objects.filter(pk=doc.pk).update(access_password=make_password(value))

    DocShare = apps.get_model('app_doc', 'DocShare')
    for share in DocShare.objects.exclude(share_value='').exclude(share_value__isnull=True).iterator():
        value = share.share_value or ''
        if value and not is_password_hash(value):
            DocShare.objects.filter(pk=share.pk).update(share_value=make_password(value))


class Migration(migrations.Migration):
    dependencies = [
        ('app_doc', '0062_notification_channel_results'),
    ]

    operations = [
        migrations.AlterField(
            model_name='docshare',
            name='share_value',
            field=models.CharField(blank=True, max_length=128, null=True, verbose_name='访问口令'),
        ),
        migrations.RunPython(hash_existing_secrets, migrations.RunPython.noop),
    ]
