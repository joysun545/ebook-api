from django.db import migrations, models


def normalize_roles(apps, schema_editor):
    User = apps.get_model('auth', 'User')
    # E·BOOK now has only two platform roles: super administrator and user.
    User.objects.filter(is_staff=True, is_superuser=False).update(is_staff=False)
    User.objects.filter(is_superuser=True).update(is_staff=True)


class Migration(migrations.Migration):
    dependencies = [
        ('books', '0002_wechatcredential_administratoraccount_loginchallenge_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='profile',
            name='avatar_url',
            field=models.URLField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name='profile',
            name='profile_confirmed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='profile',
            name='profile_notice_version',
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.AlterModelOptions(
            name='administratoraccount',
            options={
                'verbose_name': '超级管理员账号',
                'verbose_name_plural': '超级管理员账号',
            },
        ),
        migrations.RunPython(normalize_roles, migrations.RunPython.noop),
    ]
