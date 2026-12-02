"""E·BOOK website authorization against WeChat Open Platform."""
import hashlib
import os
import re
import secrets
import time
from urllib.parse import urlencode
from uuid import UUID

import requests
from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_http_methods

from .creator_review import ApplicationForm
from .domain import RuleError
from .models import CreatorApplication, Profile, WebsiteIdentity
from .views import limit, published_book

state_key = 'ebook_website_oauth'
pending_key = 'ebook_website_registration'
share_path = re.compile(r'^/ebook/read/([a-f0-9-]{36})/(?:#page=[0-9]{1,8})?$', re.I)


def valid_share(target):
    match = share_path.fullmatch(target)
    if match:
        try:
            published_book(UUID(match[1]))
        except (RuleError, ValueError):
            return ''
        return target
    return ''


def home(user):
    return '/ebook/console/' if user.is_superuser else '/ebook/studio/'


def registration(request):
    pending = request.session.get(pending_key, {})
    return pending if pending.get('expires', 0) > time.time() else {}


def error(message, status):
    response = HttpResponse(message, status=status, content_type='text/plain; charset=utf-8')
    response['Referrer-Policy'] = 'no-referrer'
    return response


@never_cache
@require_GET
def start(request):
    target = valid_share(request.GET.get('next', ''))
    bind_user = request.user.pk if request.user.is_authenticated and request.GET.get('bind') == '1' else None
    if request.user.is_authenticated and not bind_user:
        return redirect(target or home(request.user))
    appid = os.environ.get('EBOOK_WECHAT_WEB_APPID', '')
    if not appid or not os.environ.get('EBOOK_WECHAT_WEB_SECRET'):
        return error('E·BOOK 微信网站应用尚未配置。', 503)
    try:
        limit(request, 'website-wechat-start', 30)
    except RuleError as exc:
        return error(exc.message, exc.status)
    state = secrets.token_urlsafe(32)
    request.session.pop(pending_key, None)
    request.session[state_key] = {'state': state, 'expires': time.time() + 300, 'target': target, 'bind_user': bind_user}
    callback = settings.PUBLIC_ORIGIN.rstrip('/') + '/ebook/login/wechat/callback/'
    query = urlencode({'appid': appid, 'redirect_uri': callback, 'response_type': 'code',
                       'scope': 'snsapi_login', 'state': state})
    response = redirect(f'https://open.weixin.qq.com/connect/qrconnect?{query}#wechat_redirect')
    response['Referrer-Policy'] = 'no-referrer'
    return response


def website_identity(code):
    appid = os.environ.get('EBOOK_WECHAT_WEB_APPID', '')
    secret = os.environ.get('EBOOK_WECHAT_WEB_SECRET', '')
    if not appid or not secret:
        raise RuleError('E·BOOK 微信网站应用尚未配置。', 503)
    try:
        response = requests.get('https://api.weixin.qq.com/sns/oauth2/access_token',
                                params={'appid': appid, 'secret': secret, 'code': code,
                                        'grant_type': 'authorization_code'},
                                timeout=8, allow_redirects=False)
        details = response.json()
    except (requests.RequestException, ValueError):
        raise RuleError('微信授权服务暂不可用，请重新扫码。', 502) from None
    openid = details.get('openid') if isinstance(details, dict) else None
    if (not response.ok or not isinstance(openid, str) or not openid or len(openid) > 128
            or not details.get('access_token')):
        raise RuleError('微信授权无效或已过期，请重新扫码。', 403)
    # Preserve legacy mini-program OpenIDs. Website OpenIDs use their own app scope.
    return 'web_' + hashlib.sha256(f'{appid}:{openid}'.encode()).hexdigest()


def login_verified(request, user):
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')


@never_cache
@require_GET
def callback(request):
    saved = request.session.pop(state_key, {})
    state = request.GET.get('state', '')
    code = request.GET.get('code', '')
    if (not state or not constant_time_compare(saved.get('state', ''), state)
            or saved.get('expires', 0) <= time.time() or not 0 < len(code) <= 512):
        return error('微信登录已取消或过期，请返回 E·BOOK 重新扫码。', 400)
    try:
        identity = website_identity(code)
    except RuleError as exc:
        return error(exc.message, exc.status)
    target = valid_share(saved['target'])
    if saved['target'] and not target:
        return error('该画册已撤销分享或取消发布。', 404)
    binding = WebsiteIdentity.objects.select_related('user').filter(pk=identity).first()
    bind_user = saved.get('bind_user')
    if bind_user:
        if request.user.pk != bind_user:
            return error('原账号会话已失效，请重新进入绑定页面。', 403)
        try:
            linked, _ = WebsiteIdentity.objects.get_or_create(user=request.user, defaults={'key': identity})
        except IntegrityError:
            return error('此微信已绑定另一个 E·BOOK 账号。', 409)
        if linked.pk != identity:
            return error('此 E·BOOK 账号已绑定其他微信。', 409)
        return redirect(home(request.user))
    if binding:
        if not binding.user.is_active:
            return error('账号已停用。', 403)
        login_verified(request, binding.user)
        return redirect(target or home(binding.user))
    request.session.cycle_key()
    request.session[pending_key] = {'identity': identity, 'target': target, 'expires': time.time() + 900}
    return redirect('/ebook/login/wechat/complete/')


@never_cache
@csrf_protect
@require_http_methods(['GET', 'POST'])
def complete(request):
    pending = registration(request)
    if request.user.is_authenticated:
        return redirect(home(request.user))
    if not pending:
        return redirect('/ebook/?login=1')
    target = pending['target']
    if target and not valid_share(target):
        request.session.pop(pending_key, None)
        return error('该画册已撤销分享或取消发布。', 404)
    form = ApplicationForm(request.POST, request.FILES) if request.method == 'POST' and not target else ApplicationForm()
    if request.method == 'POST' and (target or form.is_valid()):
        identity = pending['identity']
        # Deterministic username and unique OpenID keep concurrent registrations on one account.
        with transaction.atomic():
            binding = WebsiteIdentity.objects.select_related('user').filter(pk=identity).first()
            if binding is None:
                user, _ = User.objects.get_or_create(username=identity, defaults={'password': '!', 'first_name': '微信用户'})
                if user.has_usable_password():
                    return error('账号不可用。', 403)
                binding, _ = WebsiteIdentity.objects.get_or_create(pk=identity, defaults={'user': user})
                Profile.objects.get_or_create(user=binding.user, defaults={'can_create_books': False})
            profile = Profile.objects.select_related('user').get(user=binding.user)
            if not profile.user.is_active:
                return error('账号不可用。', 403)
            if not target and not profile.can_create_books:
                CreatorApplication.objects.get_or_create(user=profile.user, defaults=form.cleaned_data)
        request.session.pop(pending_key, None)
        login_verified(request, profile.user)
        return redirect(target or '/ebook/studio/creator-application/')
    return render(request, 'wechat_complete.html', {'target': target, 'form': form})
