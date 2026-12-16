import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('books', '0004_profile_personal_center'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [migrations.CreateModel(
        name='BackgroundAsset',
        fields=[
            ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
            ('name', models.CharField(max_length=100)),
            ('style', models.CharField(max_length=24)),
            ('palette', models.CharField(max_length=24)),
            ('family', models.CharField(blank=True,max_length=100)),
            ('image', models.FileField(upload_to='backgrounds/custom/%Y/%m/')),
            ('thumb', models.FileField(upload_to='backgrounds/thumbs/%Y/%m/')),
            ('texture', models.FileField(blank=True,upload_to='backgrounds/textures/')),
            ('color', models.CharField(default='#e8dfca',max_length=7)),
            ('size', models.PositiveBigIntegerField(default=0)),
            ('active', models.BooleanField(default=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('owner', models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='ebook_backgrounds',to=settings.AUTH_USER_MODEL)),
        ],
        options={'ordering':['style','palette','name','id']},
    )]
