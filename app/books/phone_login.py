"""Mobile URL Link handoff. Only the initiating session can consume approval."""
import os
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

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


def page(request, target='', reason=''):
    return render(request, 'phone_login.html', {
        'target': target if valid_reader(target) else '', 'reason': reason,
    })


def wechat(endpoint, payload, token=None):
    try:
        r = requests.post('https://api.weixin.qq.com/' + endpoint, json=payload,
                          params={'access_token': token} if token else {},
                          timeout=8, allow_redirects=False)
        r.raise_for_status()
        result = r.json()
        if isinstance(result, dict):
            return result
    except (requests.RequestException, ValueError):
        pass
    raise RuleError('微信接口暂时不可用，请重试', 502)


def url_link(pk):
    secret = settings.WX_SECRET if settings.WX_APPID == APP else (
        os.getenv('EBOOK_MINIAPP_SECRET') if os.getenv('EBOOK_MINIAPP_APPID') == APP else None)
    if not secret:
        raise RuleError('未配置 JSEBook 小程序凭证', 503)
    for attempt in range(2):
        cached = WechatCredential.objects.filter(appid=APP, expires_at__gt=timezone.now()).first()
        if not cached:
            result = wechat('cgi-bin/stable_token', dict(grant_type='client_credential',
                            appid=APP, secret=secret, force_refresh=False))
            if not result.get('access_token'):
                raise RuleError('小程序凭证或 IP 白名单异常，微信错误码 %s' % result.get('errcode'), 503)
            cached, _ = WechatCredential.objects.update_or_create(appid=APP, defaults={
                'token': result['access_token'],
                'expires_at': timezone.now()+timedelta(seconds=max(1,int(result.get('expires_in',7200))-300))})
        expiry = int(timezone.now().timestamp()) + 600
        scheme = wechat('wxa/generatescheme', {
            'jump_wxa': {'path':'pages/confirm/index','query':'ticket='+pk,'env_version':'release'},
            'is_expire':True,'expire_type':0,'expire_time':expiry,
        }, cached.token)
        uri = scheme.get('openlink')
        if isinstance(uri,str) and uri.startswith('weixin://dl/business/?t='):
            return uri
        result = wechat('wxa/generate_urllink', {
            'path': 'pages/confirm/index', 'query': 'ticket=' + pk, 'env_version': 'release',
            'is_expire': True, 'expire_type': 0, 'expire_time': expiry,
        }, cached.token)
        link = result.get('url_link', '')
        if isinstance(link,str) and link.startswith('https://wxaurl.cn/') and urlsplit(link).hostname == 'wxaurl.cn':
            return link
        if attempt == 0 and result.get('errcode') in (40001,40014,42001):
            WechatCredential.objects.filter(appid=APP,token=cached.token).delete()
            continue
        raise RuleError('无法打开小程序，请检查正式版确认页和 URL Link 权限，微信错误码 %s' % result.get('errcode'), 503)


@never_cache
@require_POST
@csrf_protect
def start(request):
    try:
        limit(request,'phone-link',12)
        pk = secrets.token_hex(16)
        link = url_link(pk)
    except RuleError as e:
        return JsonResponse({'error':e.message},status=e.status)
    nonce = secrets.token_urlsafe(32)
    target = request.POST.get('next','')
    request.session['phone_login'] = [pk,nonce,target if valid_reader(target) else '']
    LoginChallenge.objects.filter(state__in=STATES,expires_at__lte=timezone.now()).delete()
    LoginChallenge.objects.create(pk=pk,state='phone_wait',browser_hash=key(pk,nonce),
                                  expires_at=timezone.now()+timedelta(minutes=5))
    return JsonResponse({'id':pk,'url':link,'check':pk[-6:].upper()})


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
    rows = owned(request,pk).filter(state='phone_ok',user__is_active=True)
    row = rows.select_related('user').first()
    if not row or rows.update(state='phone_used') != 1:
        return JsonResponse({'error':'确认已过期，请重新登录'},status=409)
    target = request.session.pop('phone_login')[2]
    request.session.pop('signed_out',None)
    login(request,row.user,backend='django.contrib.auth.backends.ModelBackend')
    return JsonResponse({'redirect':target or destination(row.user)})


def approve(appid,openid,union,ticket,action):
    if appid != APP or action not in ('approve','deny') or not isinstance(ticket,str) or len(ticket)!=32:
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
