"""Local business-license OCR and proof that the result matches the upload."""
import hashlib
import re
import subprocess
import unicodedata

from django.core import signing

from .domain import RuleError

SALT = 'ebook-license-name-v1'
NAME = re.compile(r'^[\u3400-\u9fffA-Za-z0-9()·&-]{2,90}(?:有限责任公司|股份有限公司|有限公司|分公司|合作社|个体工商户|商行|工作室|服务中心|经营部|店|厂)$')


def extract_name(text):
    text = unicodedata.normalize('NFKC', text)
    for match in re.finditer(r'名[^\S\n]*称[^\S\n]*[:：]?\s*([^\n]+)', text):
        candidate = re.split(r'类\s*型|住\s*所|法定代表人|经\s*营\s*者|统一社会信用代码', match[1], maxsplit=1)[0]
        candidate = re.sub(r'\s+', '', candidate)
        if NAME.fullmatch(candidate):
            return candidate
    return ''


def recognize(image, user_id):
    for mode in ('11', '6'):
        try:
            result = subprocess.run(
                ['tesseract', 'stdin', 'stdout', '-l', 'chi_sim+eng', '--psm', mode],
                input=image, capture_output=True, check=True, timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuleError('营业执照识别服务暂不可用，请稍后再试。', 503) from exc
        name = extract_name(result.stdout.decode('utf-8', errors='replace'))
        if name:
            proof = signing.dumps({'uid': user_id, 'image': hashlib.sha256(image).hexdigest(), 'name': name}, salt=SALT)
            return name, proof
    raise RuleError('未能识别企业名称，请重新上传清晰、完整且方向正确的营业执照。')


def verified_name(proof, image, user_id):
    try:
        result = signing.loads(proof, salt=SALT, max_age=1800)
    except signing.BadSignature:
        raise RuleError('识别结果已失效，请重新选择营业执照。') from None
    if result['uid'] != user_id or result['image'] != hashlib.sha256(image).hexdigest():
        raise RuleError('营业执照已更换，请重新识别。')
    return result['name']
