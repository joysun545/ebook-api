from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('books', '0003_profile_identity_and_superadmin_roles')]
    operations = [
        migrations.AddField(model_name='profile', name='real_name', field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name='profile', name='company_name', field=models.CharField(blank=True, max_length=200)),
        migrations.AddField(model_name='profile', name='phone', field=models.CharField(blank=True, max_length=32)),
        migrations.AddField(model_name='profile', name='avatar', field=models.FileField(blank=True, upload_to='avatars/%Y/%m/')),
        migrations.AddField(model_name='profile', name='details_confirmed_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='profile', name='details_notice_version', field=models.CharField(blank=True, max_length=32)),
        migrations.AddField(model_name='profile', name='revision', field=models.PositiveIntegerField(default=1)),
        migrations.AddField(model_name='profile', name='updated_at', field=models.DateTimeField(blank=True, null=True)),
    ]
