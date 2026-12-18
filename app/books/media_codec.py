"""Validated WebP assets. Original upload bytes are never retained for new uploads."""
import io
import warnings
import threading
from PIL import Image, ImageOps, ImageCms, UnidentifiedImageError, features

MAX_BYTES=15*1024*1024
MAX_PIXELS=24_000_000
_ENCODE_GATE=threading.BoundedSemaphore(1)


def decode(raw):
    if not raw or len(raw)>MAX_BYTES: raise ValueError('请上传不超过15MB的图片')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            im=Image.open(io.BytesIO(raw))
            if im.format not in ('JPEG','PNG','WEBP'):raise ValueError('仅支持JPG、PNG、WebP图片')
            if getattr(im,'n_frames',1)!=1:raise ValueError('暂不接收动图，请上传静态图片')
            if im.width*im.height>MAX_PIXELS or max(im.size)>16383:raise ValueError('图片须不超过2400万像素，且单边不超过16383像素')
            im=ImageOps.exif_transpose(im);im.load()
            alpha=im.convert('RGBA').getchannel('A') if im.mode in ('RGBA','LA') or 'transparency' in im.info else None
            rgb=im.convert('RGB')
            icc=im.info.get('icc_profile')
            if icc:
                try:
                    # Normalise tagged RGB images; reject invalid profiles rather than silently corrupt colours.
                    cms_input=im if im.mode in ('RGB','CMYK','LAB','L') else im.convert('RGB')
                    rgb=ImageCms.profileToProfile(cms_input,ImageCms.ImageCmsProfile(io.BytesIO(icc)),ImageCms.createProfile('sRGB'),outputMode='RGB')
                except (OSError,ValueError,ImageCms.PyCMSError):
                    raise ValueError('图片色彩配置无法读取，请导出为sRGB后上传')
            if alpha is not None:rgb.putalpha(alpha)
            rgb.info.clear()  # Do not copy private EXIF/GPS or stale orientation to derived files.
            return rgb
    except (UnidentifiedImageError,OSError,Image.DecompressionBombWarning,Image.DecompressionBombError) as exc:
        raise ValueError('图片损坏或尺寸过大，请重新导出') from exc


def webp(im,lossless=False,quality=90):
    if not features.check('webp'):raise ValueError('服务器Pillow未启用WebP，转换未执行')
    buf=io.BytesIO();im.save(buf,'WEBP',lossless=lossless,quality=quality,method=4,alpha_quality=100,exact=True)
    raw=buf.getvalue()
    with Image.open(io.BytesIO(raw)) as check:
        check.load()
        if check.format!='WEBP' or check.size!=im.size:raise ValueError('WebP完整性校验失败')
    return raw


def encode(raw, *, page=False):
    # Bound peak memory in the existing one-worker/four-thread Gunicorn process.
    if not _ENCODE_GATE.acquire(timeout=5):raise ValueError('服务器正在处理另一张图片，请稍后重试')
    try:return _encode(raw, page)
    finally:_ENCODE_GATE.release()

def _encode(raw, page=False):
    im=decode(raw)
    master = None if page else webp(im, lossless=True)
    display=im.copy();display.thumbnail((2560,2560),Image.Resampling.LANCZOS)
    display_bytes=webp(display,quality=82 if page else 90)
    # For small graphic pages the lossless version can be both clearer and smaller.
    lossless_display=webp(display,lossless=True)
    if len(lossless_display)<len(display_bytes):display_bytes=lossless_display
    thumb=im.copy();thumb.thumbnail((480,480),Image.Resampling.LANCZOS)
    thumb_bytes = webp(thumb, quality=76 if page else 84)
    if page:
        thumb_bytes = min(thumb_bytes, webp(thumb, lossless=True), key=len)
    return {'master':master,'image':display_bytes,'thumb':thumb_bytes,
            'width':im.width,'height':im.height}


def mime(field):
    return 'image/webp' if field.name.lower().endswith('.webp') else ('image/png' if field.name.lower().endswith('.png') else 'image/jpeg')
