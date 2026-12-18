"""One server-side publication gate for native, browser and historical books."""
import base64
from datetime import timedelta
from io import BytesIO
import logging
import uuid

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core import signing
from django.db import transaction, IntegrityError
from django.db.models import F, Q, Count
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from PIL import Image

from . import website_wechat, wechat_security
from .domain import RuleError, check_quota, editable
from .models import (Asset, BackgroundAsset, Book, HeldPublication, Profile, PublicationReview,
                     ReviewIdentity, ReviewImage, WebsiteWechatIdentity)

logger = logging.getLogger(__name__)
MEDIA_SALT = 'ebook-wechat-media-v1'
MESSAGES = {
    'pending': '内容审核中，通过后自动发布。',
    'approved': '审核通过，已发布。',
    'rejected': '所发布的内容含有违规信息，请修改后重新提交。',
    'error': '内容审核未完成，请重新进入小程序登录后再提交。',
}


def _cipher():
    secret = salted_hmac('ebook.review.identity', 'v1', algorithm='sha256').digest()
    return Fernet(base64.urlsafe_b64encode(secret))


def _mini_key(raw):
    from .phone_login import APP
    return website_wechat.key(APP, raw)


def _web_key(union):
    web = website_wechat.credentials()[0]
    return website_wechat.key(web, union) if web and isinstance(union, str) and union else ''


def remember(raw, union):
    """Only called with the result of a successful JSEBook code exchange."""
    ReviewIdentity.objects.update_or_create(mini_key=_mini_key(raw), defaults={
        'union_key': _web_key(union), 'encrypted': _cipher().encrypt(raw.encode()),
        'expires_at': timezone.now() + timedelta(minutes=90),
    })


def _matches(user):
    from .phone_login import APP
    local = Profile.objects.filter(user=user).values_list('openid', flat=True).first() or ''
    union = WebsiteWechatIdentity.objects.filter(
        user=user, appid=website_wechat.credentials()[0]).values_list('union_key', flat=True).first()
    if local.startswith('miniapp:'):
        mini = local[8:]
    elif settings.WX_APPID == APP and local:
        mini = _mini_key(local)
    else:
        mini = ''
    return mini, union


def binding_hint(user):
    if any(_matches(user)):
        return ''
    if WebsiteWechatIdentity.objects.filter(user=user, appid=website_wechat.credentials()[0]).exists():
        return '请用同一微信在电脑端重新扫码登录，确认小程序和网站应用均已关联同一个微信开放平台账号。'
    return '请先在个人中心绑定网站微信，再用同一微信打开 JSEBook 小程序。'


def identity_for(user):
    mini, union = _matches(user)
    if not mini and not union:
        return None
    query = Q(mini_key=mini) if mini else Q(union_key=union)
    if mini and union:
        query &= Q(union_key=union) | Q(union_key='')
    row = ReviewIdentity.objects.filter(query, expires_at__gt=timezone.now()).order_by('-expires_at').first()
    if row:
        try:
            raw = _cipher().decrypt(bytes(row.encrypted), ttl=5400).decode()
        except (InvalidToken, UnicodeError):
            return None
        if _mini_key(raw) == row.mini_key:
            return raw
    return None


def verify_code(user, code):
    try:
        raw, union = wechat_security.exchange(code)
    except wechat_security.SecurityError:
        raise RuleError('微信身份验证失败，请重新登录小程序。', 503) from None
    mini, web = _matches(user)
    if (not mini and not web) or (mini and mini != _mini_key(raw)) or (
            web and (union or not mini) and web != _web_key(union)):
        raise RuleError('当前微信和画册账号不匹配，请核对登录账号。', 403)
    remember(raw, union)


def public_fields(book):
    if not book.published:
        return {'share_title': '', 'share_image': ''}
    from .share_preview import metadata
    card = metadata(None, book, book.share_key)
    return {'share_title': card['title'], 'share_image': card['image']}


def owner_fields(book):
    status = book.reviews.filter(revision=book.revision).values_list('status', flat=True).first() or ''
    return {**public_fields(book), 'held_publication': HeldPublication.objects.filter(book=book).exists(),
            'review_status': status, 'review_message': MESSAGES.get(status, '')}


def cancel(book):
    book.reviews.filter(status='pending').update(
        status='cancelled', snapshot=None, actor='', finished_at=timezone.now())


def enqueue(book, payload, raw, held):
    """Caller holds the Book lock and has reserved a new revision."""
    if not payload.get('pages'):
        raise RuleError('请先上传至少一张图片')
    ids = {row['asset'] for row in payload['pages']}
    if Asset.objects.filter(book=book, pk__in=ids).count() != len(ids):
        raise RuleError('画册图片不完整，请检查后重新提交。', 409)
    sources = [('page', aid) for aid in sorted(ids)]
    recipe = payload.get('settings', {}).get('background') or {}
    if recipe.get('mode', 'none') != 'none':
        bg = BackgroundAsset.objects.filter(pk=recipe['asset']).filter(
            Q(owner_id=book.owner_id) | Q(owner__isnull=True)).first()
        if not bg:
            raise RuleError('画册背景不可用，请检查后重新提交。', 409)
        pin = payload.get('background_pin') or {}
        payload['background_pin'] = dict(pin, name=pin.get('name') or bg.name)
        sources.append(('background', bg.pk))
        if bg.texture:
            sources.append(('texture', bg.pk))
    now = timezone.now()
    job = PublicationReview.objects.create(
        book=book, revision=book.revision, actor=_mini_key(raw), snapshot=payload,
        image_count=len(sources), next_run=now, deadline=now + timedelta(minutes=45), review_held=held)
    ReviewImage.objects.bulk_create([ReviewImage(review=job, kind=k, asset=a) for k, a in sources])


def text_batches(payload):
    fields = [payload['title'], payload.get('settings', {}).get('description'),
              (payload.get('background_pin') or {}).get('name')]
    fields.extend(page.get('title') for page in payload['pages'])
    batch = ''
    for text in fields:
        if not text or not text.strip():
            continue
        if len(text) > 2000:
            raise wechat_security.SecurityError('text_size')
        if len(batch) + len(text) + 1 > 2000:
            yield batch
            batch = ''
        batch = batch + '\n' + text if batch else text
    if batch:
        yield batch


def _media_url(item):
    token = signing.dumps(item.pk.hex, salt=MEDIA_SALT)
    return f'{website_wechat.WEBSITE_ORIGIN}/ebook/security/media/{token}.jpg'


@never_cache
@require_safe
def media(request, token):
    """A signed grant can fetch only one pending JPEG, never an original file."""
    try:
        if len(token) > 256:
            raise ValueError
        pk = uuid.UUID(signing.loads(token, salt=MEDIA_SALT, max_age=900))
    except (signing.BadSignature, ValueError, TypeError, AttributeError):
        raise Http404 from None
    item = ReviewImage.objects.select_related('review__book').filter(
        pk=pk, status__in=['sending', 'submitted'], review__status='pending',
        review__deadline__gt=timezone.now(), review__revision=F('review__book__revision')).first()
    if not item:
        raise Http404
    book = item.review.book
    if item.kind == 'page':
        asset = Asset.objects.filter(book=book, pk=item.asset).first()
    else:
        asset = BackgroundAsset.objects.filter(pk=item.asset).filter(
            Q(owner_id=book.owner_id) | Q(owner__isnull=True)).first()
    if not asset:
        raise Http404
    field = asset.texture if item.kind == 'texture' else asset.image
    try:
        with field.open('rb') as stream, Image.open(stream) as image:
            image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            if 'A' in image.getbands() and image.getchannel('A').getextrema()[0] < 255:
                # The final reader supports both light and dark backgrounds.
                w, h = image.size
                base = Image.new('RGB', (2*w, h), 'white')
                base.paste('black', (w, 0, 2*w, h))
                for x in (0, w):
                    base.paste(image, (x, 0), image.getchannel('A'))
            else:
                base = image.convert('RGB')
            for size in (2048, 1600, 1200, 900):
                base.thumbnail((size, size), Image.Resampling.LANCZOS)
                data = BytesIO()
                base.save(data, 'JPEG', quality=88, optimize=True)
                if data.tell() < 1000000:
                    return HttpResponse(data.getvalue(), content_type='image/jpeg',
                                        headers={'X-Content-Type-Options': 'nosniff'})
    except (OSError, ValueError, Image.DecompressionBombError):
        raise Http404 from None
    raise Http404


def on_result(trace_id, verdict):
    """Only the authenticated WeChat callback calls this. First result wins."""
    if not trace_id or verdict not in ('pass', 'risky', 'review', 'error'):
        return False
    rows = ReviewImage.objects.filter(trace_id=trace_id)
    if rows.filter(status='submitted', review__status='pending',
                   review__deadline__gt=timezone.now()).update(status=verdict):
        return True
    # A callback may race with storing the trace. Ask WeChat to retry unknown traces.
    return rows.exists()


def _end(job, status, reason=''):
    PublicationReview.objects.filter(pk=job.pk, status='pending').update(
        status=status, reason=reason, actor='', snapshot=None, finished_at=timezone.now())
    if status == 'error':
        logger.warning('EBOOK moderation incomplete %s', reason)


@transaction.atomic
def _release(job):
    # Lock in the same order as draft changes and revocations. SQLite also
    # requires a write first to avoid upgrading a stale read transaction.
    if not Book.objects.filter(pk=job.book_id, revision=job.revision).update(revision=F('revision')):
        _end(job, 'cancelled')
        return
    job = PublicationReview.objects.select_for_update().filter(pk=job.pk, status='pending').first()
    if not job:
        return
    book = job.book
    if job.deadline <= timezone.now():
        return _end(job, 'error', 'timeout')
    if (not job.text_checked or not job.image_count or
            job.images.filter(status='pass').count() != job.image_count or
            job.images.exclude(status='pass').exists()):
        return _end(job, 'error', 'incomplete')
    if job.review_held and not HeldPublication.objects.filter(book=book).exists():
        return _end(job, 'cancelled')
    try:
        editable(book.owner)
        check_quota(book.owner)
    except RuleError:
        return _end(job, 'error', 'permission')
    book.published = job.snapshot
    book.save(update_fields=['published', 'updated_at'])
    HeldPublication.objects.filter(book=book).delete()
    _end(job, 'approved')


def _step(job):
    if job.book.revision != job.revision:
        return _end(job, 'cancelled')
    if job.deadline <= timezone.now():
        return _end(job, 'error', 'timeout')
    states = dict(job.images.values('status').annotate(n=Count('pk')).values_list('status', 'n'))
    if states.get('risky') or states.get('review'):
        return _end(job, 'rejected', 'image')
    if states.get('error') or sum(states.values()) != job.image_count:
        return _end(job, 'error', 'media_result')
    if job.text_checked and not (states.get('queued') or states.get('sending')):
        if states.get('submitted'):
            return 3
        return _release(job)
    raw = identity_for(job.book.owner)
    if not raw or job.actor != _mini_key(raw):
        return _end(job, 'error', 'refresh_identity')
    if not job.text_checked:
        texts = list(text_batches(job.snapshot))
        if not texts:
            return _end(job, 'error', 'empty_text')
        verdict = wechat_security.check_text(raw, texts[job.text_cursor])
        if verdict in ('review', 'risky'):
            return _end(job, 'rejected', 'text')
        if verdict != 'pass':
            return _end(job, 'error', 'text_result')
        cursor = job.text_cursor + 1
        PublicationReview.objects.filter(pk=job.pk, status='pending', text_cursor=job.text_cursor).update(
            text_cursor=cursor, text_checked=cursor == len(texts))
        return 0
    # An interrupted request can be sent again after its worker lease expires.
    item = job.images.filter(status__in=['queued', 'sending']).order_by('status', 'pk').first()
    if not item:
        return 1
    live = ReviewImage.objects.filter(pk=item.pk, review__status='pending')
    if not live.filter(status=item.status).update(status='sending'):
        return 1
    trace = wechat_security.submit_image(raw, _media_url(item))
    if not trace:
        return _end(job, 'error', 'empty_trace')
    live.filter(status='sending').update(trace_id=trace, status='submitted')
    return 0


def process_next():
    """Durable, fair work queue. Never hold a database transaction over HTTP."""
    now = timezone.now()
    due = PublicationReview.objects.filter(status='pending', next_run__lte=now)
    pk = due.order_by('next_run', 'submitted_at').values_list('pk', flat=True).first()
    lease = now + timedelta(minutes=3)
    if not pk or not due.filter(pk=pk).update(next_run=lease):
        return False
    job = PublicationReview.objects.select_related('book__owner').filter(pk=pk, status='pending').first()
    if not job:
        return True
    try:
        delay = _step(job)
    except wechat_security.SecurityError as exc:
        _end(job, 'rejected' if str(exc) == 'wx_87014' else 'error', str(exc)[:50])
    except IntegrityError:
        _end(job, 'error', 'trace_conflict')
    else:
        if delay is not None:
            PublicationReview.objects.filter(pk=pk, status='pending', next_run=lease).update(
                next_run=timezone.now() + timedelta(seconds=delay))
    return True
