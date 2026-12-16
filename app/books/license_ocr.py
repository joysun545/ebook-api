"""Local business-license OCR and proof that the result matches the upload."""
from io import BytesIO
import hashlib
import re
import subprocess
import unicodedata

from django.core import signing
from PIL import Image, ImageOps

from .domain import RuleError

SALT = 'ebook-license-name-v1'
NAME = re.compile(r'^[\u3400-\u9fffA-Za-z0-9()·&-]{2,90}(?:有限责任公司|股份有限公司|有限公司|分公司|合作社|个体工商户|商行|工作室|服务中心|经营部|店|厂)$')


# Stop at the neighboring fields, even when OCR collapses both columns into one line.
FIELD_LABELS = re.compile('|'.join(
    r'\s*'.join(label) for label in (
        '类型', '住所', '注册资本', '成立日期', '营业期限', '法定代表人',
        '经营者', '经营范围', '统一社会信用代码', '登记机关',
    )
))
NAME_LABEL = re.compile(r'(?:^|[ \t]+)(?:企业|主体)?[ \t]*名[ \t]*称[ \t]*[:：]?[ \t]*', re.M)


def extract_name(text):
    text = unicodedata.normalize('NFKC', text)
    for label in NAME_LABEL.finditer(text):
        following = text[label.end():].lstrip(' \t\r\n')
        # OCR may place the value below the label, or wrap a long value.
        lines = following.splitlines()[:2]
        candidate = ''
        for line in lines:
            value, *neighbor = FIELD_LABELS.split(line, maxsplit=1)
            candidate += re.sub(r'\s+', '', value).strip(':：')
            if NAME.fullmatch(candidate):
                return candidate
            if neighbor or not candidate or not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9()·&-]+', candidate):
                break
    return ''


def ocr_inputs(image):
    with Image.open(BytesIO(image)) as source:
        width, height = source.size
        if width >= 1.15 * height:
            # Landscape licenses print the name in the left column, around mid-page.
            box = (round(width * .07), round(height * .41),
                   round(width * .57), round(height * .65))
            crop = ImageOps.autocontrast(ImageOps.grayscale(source.crop(box)), cutoff=1)
            scaled_width = min(2500, crop.width * 3)
            scaled_height = round(crop.height * scaled_width / crop.width)
            crop = crop.resize((scaled_width, scaled_height), Image.Resampling.LANCZOS)
            with BytesIO() as output:
                crop.save(output, format='PNG')
                yield output.getvalue(), '6'
    yield image, '6'
    yield image, '11'


def recognize(image, user_id):
    completed = False
    for prepared, mode in ocr_inputs(image):
        try:
            result = subprocess.run(
                ['tesseract', 'stdin', 'stdout', '-l', 'chi_sim+eng', '--psm', mode],
                input=prepared, capture_output=True, check=True, timeout=8,
            )
        except subprocess.TimeoutExpired:
            continue
        except (OSError, subprocess.CalledProcessError) as exc:
            raise RuleError('营业执照识别服务暂不可用，请稍后再试。', 503) from exc
        completed = True
        name = extract_name(result.stdout.decode('utf-8', errors='replace'))
        if name:
            proof = signing.dumps({'uid': user_id, 'image': hashlib.sha256(image).hexdigest(), 'name': name}, salt=SALT)
            return name, proof
    if not completed:
        raise RuleError('营业执照识别超时，请稍后再试。', 503)
    raise RuleError('未能定位营业执照上的企业名称，请将执照摆正并尽量铺满画面后重试。')


def verified_name(proof, image, user_id):
    try:
        result = signing.loads(proof, salt=SALT, max_age=1800)
    except signing.BadSignature:
        raise RuleError('识别结果已失效，请重新选择营业执照。') from None
    if result['uid'] != user_id or result['image'] != hashlib.sha256(image).hexdigest():
        raise RuleError('营业执照已更换，请重新识别。')
    return result['name']
