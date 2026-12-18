"""Mobile URL Link handoff. Only the initiating session can consume approval."""
import base64
import os
import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib.auth import login
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.csrf import csrf_protect

from .domain import RuleError
from .models import LoginChallenge, Profile, WebsiteWechatIdentity, WechatCredential
from .views import limit
from .website_wechat import destination, key, valid_reader

APP = 'wxb86b724a2679ec4e'
STATES = ('phone_wait', 'phone_ok', 'phone_used', 'phone_deny')
CONFIRM_PAGE = 'pages/confirm/index'
TOKEN_ERRORS = (40001, 40014, 42001)
SCHEME = 'wxa/generatescheme'
LINK = 'wxa/generate_urllink'
PLAIN = 'wxa/queryscheme'
CODE = 'wxa/getwxacode'
PROBE = 'wxa/getwxacodeunlimit'
CHANNELS = ((SCHEME, '加密 Scheme'), (LINK, 'URL Link'), (PLAIN, '明文 Scheme'))
BLOCKING_ERRORS = (40165, 41030, 85079, 85408, 85406, 44993, 40164) + TOKEN_ERRORS
# Keep provider diagnostics separate from arbitrary upstream response text.
ERRORS = {
    40164: '小程序接口 IP 白名单未通过',
    40165: '小程序正式版确认页路径无效',
    41030: '小程序正式版缺少确认页或路径有误',
    85079: '小程序尚无线上版本',
    85405: '小程序或确认页未开启明文 Scheme',
    85406: '小程序链接访问量已达当日上限',
    85407: '暂无生成权限',
    44993: '小程序链接生成量已达当日上限',
    85408: '微信已封禁生成权限',
    45029: '小程序码生成数量已达上限',
}


def page(request, target='', reason=''):
    return render(request, 'phone_login.html', {
        'target': target if valid_reader(target) else '', 'reason': reason,
        'mini_appid': APP, 'confirm_page': CONFIRM_PAGE,
    })


def errcode(result):
    value = result.get('errcode', 0)
    return value if type(value) is int and -1 <= value <= 999999 else -1


def diagnostic(code):
    return f'{code} {ERRORS.get(code, "微信接口调用失败")}' if code else '微信返回内容不符合要求'


class LinkPermissionError(RuleError):
    """A separate, user-requested Mini Program code may still work."""


def wechat(endpoint, payload, token=None):
    try:
        r = requests.post('https://api.weixin.qq.com/' + endpoint, json=payload,
                          params={'access_token': token} if token else {},
                          timeout=8, allow_redirects=False)
        if r.status_code == 200:
            if endpoint in (CODE, PROBE) and r.content.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
                return {'image': r.content}
            result = r.json()
            if isinstance(result, dict):
                return result
    except (requests.RequestException, ValueError):
        pass
    raise RuleError('微信接口暂时不可用，请重试', 502)


def access_token(*, probe=False):
    secret = settings.WX_SECRET if settings.WX_APPID == APP else (
        os.getenv('EBOOK_MINIAPP_SECRET') if os.getenv('EBOOK_MINIAPP_APPID') == APP else None)
    if not secret:
        raise RuleError('未配置 JSEBook 小程序凭证', 503)
    if not probe:
        cached = WechatCredential.objects.filter(appid=APP, expires_at__gt=timezone.now()).first()
        if cached and cached.token:
            return cached.token
    result = wechat('cgi-bin/stable_token', dict(grant_type='client_credential',
                    appid=APP, secret=secret, force_refresh=False))
    token, ttl = result.get('access_token'), result.get('expires_in', 7200)
    if errcode(result) or not isinstance(token, str) or not token or type(ttl) is not int or ttl <= 0:
        raise RuleError('小程序访问凭证获取失败。' + diagnostic(errcode(result)), 503)
    if not probe:
        WechatCredential.objects.update_or_create(appid=APP, defaults={
            'token': token,
            'expires_at': timezone.now() + timedelta(seconds=max(1, min(ttl, 7200) - 300))})
    return token


def launch_request(endpoint, pk, token):
    """Return only a validated URL and a numeric status. Never forward errmsg or arbitrary hosts."""
    target = {'path': CONFIRM_PAGE, 'query': 'ticket=' + pk, 'env_version': 'release'}
    expiry = {'expire_type': 0, 'expire_time': int(timezone.now().timestamp()) + 600}
    if endpoint == SCHEME:
        payload = {'jump_wxa': target, 'is_expire': True, **expiry}
    elif endpoint == LINK:
        payload = {**target, **expiry}
    else:
        # WeChat's public plain Scheme requires the exact page to be declared in MP.
        # The ticket alone grants no session. The browser nonce never goes into this URL.
        plain = 'weixin://dl/business/?' + urlencode({'appid': APP, **target}, safe='/')
        payload = {'scheme': plain, 'query_type': 0}
    result = wechat(endpoint, payload, token)
    code = errcode(result)
    if code:
        return None, code
    if endpoint == PLAIN:
        info = result.get('scheme_info')
        if isinstance(info, dict) and all(info.get(k) == v for k, v in {'appid': APP, **target}.items()):
            return plain, 0
    else:
        field = 'openlink' if endpoint == SCHEME else 'url_link'
        pattern = (r'weixin://dl/business/\?t=[A-Za-z0-9_%=.~-]+' if endpoint == SCHEME
                   else r'https://(?:wxaurl|wxmpurl)\.cn/[A-Za-z0-9_.~-]+')
        link = result.get(field)
        if isinstance(link, str) and re.fullmatch(pattern, link):
            return link, 0
    return None, 0


def url_link(pk):
    for attempt in range(2):
        token = access_token()
        failures = []
        for endpoint, label in CHANNELS:
            if endpoint == PLAIN and 85407 not in failures:
                break
            link, code = launch_request(endpoint, pk, token)
            if link:
                return link
            if attempt == 0 and code in TOKEN_ERRORS:
                WechatCredential.objects.filter(appid=APP, token=token).delete()
                break
            if code in BLOCKING_ERRORS:
                raise RuleError(f'{label} {diagnostic(code)}。', 503)
            failures.append(code)
        if code in TOKEN_ERRORS:
            continue  # Retry with a fresh access token and the same browser ticket.
        summary = '，'.join(f'{label} {number or "校验失败"}'
                           for (_, label), number in zip(CHANNELS, failures))
        error = LinkPermissionError if 85407 in failures else RuleError
        raise error(f'暂时无法直接打开小程序（{summary}）。', 503)


def login_image(pk):
    # The published page accepts "ticket", not an unlimited code's "scene".
    # This API has a lifetime quota. Only call it on an explicit fallback request.
    token = access_token()
    result = wechat(CODE, {'path': f'{CONFIRM_PAGE}?ticket={pk}', 'env_version': 'release', 'width': 430}, token)
    image = result.get('image')
    if errcode(result) or not isinstance(image, bytes) or not image:
        raise RuleError('小程序码获取失败。' + diagnostic(errcode(result)), 503)
    mime = 'png' if image.startswith(b'\x89PNG') else 'jpeg'
    return f'data:image/{mime};base64,' + base64.b64encode(image).decode('ascii')


@never_cache
@require_POST
@csrf_protect
def start(request):
    if request.user.is_authenticated:
        return JsonResponse({'redirect': destination(request.user)})
    try:
        limit(request, 'phone-link', 12)
        pk = secrets.token_hex(16)
        if request.POST.get('mode') == 'code':
            if request.session.pop('phone_code_until', 0) <= timezone.now().timestamp():
                raise RuleError('请先重新发起微信登录。', 409)
            limit(request, 'phone-image', 3)
            display = {'image': login_image(pk)}
        else:
            display = {'url': url_link(pk)}
    except LinkPermissionError as e:
        request.session['phone_code_until'] = int(timezone.now().timestamp()) + 300
        # Django does not save sessions on 5xx responses.
        return JsonResponse({'error': e.message, 'canUseCode': True}, status=409)
    except RuleError as e:
        return JsonResponse({'error': e.message}, status=e.status)
    request.session.pop('phone_code_until', None)
    nonce = secrets.token_urlsafe(32)
    target = request.POST.get('next', '')
    request.session['phone_login'] = [pk, nonce, target if valid_reader(target) else '']
    LoginChallenge.objects.filter(state__in=STATES, expires_at__lte=timezone.now()).delete()
    LoginChallenge.objects.create(pk=pk, state='phone_wait', browser_hash=key(pk, nonce),
                                  expires_at=timezone.now() + timedelta(minutes=5))
    return JsonResponse({'id': pk, **display, 'check': pk[-6:].upper()})


def owned(request,pk):
    ticket,nonce,_ = request.session.get('phone_login', ['', '', ''])
    if pk != ticket:
        return LoginChallenge.objects.none()
    return LoginChallenge.objects.filter(pk=pk,browser_hash=key(pk,nonce),expires_at__gt=timezone.now())


@never_cache
@require_GET
def status(request,pk):
    state = owned(request,pk).values_list('state',flat=True).first()
    return JsonResponse({'state':state or 'expired','csrf':get_token(request)})


@never_cache
@require_POST
@csrf_protect
def consume(request,pk):
    if request.user.is_authenticated:
        return JsonResponse({'error': '账号已登录，请重新打开书架。'}, status=409)
    rows = owned(request,pk).filter(state='phone_ok',user__is_active=True)
    row = rows.select_related('user').first()
    if not row or rows.update(state='phone_used') != 1:
        return JsonResponse({'error':'确认已过期，请重新登录'},status=409)
    target = request.session.pop('phone_login')[2]
    request.session.pop('signed_out',None)
    login(request,row.user,backend='django.contrib.auth.backends.ModelBackend')
    return JsonResponse({'redirect':target or destination(row.user)})


def approve(appid,openid,union,ticket,action):
    if appid != APP or action not in ('approve','deny') or not isinstance(ticket,str) or not re.fullmatch(r'[a-f0-9]{32}', ticket):
        raise RuleError('无效的手机登录请求',400)
    rows = LoginChallenge.objects.filter(pk=ticket,state='phone_wait',expires_at__gt=timezone.now())
    user = None
    if action == 'approve':
        profile = Profile.objects.select_related('user').filter(openid=openid).first()
        from .website_wechat import credentials
        web = credentials()[0]
        identity = WebsiteWechatIdentity.objects.select_related('user').filter(
            appid=web,union_key=key(web,union)).first() if web and isinstance(union,str) and union else None
        if profile and identity and profile.user_id != identity.user_id:
            raise RuleError('小程序与网站对应不同账号，请核对原书架，未合并账号。',409)
        user = identity.user if identity else profile.user if profile else None
        if not user or not user.is_active:
            raise RuleError('未找到可用的原账号，请使用原微信。未创建新账号。',403)
        if profile and web and union:
            bound = WebsiteWechatIdentity.objects.filter(appid=web,user=user).first()
            if bound and bound.union_key and not identity:
                raise RuleError('微信身份与原账号冲突，请核对绑定。',409)
    if rows.update(state='phone_ok' if user else 'phone_deny',user=user) != 1:
        raise RuleError('请求已过期或已使用，请回到浏览器重试',409)
    return JsonResponse({'ok':True})
