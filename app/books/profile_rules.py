"""Personal-profile validation. No database or network access."""
import io
import re
import unicodedata
import warnings
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_AVATAR_BYTES = 5 * 1024 * 1024
MAX_AVATAR_PIXELS = 12_000_000
TEXT_LIMITS = {'nickname': 60, 'real_name': 80, 'company_name': 200, 'phone': 32}
LABELS = {'nickname': '昵称', 'real_name': '姓名', 'company_name': '公司名称', 'phone': '联系电话'}
ALLOWED_KEYS = set(TEXT_LIMITS) | {'revision', 'acknowledged', 'clear_avatar'}


def validate_payload(raw):
    if not isinstance(raw, dict) or set(raw) - ALLOWED_KEYS:
        raise ValueError('只允许修改本人昵称、头像、公司名称、姓名和联系电话')
    if type(raw.get('revision')) is not int or raw['revision'] < 1:
        raise ValueError('资料版本缺失，请重新加载个人中心')
    result = {'revision': raw['revision']}
    for key in ('acknowledged', 'clear_avatar'):
        if key in raw and type(raw[key]) is not bool:
            raise ValueError('确认选项格式无效')
        if key in raw:
            result[key] = raw[key]
    for key, maximum in TEXT_LIMITS.items():
        if key not in raw:
            continue
        value = raw[key]
        if not isinstance(value, str):
            raise ValueError(LABELS[key] + '格式无效')
        value = value.strip()
        if len(value) > maximum or any(unicodedata.category(c) == 'Cc' for c in value):
            raise ValueError(LABELS[key] + '最多' + str(maximum) + '个字符，不能包含控制字符')
        if key == 'nickname' and not value:
            raise ValueError('请填写昵称，也可保留“微信用户”')
        if key == 'phone' and value:
            if not re.fullmatch(r'\+?[0-9 ()-]+', value) or not 7 <= len(re.sub(r'[^0-9]', '', value)) <= 20:
                raise ValueError('联系电话格式不正确，可填写手机、座机或带国家区号的号码')
        result[key] = value
    return result


def normalise_avatar(raw):
    if not raw or len(raw) > MAX_AVATAR_BYTES:
        raise ValueError('头像图片不能超过5MB')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as source:
                if source.format not in ('JPEG', 'PNG', 'WEBP'):
                    raise ValueError('头像仅支持JPG、PNG、WebP图片')
                if source.width * source.height > MAX_AVATAR_PIXELS:
                    raise ValueError('头像图片超过1200万像素，请缩小后上传')
                source.load()
                image = ImageOps.exif_transpose(source).convert('RGBA')
                image.thumbnail((1024, 1024))
                image = ImageOps.fit(image, (512, 512), method=Image.Resampling.LANCZOS)
                background = Image.new('RGB', (512, 512), 'white')
                background.paste(image, mask=image.getchannel('A'))
                output = io.BytesIO()
                background.save(output, format='JPEG', quality=88)
                return output.getvalue()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValueError('头像图片损坏或尺寸过大，请重新选择') from None
