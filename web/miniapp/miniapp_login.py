"""Browser challenge for approval from the authenticated E·BOOK mini-program."""
import hashlib
import re
import secrets
from datetime import timedelta

from django.contrib.auth import login
from django.http import JsonResponse
from django.utils import timezone

from .domain import RuleError, can_apply, can_create
from .models import LoginChallenge
from .qr_login import destination
from .views import api, data, limit

SESSION_KEY = 'ebook_miniapp_browser'
PREFIX = 'EBOOK-PC:'
STATES = ('mini_pending', 'mini_ok', 'mini_cancel', 'mini_used')


def response(payload):
    return JsonResponse(payload, headers={'Cache-Control': 'private, no-store'})


def browser_hash(request):
    nonce = request.session.get(SESSION_KEY)
    if not nonce:
        raise RuleError('请在发起登录的浏览器操作', 403)
    return hashlib.sha256(nonce.encode()).hexdigest()


def challenge(pk, **filters):
    if not re.fullmatch('[a-f0-9]{32}', pk):
        raise RuleError('登录二维码无效', 404)
    return LoginChallenge.objects.filter(
        pk=pk, expires_at__gt=timezone.now(), state__in=STATES, **filters,
    )


@api(('POST',), public=True)
def start(request):
    if request.headers.get('Authorization'):
        raise RuleError('请在电脑浏览器打开登录窗口', 400)
    limit(request, 'miniapp-pc-start', 20)
    if SESSION_KEY not in request.session:
        request.session[SESSION_KEY] = secrets.token_urlsafe(32)
    expires = timezone.now() + timedelta(minutes=3)
    LoginChallenge.objects.filter(state__in=STATES, expires_at__lte=timezone.now()).delete()
    login_request = LoginChallenge.objects.create(
        id=secrets.token_hex(16), browser_hash=browser_hash(request),
        state='mini_pending', expires_at=expires,
    )
    return response({'id': login_request.pk, 'payload': PREFIX + login_request.pk,
                     'code': login_request.pk[-6:].upper(), 'expires_at': expires.isoformat()})


@api(public=True)
def status(request, pk):
    state = challenge(pk, browser_hash=browser_hash(request)).values_list('state', flat=True).first()
    return response({'state': {
        'mini_pending': 'pending', 'mini_ok': 'approved', 'mini_cancel': 'cancelled',
        'mini_used': 'consumed',
    }.get(state, 'expired')})


@api(('POST',), public=True)
def cancel(request, pk):
    challenge(pk, browser_hash=browser_hash(request)).filter(
        state__in=['mini_pending', 'mini_ok'],
    ).update(state='mini_cancel')
    return response({'ok': True})


@api(('POST',), public=True)
def consume(request, pk):
    candidates = challenge(pk, browser_hash=browser_hash(request)).filter(state='mini_ok', user__is_active=True)
    current = candidates.select_related('user').first()
    if not current or candidates.update(state='mini_used') != 1:
        raise RuleError('登录未确认或二维码已失效', 409)
    login(request, current.user, backend='django.contrib.auth.backends.ModelBackend')
    return response({'redirect': destination(current.user)})


def mini_user(request):
    if not request.headers.get('Authorization', '').startswith('Bearer '):
        raise RuleError('请在 E·BOOK 小程序登录后操作', 403)
    # Bearer tokens are issued by E·BOOK's own WeChat login endpoint.
    if not hasattr(request.user, 'profile') or not request.user.profile.openid:
        raise RuleError('请先绑定微信身份', 403)


@api()
def inspect(request, pk):
    mini_user(request)
    if not challenge(pk).filter(state='mini_pending').exists():
        raise RuleError('登录二维码已失效', 409)
    return response({'code': pk[-6:].upper(), 'account': request.user.first_name or '微信用户'})


@api(('POST',))
def confirm(request, pk):
    mini_user(request)
    action = data(request).get('action')
    if action not in ('approve', 'deny'):
        raise RuleError('登录确认操作无效')
    approved = action == 'approve'
    if challenge(pk).filter(state='mini_pending').update(
        state='mini_ok' if approved else 'mini_cancel', user=request.user if approved else None,
    ) != 1:
        raise RuleError('登录二维码已失效', 409)
    return response({'ok': True})


@api()
def applications(request):
    from .models import CreatorApplication
    from django.db.models import Case, Value, When

    require_mini_admin(request)
    offset = request.GET.get('offset', '0')
    if not re.fullmatch(r'[0-9]{1,8}', offset):
        raise RuleError('列表位置无效')
    start = int(offset)
    priority = Case(When(status='pending', then=Value(0)), default=Value(1))
    queue = CreatorApplication.objects.order_by(priority, '-submitted_at', '-pk').values(
        'id', 'company_name', 'contact_name', 'phone', 'status', 'submitted_at', 'reason',
    )
    rows = list(queue[start:start + 21])
    return response({'applications': rows[:20], 'next': start + 20 if len(rows) > 20 else None})


def require_mini_admin(request):
    mini_user(request)
    if not request.user.is_active or not request.user.is_superuser:
        raise RuleError('仅超级管理员可审核企业申请', 403)


@api()
def application_license(request, pk):
    from .creator_review import license_file

    require_mini_admin(request)
    return license_file(request, pk)


@api(('POST',))
def application_decision(request, pk):
    from .creator_review import DecisionForm, review_application

    require_mini_admin(request)
    form = DecisionForm(data(request))
    if not form.is_valid():
        raise RuleError('请选择通过或退回，退回时须填写原因')
    review_application(request.user, pk, form.cleaned_data)
    return response({'ok': True})


@api(('GET', 'POST'))
def creator_application(request):
    from .creator_review import ApplicationForm, save_application
    from .domain import profile
    from .models import CreatorApplication

    mini_user(request)
    user = request.user
    if user.is_superuser:
        raise RuleError('超级管理员无需申请创作权限', 403)
    if request.method == 'POST':
        limit(request, 'miniapp-creator-application', 10)
        form = ApplicationForm(request.POST, request.FILES, user=user)
        if not form.is_valid():
            raise RuleError(next(iter(form.errors.values()))[0])
        save_application(user, form.cleaned_data)

    account = profile(user)
    current = CreatorApplication.objects.filter(user=user).values(
        'status', 'reason', 'company_name', 'contact_name', 'phone', 'submitted_at',
    ).first()
    return response({
        'can_create_books': can_create(user),
        'application': current,
        'initial': {'company_name': account.company_name, 'contact_name': account.real_name, 'phone': account.phone},
    })

@api(('POST',))
def creator_license_ocr(request):
    from django.core.exceptions import ValidationError
    from .creator_review import normalize_license
    from .license_ocr import recognize

    if not can_apply(request.user):
        raise RuleError('请使用已绑定微信的普通账号申请创作权限。', 403)
    limit(request, 'creator-license-ocr', 12)
    upload = request.FILES.get('license_image')
    if not upload:
        raise RuleError('请选择营业执照图片。')
    try:
        image = normalize_license(upload)
    except ValidationError as error:
        raise RuleError(error.messages[0]) from None
    name, proof = recognize(image, request.user.pk)
    return response({'company_name': name, 'proof': proof})
