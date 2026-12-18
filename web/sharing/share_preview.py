"""Metadata and letterboxed social previews for public E·BOOK links."""
from io import BytesIO

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe
from PIL import Image, ImageOps

from .models import Asset
from .views import RuleError, published_book, api
from .wechat_share import reader_url

SIZE = 600
INSET = 16


def first_asset(book):
    pages = book.published.get('pages') or []
    return pages[0].get('asset') if pages else None


def no_store(response):
    response['Cache-Control'] = 'no-store'
    return response


@require_safe
def reader(request, key):
    try:
        book = published_book(key)
    except RuleError:
        # Keep the existing reader's unavailable-book screen.
        return no_store(render(request, 'app.html'))

    preview = metadata(request, book, key)
    return no_store(render(request, 'app.html', {'share_preview': preview, 'can_share': request.user.is_authenticated}))


def metadata(request, book, key):
    url = reader_url(key)
    asset = first_asset(book)
    snapshot = book.published
    title = snapshot.get('title') or 'E·BOOK 企业画册'
    pages = sum(2 if p.get('spread') else 1 for p in snapshot.get('pages', []))
    description = (snapshot.get('settings') or {}).get('description') or f'在线翻阅《{title}》，共 {pages} 页。'
    return dict(title=title, description=description, url=url, size=SIZE,
                image=f'{url}cover/{asset}.jpg' if asset else '')


@api()
def card(request, key):
    try:
        return no_store(JsonResponse(metadata(request, published_book(key), key)))
    except RuleError as error:
        return no_store(JsonResponse({'error': error.message}, status=error.status))


def letterbox(source, *, small=False):
    with Image.open(source) as original:
        cover = ImageOps.exif_transpose(original).convert('RGBA')
    cover.thumbnail((SIZE - 2 * INSET, SIZE - 2 * INSET), Image.Resampling.LANCZOS)
    canvas = Image.new('RGB', (SIZE, SIZE), 'white')
    offset = ((SIZE - cover.width) // 2, (SIZE - cover.height) // 2)
    canvas.paste(cover, offset, cover.getchannel('A'))
    if small:
        canvas = canvas.resize((300, 300), Image.Resampling.LANCZOS)
    # Experiment target only, not a documented WeChat file size limit.
    for quality in ((80, 60, 35, 15, 6) if small else (90,)):
        output = BytesIO()
        canvas.save(output, 'JPEG', quality=quality, optimize=True)
        if output.tell() < 30 * 1024:
            break
    return output.getvalue()


@require_safe
def cover(request, key, asset_id):
    try:
        book = published_book(key)
    except RuleError as error:
        return no_store(HttpResponse(status=error.status))

    if first_asset(book) != str(asset_id):
        return no_store(HttpResponse(status=404))
    asset = Asset.objects.filter(pk=asset_id, book=book).first()
    if asset is None:
        return no_store(HttpResponse(status=404))
    try:
        with asset.image.open('rb') as source:
            image = letterbox(source, small=request.GET.get('wxcover') == 'small')
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise Http404('封面图片不可用') from error
    return no_store(HttpResponse(image, content_type='image/jpeg'))
