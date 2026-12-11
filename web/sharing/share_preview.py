"""Metadata and letterboxed social previews for public E·BOOK links."""
from io import BytesIO

from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe
from PIL import Image, ImageOps

from .models import Asset
from .views import RuleError, published_book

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

    canonical = request.build_absolute_uri(request.path)
    asset_id = first_asset(book)
    preview = {
        'title': book.published.get('title') or 'E·BOOK 企业画册',
        'url': canonical,
        'image': f'{canonical}cover/{asset_id}/' if asset_id else '',
        'size': SIZE,
    }
    return no_store(render(request, 'app.html', {'share_preview': preview}))


def letterbox(source):
    with Image.open(source) as original:
        cover = ImageOps.exif_transpose(original).convert('RGBA')
    cover.thumbnail((SIZE - 2 * INSET, SIZE - 2 * INSET), Image.Resampling.LANCZOS)
    canvas = Image.new('RGB', (SIZE, SIZE), 'white')
    offset = ((SIZE - cover.width) // 2, (SIZE - cover.height) // 2)
    canvas.paste(cover, offset, cover.getchannel('A'))
    output = BytesIO()
    canvas.save(output, 'JPEG', quality=90, optimize=True)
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
            image = letterbox(source)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise Http404('封面图片不可用') from error
    return no_store(HttpResponse(image, content_type='image/jpeg'))
