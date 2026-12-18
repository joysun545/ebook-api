"""JSEBook V2 UGC checks and authenticated WeChat server notifications."""
import base64
from datetime import timedelta
import hashlib
import hmac
from io import BytesIO
import json
import os
import re
import time
from xml.etree import ElementTree

import requests
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import RequestDataTooBig
from django.http import HttpResponse
from django.http.request import UnreadablePostError
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from PIL import Image

from .models import WechatCredential
from .website_wechat import WEBSITE_ORIGIN

API = 'https://api.weixin.qq.com/'
SCENE = 3  # User-generated publications
MAX_ENVELOPE = 256 * 1024
IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,128}')
VERDICTS = ('pass', 'review', 'risky')


class SecurityError(Exception):
    """Only short local codes or a numeric WeChat errcode may leave this module."""


def _credentials():
    # This is the same dedicated mini-program used by the browser login flow.
    from .phone_login import APP
    secret = None
    if getattr(settings, 'WX_APPID', None) == APP:
        secret = getattr(settings, 'WX_SECRET', None)
    if not secret and os.getenv('EBOOK_MINIAPP_APPID') == APP:
        secret = os.getenv('EBOOK_MINIAPP_SECRET')
    if not secret:
        raise SecurityError('config')
    return APP, secret


def _push_keys():
    token = os.getenv('EBOOK_AUDIT_TOKEN', '')
    key = os.getenv('EBOOK_AUDIT_AES_KEY', '')
    if not re.fullmatch(r'[A-Za-z0-9]{3,32}', token) or not re.fullmatch(r'[A-Za-z0-9+/]{43}', key):
        raise SecurityError('push_config')
    return token, base64.b64decode(key + '=', validate=True)


def _request(path, params, payload=None, image=False):
    # Upstream URLs, bodies and exceptions may contain secrets or private material.
    try:
        options = dict(params=params, timeout=(3, 8), allow_redirects=False)
        if payload is None:
            response = requests.get(API + path, **options)
        else:
            response = requests.post(API + path, json=payload, **options)
        if response.status_code != 200:
            raise SecurityError('http')
        if image and response.content.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
            return response.content
        result = response.json()
    except requests.RequestException:
        raise SecurityError('network') from None
    except (ValueError, RecursionError):
        raise SecurityError('response') from None
    if not isinstance(result, dict):
        raise SecurityError('response')
    status = result.get('errcode', 0)
    if type(status) is not int or abs(status) > 999999:
        raise SecurityError('response')
    if status:
        raise SecurityError(f'wx_{status}')
    return result


def exchange(code):
    if not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', code):
        raise SecurityError('code')
    appid, secret = _credentials()
    result = _request('sns/jscode2session', {
        'appid': appid, 'secret': secret, 'js_code': code, 'grant_type': 'authorization_code',
    })
    openid, unionid = result.get('openid'), result.get('unionid', '')
    if (not isinstance(openid, str) or not IDENTIFIER.fullmatch(openid)
            or not isinstance(unionid, str) or (unionid and not IDENTIFIER.fullmatch(unionid))):
        raise SecurityError('identity')
    return openid, unionid


def _access_token(appid, secret, *, live=False):
    if not live:
        current = WechatCredential.objects.filter(appid=appid, expires_at__gt=timezone.now()).first()
        if current and current.token:
            return current.token
    result = _request('cgi-bin/stable_token', {}, {
        'grant_type': 'client_credential', 'appid': appid, 'secret': secret, 'force_refresh': False,
    })
    token, ttl = result.get('access_token'), result.get('expires_in')
    if not isinstance(token, str) or not token or type(ttl) is not int or ttl <= 0:
        raise SecurityError('token')
    WechatCredential.objects.update_or_create(appid=appid, defaults={
        'token': token, 'expires_at': timezone.now() + timedelta(seconds=max(1, min(ttl, 7200) - 300)),
    })
    return token


def preflight():
    _push_keys()
    _access_token(*_credentials(), live=True)


def _call(path, payload, *, image=False):
    appid, secret = _credentials()
    for attempt in range(2):
        token = _access_token(appid, secret)
        try:
            return _request(path, {'access_token': token}, payload, image)
        except SecurityError as error:
            if attempt or str(error) not in ('wx_40001', 'wx_40014', 'wx_42001'):
                raise
            # Do not delete a fresher credential written by another worker.
            WechatCredential.objects.filter(appid=appid, token=token).delete()


def _subject(openid):
    if not isinstance(openid, str) or not IDENTIFIER.fullmatch(openid):
        raise SecurityError('identity')
    return {'openid': openid, 'version': 2, 'scene': SCENE}


def _verdict(data):
    if any(str(data.get(name, 0)) != '0' for name in ('errcode', 'status_code', 'ErrCode')):
        return 'error'
    result = data.get('result')
    value = result.get('suggest') if isinstance(result, dict) else None
    return value if value in VERDICTS else 'error'


def check_text(openid, text):
    if not isinstance(text, str) or not text.strip() or len(text) > 2500:
        raise SecurityError('text')
    data = _call('wxa/msg_sec_check', {**_subject(openid), 'content': text})
    verdict = _verdict(data)
    if data.get('errcode') != 0 or verdict == 'error':
        raise SecurityError('verdict')
    return verdict


def submit_image(openid, url):
    prefix = WEBSITE_ORIGIN + '/ebook/security/media/'
    if (not isinstance(url, str) or not url.startswith(prefix)
            or not re.fullmatch(r'[A-Za-z0-9_:.\-]{1,2048}\.jpg', url[len(prefix):])):
        raise SecurityError('media_url')
    result = _call('wxa/media_check_async', {**_subject(openid), 'media_type': 2, 'media_url': url})
    trace = result.get('trace_id')
    if result.get('errcode') != 0 or not isinstance(trace, str) or not IDENTIFIER.fullmatch(trace):
        raise SecurityError('trace')
    return trace


def mini_code():
    appid, _ = _credentials()
    key = 'ebook:audit:home:' + appid
    cached = cache.get(key)
    if cached:
        return cached
    image = _call('wxa/getwxacode', {'path': 'pages/home/index', 'width': 430}, image=True)
    if not isinstance(image, bytes) or len(image) > 2 * 1024 * 1024:
        raise SecurityError('mini_code')
    try:
        with Image.open(BytesIO(image), formats=('PNG', 'JPEG')) as source:
            if max(source.size) > 1280:
                raise SecurityError('mini_code')
            out = BytesIO()
            source.convert('RGB').save(out, format='PNG')
    except (OSError, ValueError, Image.DecompressionBombError):
        raise SecurityError('mini_code') from None
    uri = 'data:image/png;base64,' + base64.b64encode(out.getvalue()).decode('ascii')
    cache.set(key, uri, 3600)
    return uri


def _unique(pairs):
    data = {}
    for name, value in pairs:
        if name in data:
            raise ValueError
        data[name] = value
    return data


def _fields(body):
    text = body.decode('utf-8-sig').strip()
    if text.startswith('{'):
        return json.loads(text, object_pairs_hook=_unique)
    if '<!DOCTYPE' in text or '<!ENTITY' in text or '\x00' in text:
        raise ValueError
    root = ElementTree.fromstring(text)
    if root.tag != 'xml':
        raise ValueError
    # Ignore the potentially repeated per-strategy detail elements. The V2
    # contract uses the aggregate result.suggest for the moderation decision.
    return _unique((child.tag, _unique((v.tag, v.text) for v in child)
                    if child.tag == 'result' else child.text) for child in root if child.tag != 'detail')


def _verify(query, token, encrypted=None):
    stamp, nonce = query['timestamp'], query['nonce']
    key = 'msg_signature' if encrypted is not None else 'signature'
    if (not re.fullmatch(r'[0-9]{1,12}', stamp) or abs(time.time() - int(stamp)) > 300
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', nonce)
            or not re.fullmatch(r'[a-f0-9]{40}', query[key])):
        raise ValueError
    parts = [token, stamp, nonce]
    if encrypted is not None:
        parts.append(encrypted)
    digest = hashlib.sha1(''.join(sorted(parts)).encode('ascii')).hexdigest()
    if not hmac.compare_digest(query[key], digest):
        raise ValueError


def _decrypt(query, token, key, encrypted):
    from .phone_login import APP
    if not isinstance(encrypted, str) or not encrypted or query.get('encrypt_type', 'aes') != 'aes':
        raise ValueError
    _verify(query, token, encrypted)
    raw = base64.b64decode(encrypted, validate=True)
    if not raw or len(raw) % 32:
        raise ValueError
    decryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).decryptor()
    # WeChat pads to 32 bytes, even though the AES block size is 16 bytes.
    pad = padding.PKCS7(256).unpadder()
    packet = pad.update(decryptor.update(raw) + decryptor.finalize()) + pad.finalize()
    size = int.from_bytes(packet[16:20], 'big')
    if not size or not hmac.compare_digest(packet[20 + size:], APP.encode('ascii')):
        raise ValueError
    return packet[20:20 + size]


def _receive(request):
    token, key = _push_keys()
    query = request.GET
    if any(len(values) != 1 for _, values in query.lists()):
        raise ValueError
    if request.method == 'GET':
        echo = query['echostr']
        if 'msg_signature' in query:
            echo = _decrypt(query, token, key, echo).decode('utf-8')
        else:
            _verify(query, token)
        if not re.fullmatch(r'[A-Za-z0-9_+/=\-]{1,1024}', echo):
            raise ValueError
        return echo
    if int(request.META.get('CONTENT_LENGTH') or 0) > MAX_ENVELOPE or len(request.body) > MAX_ENVELOPE:
        raise ValueError
    outer = _fields(request.body)
    message = _fields(_decrypt(query, token, key, outer['Encrypt']))
    from .phone_login import APP
    for packet in (outer, message):
        if any(packet[name] != APP for name in ('appid', 'AppID', 'AppId') if name in packet):
            raise ValueError
    if message.get('Event') != 'wxa_media_check':
        return 'success'
    if message.get('MsgType') != 'event':
        raise ValueError
    trace = message['trace_id']
    if not isinstance(trace, str) or not IDENTIFIER.fullmatch(trace):
        raise ValueError
    verdict = _verdict(message) if str(message.get('version')) == '2' else 'error'
    # WeChat may retry before the worker has persisted the trace, or after a
    # response is lost. The DB consumer owns the idempotent state transition.
    from .moderation import on_result
    return 'success' if on_result(trace, verdict) else None


@csrf_exempt
@never_cache
@require_http_methods(['GET', 'POST'])
def callback(request):
    try:
        body = _receive(request)
    except SecurityError:
        return HttpResponse(status=503)
    except (ValueError, KeyError, ElementTree.ParseError, RequestDataTooBig, UnreadablePostError, RecursionError):
        return HttpResponse(status=403)
    if body is None:
        return HttpResponse(status=503)
    return HttpResponse(body, content_type='text/plain; charset=utf-8', headers={'X-Content-Type-Options': 'nosniff'})
