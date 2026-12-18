"""NR1: native mini-program reading; no browser session bridge or model changes.

Owner previews use short-lived, asset-bound image grants. Published reading uses
only the existing published snapshot and existing revocable share-image checks.
"""
import json
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.http import FileResponse, Http404, JsonResponse
from django.utils.crypto import constant_time_compare
from django.views.decorators.http import require_GET

from .domain import available
from .models import Asset, Book, Page
from .views import api, book_dict, media_response

BUILD = 'NR1-20260919'
IMAGE_TTL = 300
IMAGE_SALT = 'ebook-native-owner-image-v1'


def private(response):
    response['Cache-Control'] = 'private, no-store'
    response['Pragma'] = 'no-cache'
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Vary'] = 'Authorization, Cookie'
    return response


def failure(message, status, code):
    return private(JsonResponse({'error': message, 'code': code, 'native_reader': BUILD}, status=status))


def reader_api(public=False):
    """Retain existing Bearer/session validation; make errors explicit to native UI."""
    def decorate(fn):
        secured = api(('GET',), public=public)(fn)
        @wraps(fn)
        def call(request, *args, **kwargs):
            try:
                response = secured(request, *args, **kwargs)
            except Http404:
                return failure('电子书不存在、已取消发布或你没有访问权限', 404, 'NOT_FOUND')
            if response.status_code >= 400:
                try:
                    data = json.loads(response.content)
                except (ValueError, TypeError):
                    data = {}
                if 'native_reader' not in data:
                    code = {401: 'LOGIN_REQUIRED', 403: 'NO_ACCESS', 404: 'NOT_FOUND',
                            405: 'METHOD_NOT_ALLOWED'}.get(response.status_code, 'REQUEST_FAILED')
                    return failure(data.get('error', '请求失败，请重新进入'), response.status_code, code)
            return private(response)
        return call
    return decorate


def owner_image_url(asset_id, book, user, thumb=False):
    grant = signing.dumps({'uid': user.pk, 'book': str(book.pk), 'asset': str(asset_id),
                           'stamp': user.get_session_auth_hash()}, salt=IMAGE_SALT, compress=True)
    query = {'grant': grant}
    if thumb:
        query['thumb'] = '1'
    return settings.PUBLIC_ORIGIN + '/ebook/native/image/' + str(asset_id) + '/?' + urlencode(query)


def manifest(book, source, mode, user=None):
    """Never serialize Profile or private contact data to a reading response."""
    rows = []
    for original in source.get('pages', []):
        row = {key: original.get(key) for key in
               ('id', 'asset', 'title', 'spread', 'fit', 'focal_x', 'focal_y')}
        if mode == 'owner':
            row['image_url'] = owner_image_url(row['asset'], book, user)
            # Reuse the same asset-bound grant. The grant authorizes its thumbnail too.
            row['thumb_url'] = row['image_url'] + '&thumb=1'
        else:
            base = settings.PUBLIC_ORIGIN + '/ebook/image/' + str(row['asset']) + '/?'
            row['image_url'] = base + urlencode({'share': str(book.share_key)})
            row['thumb_url'] = row['image_url'] + '&thumb=1'
        rows.append(row)
    from .backgrounds import resolve
    from .moderation import public_fields
    fields = public_fields(book)
    if mode == 'owner':
        fields.update({key: source[key] for key in ('held_publication', 'review_status', 'review_message')})
    return {
        **fields,
        'editor_build':'ER1-20260919','background_render':resolve(book,source,mode,user),
        'native_reader': BUILD, 'id': str(book.pk), 'mode': mode,
        'title': source.get('title', ''), 'settings': source.get('settings', {}),
        'pages': rows, 'page_units': sum(2 if p['spread'] else 1 for p in rows),
        'published': bool(book.published),
        'share': str(book.share_key) if book.published else None,
        'revision': book.revision if mode == 'owner' else None,
        'image_ttl_seconds': IMAGE_TTL if mode == 'owner' else None,
        'refresh_after_seconds': 240 if mode == 'owner' else 60,
    }


@reader_api()
def own_book(request, pk):
    if request.user.is_superuser:
        return failure('超级管理员没有个人电子书空间；可以阅读已发布分享', 403, 'ADMIN_NO_LIBRARY')
    book = Book.objects.filter(pk=pk, owner=request.user).prefetch_related('pages').first()
    if book is None:
        return failure('电子书不存在或你没有访问权限', 404, 'NOT_FOUND')
    if not available(request.user):
        return failure('当前账号已到期、被停用或超过容量，请联系超级管理员', 403, 'ACCOUNT_UNAVAILABLE')
    return JsonResponse(manifest(book, book_dict(book), 'owner', request.user))


@reader_api(public=True)
def shared_book(request, key):
    book = Book.objects.filter(share_key=key, published__isnull=False).select_related('owner').first()
    if book is None or not book.published:
        return failure('分享不存在、尚未发布或已经取消发布', 404, 'SHARE_NOT_FOUND')
    if not available(book.owner):
        return failure('该电子书暂不可访问，请联系作者', 403, 'BOOK_UNAVAILABLE')
    # Intentionally use the published snapshot, never the author's live draft.
    return JsonResponse(manifest(book, book.published, 'shared'))


@require_GET
def owner_image(request, pk):
    raw = request.GET.get('grant', '')
    if not raw or len(raw) > 2048:
        return failure('缺少有效的图片访问凭证', 403, 'IMAGE_GRANT_INVALID')
    try:
        payload = signing.loads(raw, salt=IMAGE_SALT, max_age=IMAGE_TTL)
    except signing.SignatureExpired:
        return failure('图片访问凭证已过期，请重新加载电子书', 403, 'IMAGE_GRANT_EXPIRED')
    except (signing.BadSignature, ValueError, TypeError):
        return failure('图片访问凭证无效', 403, 'IMAGE_GRANT_INVALID')
    if not isinstance(payload, dict) or payload.get('asset') != str(pk):
        return failure('图片访问凭证与页面不匹配', 403, 'IMAGE_GRANT_INVALID')
    asset = Asset.objects.filter(pk=pk).select_related('book__owner').first()
    if asset is None:
        return failure('图片不存在或已被删除', 404, 'IMAGE_NOT_FOUND')
    book, user = asset.book, asset.book.owner
    stamp = payload.get('stamp')
    if (payload.get('uid') != user.pk or payload.get('book') != str(book.pk)
            or not isinstance(stamp, str)
            or not constant_time_compare(stamp, user.get_session_auth_hash())
            or user.is_superuser or not user.is_active):
        return failure('图片访问授权已失效', 403, 'IMAGE_GRANT_INVALID')
    # A retained upload removed from the draft must not remain previewable with an old grant.
    if not Page.objects.filter(book=book, asset=asset).exists():
        return failure('此页面已从草稿中移除，请重新加载', 404, 'IMAGE_NOT_FOUND')
    if not available(user):
        return failure('电子书已冻结或账号已到期', 403, 'BOOK_UNAVAILABLE')
    field = asset.thumb if request.GET.get('thumb') == '1' else asset.image
    try:
        response = media_response(request,field)
    except (OSError, ValueError):
        return failure('页面图片文件缺失，请联系管理员', 404, 'IMAGE_NOT_FOUND')
    return private(response)
