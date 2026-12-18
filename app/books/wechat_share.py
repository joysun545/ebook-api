"""Sign the public reader URL only. Keep service credentials and tickets server-side."""
import hashlib
import secrets
import time
from urllib.parse import urlsplit

import requests
from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .website_wechat import WEBSITE_ORIGIN, service_credentials
from .views import api, published_book

API = 'https://api.weixin.qq.com/cgi-bin/'


def reader_url(key):
    """Use the same trusted URL for public links, cover images and JS-SDK signing."""
    return f'{WEBSITE_ORIGIN}/ebook/read/{key}/'


def ticket(appid, secret):
    key = 'ebook:jsapi:' + appid
    cached = cache.get(key)
    if cached:
        return cached
    if not cache.add(key + ':fetch', True, 15):
        raise ValueError('retry')
    try:
        result = requests.post(API + 'stable_token', json={
            'grant_type': 'client_credential', 'appid': appid, 'secret': secret,
            'force_refresh': False,
        }, timeout=4).json()
        if 'access_token' not in result:
            raise ValueError(str(result.get('errcode', 'token')))
        data = requests.get(API + 'ticket/getticket', params={
            'access_token': result['access_token'], 'type': 'jsapi',
        }, timeout=4).json()
        if not data.get('ticket'):
            raise ValueError(str(data.get('errcode', 'ticket')))
        cache.set(key, data['ticket'], max(1, int(data['expires_in']) - 300))
        return data['ticket']
    finally:
        cache.delete(key + ':fetch')


@never_cache
@require_GET
@api()
def signature(request, key):
    url = request.GET.get('url', '')
    expected = reader_url(key)
    if (len(url) > 4096 or '#' in url or url.partition('?')[0] != expected
            or not expected.startswith('https://') or urlsplit(expected).netloc != request.get_host()):
        return JsonResponse({'error': 'invalid URL'}, status=400)
    published_book(key)
    appid, secret = service_credentials()
    if not appid or not secret:
        return JsonResponse({'error': 'configuration'}, status=503)
    try:
        token = ticket(appid, secret)
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        # Never relay a requests exception, upstream URL, errmsg or token to a reader.
        reason = str(error) if type(error) is ValueError else ''
        data = {'error': 'ticket unavailable'}
        if reason == 'retry':
            data['retry'] = True
        elif reason in {'40001', '40013', '40014', '40125', '40164', '42001', '45009', '48001'}:
            data['wechatCode'] = int(reason)
        return JsonResponse(data, status=503)
    stamp = int(time.time())
    nonce = secrets.token_hex(12)
    string = f'jsapi_ticket={token}&noncestr={nonce}&timestamp={stamp}&url={url}'
    return JsonResponse(dict(appId=appid, timestamp=stamp, nonceStr=nonce,
                             signature=hashlib.sha1(string.encode()).hexdigest()))
