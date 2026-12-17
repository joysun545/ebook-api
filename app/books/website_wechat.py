"""Website OAuth with explicit binding to an existing E·BOOK account."""
import os
import re
import secrets
import time
from urllib.parse import urlencode

import requests
from django.contrib.auth import login
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST

from .models import WebsiteWechatIdentity

CALLBACK = 'https://ebook.joysundigitech.com/ebook/wechat/website/callback/'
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


def begin(request, *, bind_user=None):
    appid, secret = credentials()
    if not appid or not secret:
        return message(request, '网站微信扫码尚未配置。请使用现有方式登录。', status=503)
    state = secrets.token_urlsafe(32)
    target = request.GET.get('next', '')
    if not re.fullmatch(r'/ebook/read/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}/#page=[0-9]{1,8}', target, re.I):
        target = ''
    request.session[SESSION_KEY] = {
        'state': state, 'appid': appid, 'expires': time.time() + STATE_LIFETIME,
        'bind_user': bind_user, 'next': target,
    }
    params = urlencode({
        'appid': appid, 'redirect_uri': CALLBACK, 'response_type': 'code',
        'scope': 'snsapi_login', 'state': state,
    })
    return redirect('https://open.weixin.qq.com/connect/qrconnect?' + params + '#wechat_redirect')


@never_cache
@require_GET
def start(request):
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
    return openid if isinstance(openid, str) and 0 < len(openid) <= 128 else None


@never_cache
@require_GET
def callback(request):
    pending = request.session.get(SESSION_KEY, {})
    state = request.GET.get('state', '')
    appid, secret = credentials()
    if (not state or not constant_time_compare(state, pending.get('state', ''))
            or pending.get('expires', 0) <= time.time()
            or not appid or not secret or pending.get('appid') != appid):
        return message(request, '授权已失效，请重新扫码。', status=400)
    request.session.pop(SESSION_KEY, None)

    target = pending.get('bind_user')
    if target is not None and (request.user.pk != target or not request.user.is_active):
        return message(request, '绑定期间登录账号已变化，请重新登录并发起绑定。', status=403)
    code = request.GET.get('code', '')
    openid = exchange(appid, secret, code) if 0 < len(code) <= 256 else None
    if not openid:
        return message(request, '微信授权未完成，请重新扫码。', status=400)

    if target is not None:
        return complete_binding(request, appid, openid)
    identity = WebsiteWechatIdentity.objects.filter(appid=appid, openid=openid).select_related('user').first()
    if identity is None:
        return message(request, '该微信尚未绑定 E·BOOK 账号。请用 E·BOOK 小程序扫码登录原账号，再到个人中心绑定网站微信。',
                       status=403, back='/ebook/?login=miniapp')
    if not identity.user.is_active:
        return message(request, '该 E·BOOK 账号已停用。', status=403)
    login(request, identity.user, backend='django.contrib.auth.backends.ModelBackend')
    return redirect(pending['next'] or destination(identity.user))


def complete_binding(request, appid, openid):
    try:
        with transaction.atomic():
            identity, _ = WebsiteWechatIdentity.objects.get_or_create(
                appid=appid, openid=openid, defaults={'user': request.user},
            )
    except IntegrityError:
        identity = None
    back = destination(request.user)
    if identity is None or identity.user_id != request.user.pk:
        return message(request, '该微信或当前 E·BOOK 账号已有其他绑定，原绑定已保留。', status=409, back=back)
    return message(request, '绑定成功。请在无痕窗口使用「网站微信扫码」，确认进入原有书架。', back=back)
