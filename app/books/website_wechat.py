"""Website OAuth with explicit binding to an existing E·BOOK account."""
import hashlib
import os
import re
import secrets
import time
from urllib.parse import urlencode

import requests
from django.contrib.auth import login
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import WebsiteWechatIdentity

# The registered Web host can differ from PUBLIC_ORIGIN used by native clients.
WEBSITE_ORIGIN = 'https://ebook.joysundigitech.com'
CALLBACK = WEBSITE_ORIGIN + '/ebook/wechat/website/callback/'
SESSION_KEY = 'ebook_website_wechat'
STATE_LIFETIME = 300


def credentials():
    return os.environ.get('EBOOK_WECHAT_WEB_APPID', ''), os.environ.get('EBOOK_WECHAT_WEB_SECRET', '')


def enabled():
    return all(credentials())


def binding_available(user):
    appid, secret = credentials()
    return bool(appid and secret) and not WebsiteWechatIdentity.objects.filter(user=user, appid=appid).exists()


def message(request, text, *, status=200, back='/ebook/?login=1'):
    response = render(request, 'website_wechat_result.html', {'message': text, 'back': back}, status=status)
    response['Referrer-Policy'] = 'no-referrer'
    return response


def destination(user):
    return '/ebook/console/' if user.is_superuser else '/ebook/studio/'


def service_credentials():
    return os.getenv('EBOOK_WECHAT_MP_APPID'), os.getenv('EBOOK_WECHAT_MP_SECRET')


def mobile(request):
    ua = request.headers.get('User-Agent', '').lower()
    return ('micromessenger' in ua and re.search('android|iphone|ipad|ipod|harmonyos|mobile', ua)
            and 'miniprogram' not in ua and all(service_credentials())
            and service_credentials()[0] != credentials()[0] and enabled())


def valid_reader(target):
    return re.fullmatch(r'/ebook/read/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}/#page=[0-9]{1,8}', target, re.I)


def phone_browser(request):
    ua = request.headers.get('User-Agent', '').lower()
    return 'miniprogram' not in ua and bool(re.search('android|iphone|ipad|ipod|harmonyos|mobile', ua))


def begin(request, *, bind_user=None, consent=False, resume=None, embedded=False):
    mp = not embedded and bind_user is None and (consent or mobile(request))
    appid, secret = service_credentials() if mp else credentials()
    if not appid or not secret:
        if embedded:
            return JsonResponse({'error': '网站微信扫码暂不可用。'}, status=503)
        return message(request, '网站微信扫码尚未配置。请使用现有方式登录。', status=503)
    state = secrets.token_urlsafe(32)
    target = resume if resume is not None else request.GET.get('next', '')
    if not valid_reader(target):
        target = ''
    attempts = {k: v for k, v in request.session.get(SESSION_KEY, {}).items()
                if isinstance(v, dict) and v.get('expires', 0) > time.time()}
    attempts = dict(list(attempts.items())[-4:])
    attempts[state] = {
        'state': state, 'appid': appid, 'expires': time.time() + STATE_LIFETIME,
        'mp': mp, 'consent': consent, 'bind_user': bind_user, 'next': target, 'embedded': embedded,
    }
    request.session[SESSION_KEY] = attempts
    params = {
        'appid': appid, 'redirect_uri': CALLBACK, 'response_type': 'code',
        'scope': ('snsapi_userinfo' if consent else 'snsapi_base') if mp else 'snsapi_login', 'state': state,
    }
    if embedded:
        params.update(redirect_uri=CALLBACK + '?embedded=1', login_type='jssdk',
                      self_redirect='true', style='black')
    path = 'oauth2/authorize' if mp else 'qrconnect'
    url = f'https://open.weixin.qq.com/connect/{path}?' + urlencode(params) + '#wechat_redirect'
    if embedded:
        return JsonResponse({'url': url, 'expiresIn': STATE_LIFETIME})
    return redirect(url)


@never_cache
@require_POST
@csrf_protect
def qr(request):
    if request.user.is_authenticated:
        return JsonResponse({'redirect': destination(request.user)})
    if phone_browser(request):
        return JsonResponse({'error': '请使用手机微信登录。'}, status=400)
    return begin(request, embedded=True)


@never_cache
@require_GET
def start(request):
    if phone_browser(request):
        if 'micromessenger' not in request.headers.get('User-Agent', '').lower():
            if request.user.is_authenticated:
                return redirect(destination(request.user))
            from .phone_login import page
            return page(request, request.GET.get('next',''))
        if not mobile(request):
            return message(request, '服务号登录暂不可用，请联系管理员。', status=503, back='/ebook/')
    return begin(request)


@never_cache
@require_POST
@csrf_protect
def bind(request):
    if not request.user.is_authenticated or not request.user.is_active:
        return message(request, '请先用原方式登录要保留的 E·BOOK 账号。', status=403)
    if enabled() and not binding_available(request.user):
        return redirect(destination(request.user))
    return begin(request, bind_user=request.user.pk)


def exchange(appid, secret, code):
    try:
        response = requests.get('https://api.weixin.qq.com/sns/oauth2/access_token', params={
            'appid': appid, 'secret': secret, 'code': code, 'grant_type': 'authorization_code',
        }, timeout=8, allow_redirects=False)
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(result, dict) or result.get('errcode'):
        return None
    openid = result.get('openid')
    if not isinstance(openid, str) or not 0 < len(openid) <= 128:
        return None
    union = result.get('unionid')
    if not union and result.get('access_token') and (
            appid == credentials()[0] or 'snsapi_userinfo' in str(result.get('scope', '')).split(',')):
        try:
            info = requests.get('https://api.weixin.qq.com/sns/userinfo', params={
                'access_token': result['access_token'], 'openid': openid,
            }, timeout=8, allow_redirects=False)
            info.raise_for_status()
            data = info.json()
            if isinstance(data, dict) and data.get('openid') == openid and not data.get('errcode'):
                union = data.get('unionid')
        except (requests.RequestException, ValueError):
            pass
    return openid, union if isinstance(union, str) and 0 < len(union) <= 128 else None


def key(appid, identifier):
    return hashlib.sha256(f'{appid}:{identifier}'.encode()).hexdigest()


@transaction.atomic
def resolve(appid, openid, union, mp):
    web = credentials()[0]
    rows = WebsiteWechatIdentity.objects.select_for_update().filter(appid=web)
    uid = key(web, union) if union else None
    if mp:
        mid = key(appid, openid)
        row = rows.filter(service_key=mid).first()
        if not row and uid:
            row = rows.filter(union_key=uid).first()
        if not row or not row.union_key or (uid and row.union_key != uid) or row.service_key not in (None, mid):
            return None
        if not row.service_key and row.user.is_active:
            row.service_key = mid
            row.save(update_fields=['service_key'])
    else:
        row = rows.filter(openid=openid).first()
        if row and uid and row.union_key and row.union_key != uid:
            raise IntegrityError('Website identity mismatch')
        if row and uid and not row.union_key and row.user.is_active:
            row.union_key = uid
            row.save(update_fields=['union_key'])
    return row


@never_cache
@require_http_methods(['GET', 'POST'])
@csrf_protect
def callback(request):
    embedded = request.method == 'POST'
    if not embedded and request.GET.getlist('embedded') == ['1']:
        # WeChat navigates only the child frame. Its GET may omit SameSite
        # cookies. The parent reads the URL and submits a same-origin POST.
        return HttpResponse('<!doctype html><meta charset="utf-8"><title>E·BOOK</title>', headers={
            'X-Frame-Options': 'SAMEORIGIN',
            'Content-Security-Policy': "default-src 'none'; frame-ancestors 'self'; "
                                       "base-uri 'none'; form-action 'none'; sandbox allow-same-origin",
            'Referrer-Policy': 'no-referrer',
        })

    def reject(text, status, *, unbound=False):
        if embedded:
            return JsonResponse({'error': text, 'unbound': unbound}, status=status)
        return message(request, text, status=status, back='/ebook/?login=miniapp' if unbound else '/ebook/?login=1')

    params = request.POST if embedded else request.GET
    if len(params.getlist('state')) != 1 or len(params.getlist('code')) > 1:
        return reject('授权参数无效，请重新登录。', 400)
    if embedded and request.user.is_authenticated:
        return reject('登录状态已更改，请刷新首页。', 409)
    attempts = request.session.get(SESSION_KEY, {})
    state = params['state']
    pending = attempts.get(state, {})
    if not isinstance(pending, dict):
        pending = {}
    appid, secret = credentials()
    mp = pending.get('mp', False)
    if mp:
        appid, secret = service_credentials()
    if (not state or pending.get('embedded', False) != embedded
            or not constant_time_compare(state, pending.get('state', ''))
            or pending.get('expires', 0) <= time.time()
            or not appid or not secret or pending.get('appid') != appid):
        if not embedded and mobile(request):
            return message(request, '本次授权已过期或已使用。直接阅读请点下方链接。要登录手机浏览器，请在原浏览器重新发起。', status=400, back='/ebook/wechat/website/start/')
        return reject('授权已失效，请重新登录。', 400)
    attempts.pop(state)
    request.session[SESSION_KEY] = attempts

    target = pending.get('bind_user')
    if target is not None and (request.user.pk != target or not request.user.is_active):
        return message(request, '绑定期间登录账号已变化，请重新登录并发起绑定。', status=403)
    code = '' if 'error' in params else params.get('code', '')
    result = exchange(appid, secret, code) if 0 < len(code) <= 256 else None
    if not result:
        return reject('微信授权未完成，请重新登录。', 400)

    openid, union = result
    if target is not None:
        return complete_binding(request, appid, openid, union)
    try:
        identity = resolve(appid, openid, union, mp)
    except IntegrityError:
        return reject('微信身份存在冲突，已保留原绑定。', 409)
    if mp and not identity:
        if not union and not pending['consent']:
            return begin(request, consent=True, resume=pending['next'])
        if not union:
            reason = 'M01 · 服务号未返回 UnionID。请确认服务号已绑定到网站应用所在的微信开放平台账号。'
        elif not WebsiteWechatIdentity.objects.filter(appid=credentials()[0], union_key__isnull=False).exists():
            reason = 'M02 · 网站尚未记录跨端身份。请用电脑无痕窗口打开 E·BOOK，用此微信重新扫码登录原书架。'
        else:
            from .phone_login import page
            return page(request, pending['next'], '服务号未匹配原书架，可用已绑定的 JSEBook 小程序确认。不会合并或新建账号。')
        return message(request, reason + ' 未创建新账号。', status=403)
    if identity is None:
        return reject('该微信尚未绑定 E·BOOK 账号。请用 E·BOOK 小程序扫码登录原账号，再到个人中心绑定网站微信。',
                      403, unbound=True)
    if not identity.user.is_active:
        return reject('该 E·BOOK 账号已停用。', 403)
    request.session.pop("signed_out", None)
    login(request, identity.user, backend='django.contrib.auth.backends.ModelBackend')
    location = pending['next'] or destination(identity.user)
    return JsonResponse({'redirect': location}) if embedded else redirect(location)


def complete_binding(request, appid, openid, union):
    try:
        with transaction.atomic():
            identity, _ = WebsiteWechatIdentity.objects.get_or_create(
                appid=appid, openid=openid, defaults={'user': request.user, 'union_key': key(appid, union) if union else None},
            )
    except IntegrityError:
        identity = None
    back = destination(request.user)
    if identity is None or identity.user_id != request.user.pk:
        return message(request, '该微信或当前 E·BOOK 账号已有其他绑定，原绑定已保留。', status=409, back=back)
    return message(request, '绑定成功。请在无痕窗口使用「网站微信扫码」，确认进入原有书架。', back=back)
