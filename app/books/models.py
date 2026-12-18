import uuid
from django.db import models
from django.contrib.auth.models import User


class Tier(models.Model):
    code = models.CharField(max_length=1, primary_key=True)
    name = models.CharField(max_length=40)
    rank = models.PositiveIntegerField()
    max_books = models.PositiveIntegerField()
    max_pages = models.PositiveIntegerField()
    storage_mb = models.PositiveIntegerField(default=1024)

    class Meta:
        ordering = ['rank']

    def __str__(self):
        return f'{self.code} · {self.name}'


class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    can_create_books = models.BooleanField(default=False)
    openid = models.CharField(max_length=128, unique=True, null=True, blank=True)
    source = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='invited_profiles')
    trial_started = models.DateTimeField(null=True, blank=True)
    tier = models.ForeignKey(Tier, on_delete=models.PROTECT, null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    avatar_url = models.URLField(max_length=500, blank=True)
    profile_confirmed_at = models.DateTimeField(null=True, blank=True)
    profile_notice_version = models.CharField(max_length=32, blank=True)
    # Display nickname stays in User.first_name for compatibility; real name is separate.
    real_name = models.CharField(max_length=80, blank=True)
    company_name = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=32, blank=True)
    avatar = models.FileField(upload_to='avatars/%Y/%m/', blank=True)
    details_confirmed_at = models.DateTimeField(null=True, blank=True)
    details_notice_version = models.CharField(max_length=32, blank=True)
    revision = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(null=True, blank=True)


class Book(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(User, on_delete=models.CASCADE)
    title = models.CharField(max_length=100, default='未命名电子书')
    settings = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)
    published = models.JSONField(null=True, blank=True)
    share_key = models.UUIDField(default=uuid.uuid4, unique=True)
    updated_at = models.DateTimeField(auto_now=True)


class Asset(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name='assets')
    image = models.FileField(upload_to='images/%Y/%m/')
    thumb = models.FileField(upload_to='thumbs/%Y/%m/')
    original = models.FileField(upload_to='originals/%Y/%m/')
    size = models.PositiveBigIntegerField(default=0)


class Page(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name='pages')
    asset = models.ForeignKey(Asset, on_delete=models.RESTRICT)
    position = models.PositiveIntegerField()
    title = models.CharField(max_length=100, blank=True)
    spread = models.BooleanField(default=False)
    fit = models.CharField(max_length=10, default='cover')
    focal_x = models.PositiveIntegerField(default=50)
    focal_y = models.PositiveIntegerField(default=50)

    class Meta:
        ordering = ['position', 'id']


class MembershipAudit(models.Model):
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name='membership_actions')
    target = models.ForeignKey(User, on_delete=models.PROTECT, related_name='membership_changes')
    before = models.JSONField()
    after = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class Ticket(models.Model):
    digest = models.CharField(max_length=64, primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    purpose = models.CharField(max_length=20)
    target = models.CharField(max_length=200, default='/ebook/')
    expires_at = models.DateTimeField()


class Rate(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    start = models.DateTimeField()
    hits = models.PositiveIntegerField(default=0)


# Files are removed only after the database deletion has committed successfully.
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.db import transaction


@receiver(post_delete, sender=Asset)
def remove_asset_files(sender, instance, **kwargs):
    files = [(f.storage, f.name) for f in [instance.image, instance.thumb, instance.original] if f.name]

    def cleanup():
        for storage, name in dict.fromkeys(files):
            storage.delete(name)

    transaction.on_commit(cleanup)


class LoginChallenge(models.Model):
    id = models.CharField(max_length=32, primary_key=True)
    browser_hash = models.CharField(max_length=64)
    state = models.CharField(max_length=12, default='pending')
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()


class WechatCredential(models.Model):
    appid = models.CharField(max_length=64, primary_key=True)
    token = models.TextField()
    expires_at = models.DateTimeField()


class AdministratorAccount(User):
    class Meta:
        proxy = True
        verbose_name = '超级管理员账号'
        verbose_name_plural = '超级管理员账号'


class PlatformAudit(models.Model):
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name='platform_actions')
    action = models.CharField(max_length=40)
    target = models.CharField(max_length=100)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


@receiver(post_delete, sender=Profile)
def remove_profile_avatar(sender, instance, **kwargs):
    if instance.avatar.name:
        storage, name = instance.avatar.storage, instance.avatar.name
        def cleanup():
            import logging
            try:
                storage.delete(name)
            except OSError:
                logging.getLogger(__name__).warning('Profile avatar cleanup failed')
        transaction.on_commit(cleanup)


class BackgroundAsset(models.Model):
    """Immutable picture versions. Archiving hides a choice but never breaks a published book."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name='ebook_backgrounds')
    name = models.CharField(max_length=100)
    style = models.CharField(max_length=24)
    palette = models.CharField(max_length=24)
    family = models.CharField(max_length=100, blank=True)
    image = models.FileField(upload_to='backgrounds/custom/%Y/%m/')
    thumb = models.FileField(upload_to='backgrounds/thumbs/%Y/%m/')
    texture = models.FileField(upload_to='backgrounds/textures/', blank=True)
    color = models.CharField(max_length=7, default='#e8dfca')
    size = models.PositiveBigIntegerField(default=0)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['style', 'palette', 'name', 'id']


class ReadingEntry(models.Model):
    reader = models.ForeignKey(User, on_delete=models.CASCADE)
    book = models.ForeignKey(Book, on_delete=models.CASCADE)
    share_key = models.UUIDField()
    last_read_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('reader', 'book'), name='ebook_unique_reading_entry'),
        ]


class CreatorApplication(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    company_name = models.CharField(max_length=200)
    contact_name = models.CharField(max_length=80)
    phone = models.CharField(max_length=32)
    license_image = models.BinaryField(editable=False)
    status = models.CharField(max_length=8, choices=[
        ('pending', '待审核'), ('approved', '已通过'), ('rejected', '未通过'),
    ], default='pending')
    submitted_at = models.DateTimeField(auto_now=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='reviewed_creator_applications')
    reason = models.CharField(max_length=300, blank=True)


class MiniappAdminBinding(models.Model):
    identity = models.OneToOneField(Profile, on_delete=models.CASCADE)
    administrator = models.ForeignKey(User, on_delete=models.CASCADE)
    bound_at = models.DateTimeField(auto_now_add=True)


class WebsiteWechatIdentity(models.Model):
    union_key = models.CharField(max_length=64, unique=True, null=True, blank=True)
    service_key = models.CharField(max_length=64, unique=True, null=True, blank=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    appid = models.CharField(max_length=32)
    openid = models.CharField(max_length=128)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['appid', 'openid'], name='ebook_website_unique_openid'),
            models.UniqueConstraint(fields=['appid', 'user'], name='ebook_website_unique_user'),
        ]


class ReviewIdentity(models.Model):
    """Short-lived, server-verified JSEBook session, never a login grant."""
    mini_key = models.CharField(max_length=64, primary_key=True)
    union_key = models.CharField(max_length=64, blank=True, db_index=True)
    encrypted = models.BinaryField()
    expires_at = models.DateTimeField(db_index=True)


class PublicationReview(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book = models.ForeignKey(Book, related_name='reviews', on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    status = models.CharField(max_length=16, default='pending')
    reason = models.CharField(max_length=50, blank=True)
    actor = models.CharField(max_length=64)
    snapshot = models.JSONField(null=True)
    image_count = models.PositiveIntegerField()
    text_cursor = models.PositiveIntegerField(default=0)
    text_checked = models.BooleanField(default=False)
    review_held = models.BooleanField(default=False)
    submitted_at = models.DateTimeField(auto_now_add=True)
    next_run = models.DateTimeField()
    deadline = models.DateTimeField()
    finished_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['book', 'revision'], name='ebook_review_version'),
        ]
        indexes = [models.Index(fields=['status', 'next_run'], name='ebook_review_queue')]


class ReviewImage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    review = models.ForeignKey(PublicationReview, related_name='images', on_delete=models.CASCADE)
    kind = models.CharField(max_length=16)
    asset = models.UUIDField()
    trace_id = models.CharField(max_length=128, unique=True, null=True)
    status = models.CharField(max_length=16, default='queued')

    class Meta:
        indexes = [models.Index(fields=['review', 'status'], name='ebook_image_queue')]


class HeldPublication(models.Model):
    """Previous public version, sealed off from readers until approved."""
    book = models.OneToOneField(Book, related_name='held', primary_key=True, on_delete=models.CASCADE)
    snapshot = models.JSONField()
