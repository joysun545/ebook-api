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
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST

from datetime import timedelta
from django.utils import timezone
from django.utils.crypto import salted_hmac
from .models import WebsiteWechatIdentity, LoginChallenge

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


def service_credentials():
    return os.getenv('EBOOK_WECHAT_MP_APPID'), os.getenv('EBOOK_WECHAT_MP_SECRET')


def mobile(request):
    ua = request.headers.get('User-Agent', '').lower()
    return ('micromessenger' in ua and re.search('android|iphone|ipad|ipod|harmonyos|mobile', ua)
            and 'miniprogram' not in ua and all(service_credentials())
            and service_credentials()[0] != credentials()[0] and enabled())


def valid_reader(target):
    return re.fullmatch(r'/ebook/read/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}/#page=[0-9]{1,8}', target, re.I)


def begin(request, *, bind_user=None, consent=False, resume=None, ticket=None):
    mp = bind_user is None and (consent or mobile(request))
    appid, secret = service_credentials() if mp else credentials()
    if not appid or not secret:
        return message(request, '网站微信扫码尚未配置。请使用现有方式登录。', status=503)
    state = secrets.token_urlsafe(32)
    target = resume if resume is not None else request.GET.get('next', '')
    if not valid_reader(target):
        target = ''
    attempts = {k: v for k, v in request.session.get(SESSION_KEY, {}).items()
                if isinstance(v, dict) and v.get('expires', 0) > time.time()}
    attempts = dict(list(attempts.items())[-4:])
    attempts[state] = {
        'ticket': ticket,
        'state': state, 'appid': appid, 'expires': time.time() + STATE_LIFETIME,
        'mp': mp, 'consent': consent, 'bind_user': bind_user, 'next': target,
    }
    request.session[SESSION_KEY] = attempts
    params = urlencode({
        'appid': appid, 'redirect_uri': CALLBACK, 'response_type': 'code',
        'scope': ('snsapi_userinfo' if consent else 'snsapi_base') if mp else 'snsapi_login', 'state': state,
    })
    if mp:
        return redirect('https://open.weixin.qq.com/connect/oauth2/authorize?' + params + '#wechat_redirect')
    return redirect('https://open.weixin.qq.com/connect/qrconnect?' + params + '#wechat_redirect')


@never_cache
@require_GET
def start(request):
    ua = request.headers.get('User-Agent', '').lower()
    if re.search('android|iphone|ipad|ipod|harmonyos|mobile', ua) and 'miniprogram' not in ua:
        if 'micromessenger' not in ua:
            if request.user.is_authenticated:
                return redirect(destination(request.user))
            ticket = secrets.token_hex(16)
            nonce = secrets.token_urlsafe(32)
            target = request.GET.get('next', '')
            request.session['edge_login'] = [ticket, nonce, target if valid_reader(target) else '']
            LoginChallenge.objects.filter(state__in=['edge_wait', 'edge_ready'], expires_at__lt=timezone.now()).delete()
            LoginChallenge.objects.create(pk=ticket, state='edge_wait', browser_hash=key(ticket, nonce),
                                          expires_at=timezone.now()+timedelta(minutes=5))
            return render(request, 'website_wechat_result.html', {
                'wechat_link': 'https://ebook.joysundigitech.com/ebook/wechat/website/start/?ticket=' + ticket,
            })
        if not mobile(request):
            return message(request, '服务号登录暂不可用，请联系管理员。', status=503, back='/ebook/')
    ticket = request.GET.get('ticket')
    if ticket:
        if not mobile(request) or not LoginChallenge.objects.filter(
                pk=ticket, state='edge_wait', expires_at__gt=timezone.now()).exists():
            return message(request, '链接已失效，请回到手机浏览器重新登录。', back='/ebook/')
        return begin(request, ticket=ticket)
    return begin(request)


def pin_digest(owner, pin):
    return salted_hmac('ebook-browser', owner + pin, algorithm='sha256').hexdigest()


@never_cache
@require_POST
@csrf_protect
def redeem(request):
    pending = request.session.get('edge_login')
    failure = '登录码错误、尚未生成或已过期，请重新登录。'
    if not pending or request.user.is_authenticated:
        return message(request, failure, status=403)
    ticket, nonce, target = pending
    with transaction.atomic():
        rows = LoginChallenge.objects.filter(pk=ticket, state='edge_ready', expires_at__gt=timezone.now())
        row = rows.select_for_update().first()
        if not row or not rows.update(state='consumed'):
            return message(request, failure, status=403)
        request.session.pop('edge_login', None)
        digest = pin_digest(key(ticket, nonce), request.POST.get('pin', '').strip())
        if not constant_time_compare(row.browser_hash, digest) or not row.user.is_active:
            return message(request, failure, status=403)
        request.session.pop('signed_out', None)
        login(request, row.user, backend='django.contrib.auth.backends.ModelBackend')
    return redirect(target or destination(row.user))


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
@require_GET
def callback(request):
    attempts = request.session.get(SESSION_KEY, {})
    state = request.GET.get('state', '')
    pending = attempts.get(state, {})
    if not isinstance(pending, dict):
        pending = {}
    appid, secret = credentials()
    mp = pending.get('mp', False)
    if mp:
        appid, secret = service_credentials()
    if (not state or not constant_time_compare(state, pending.get('state', ''))
            or pending.get('expires', 0) <= time.time()
            or not appid or not secret or pending.get('appid') != appid):
        if mobile(request):
            return message(request, '本次授权已过期或已使用。直接阅读请点下方链接。要登录手机浏览器，请在原浏览器重新发起。', status=400, back='/ebook/wechat/website/start/')
        return message(request, '授权已失效，请重新登录。', status=400)
    attempts.pop(state)
    request.session[SESSION_KEY] = attempts

    target = pending.get('bind_user')
    if target is not None and (request.user.pk != target or not request.user.is_active):
        return message(request, '绑定期间登录账号已变化，请重新登录并发起绑定。', status=403)
    code = request.GET.get('code', '')
    result = exchange(appid, secret, code) if 0 < len(code) <= 256 else None
    if not result:
        return message(request, '微信授权未完成，请重新登录。', status=400)

    openid, union = result
    if target is not None:
        return complete_binding(request, appid, openid, union)
    try:
        identity = resolve(appid, openid, union, mp)
    except IntegrityError:
        return message(request, '微信身份存在冲突，已保留原绑定。', status=409)
    if mp and not identity:
        if not union and not pending['consent']:
            return begin(request, consent=True, resume=pending['next'], ticket=pending.get('ticket'))
        if not union:
            reason = 'M01 · 服务号未返回 UnionID。请确认服务号已绑定到网站应用所在的微信开放平台账号。'
        elif not WebsiteWechatIdentity.objects.filter(appid=credentials()[0], union_key__isnull=False).exists():
            reason = 'M02 · 网站尚未记录跨端身份。请用电脑无痕窗口打开 E·BOOK，用此微信重新扫码登录原书架。'
        else:
            reason = 'M03 · 未匹配到同一微信的有效绑定。请用此微信在电脑重新扫码，确认原书架，并检查两端是否绑定在同一开放平台账号下。'
        return message(request, reason + ' 未创建新账号。', status=403)
    if identity is None:
        return message(request, '该微信尚未绑定 E·BOOK 账号。请用 E·BOOK 小程序扫码登录原账号，再到个人中心绑定网站微信。',
                       status=403, back='/ebook/?login=miniapp')
    if not identity.user.is_active:
        return message(request, '该 E·BOOK 账号已停用。', status=403)
    if mp and pending.get('ticket'):
        rows = LoginChallenge.objects.filter(pk=pending['ticket'], state='edge_wait', expires_at__gt=timezone.now())
        row = rows.first()
        pin = f'{secrets.randbelow(100000000):08d}'
        if not row or not rows.update(state='edge_ready', user=identity.user,
                                       browser_hash=pin_digest(row.browser_hash, pin)):
            return message(request, '链接已过期，请在原浏览器重新发起。', back='/ebook/')
        return render(request, 'website_wechat_result.html', {'pin': pin})
    request.session.pop("signed_out", None)
    login(request, identity.user, backend='django.contrib.auth.backends.ModelBackend')
    return redirect(pending['next'] or destination(identity.user))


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
