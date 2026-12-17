import logging
import uuid
from django.contrib.auth.models import User
from django.core import signing
from django.core.files.base import ContentFile
from django.db import transaction
from django.http import JsonResponse, FileResponse
from django.shortcuts import render, redirect
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET
from .models import Profile, PlatformAudit
from .domain import profile, RuleError
from .views import api, data, limit
from .profile_data import (account_payload, private_response, avatar_version,
                           AVATAR_TOKEN_AGE, IDENTITY_NOTICE_VERSION, DETAILS_NOTICE_VERSION)
from .profile_rules import validate_payload, normalise_avatar, MAX_AVATAR_BYTES

logger = logging.getLogger(__name__)


def delete_avatar(storage, name):
    if name:
        try:
            storage.delete(name)
        except OSError:
            logger.warning('Obsolete profile avatar cleanup failed')


@ensure_csrf_cookie
@require_GET
def profile_page(request):
    if not request.user.is_authenticated:
        return redirect('/ebook/?login=1')
    from .website_wechat import binding_available

    return private_response(render(request, 'profile.html', {
        'website_wechat_binding_available': binding_available(request.user),
        'return_url': '/ebook/console/' if request.user.is_superuser else '/ebook/studio/',
        'return_label': '返回管理首页' if request.user.is_superuser else '返回我的书架',
    }))


def payload(request):
    if request.content_type == 'multipart/form-data':
        if request.method != 'POST':
            raise RuleError('头像上传请使用POST')
        if any(len(values) != 1 for _, values in request.POST.lists()):
            raise RuleError('资料字段不能重复提交')
        if set(request.FILES) - {'file'} or len(request.FILES.getlist('file')) > 1:
            raise RuleError('每次只能提交一张头像图片')
        raw = request.POST.dict()
        try:
            raw['revision'] = int(raw.get('revision', ''))
        except (ValueError, TypeError):
            raise RuleError('资料版本无效，请重新加载')
        for key in ('acknowledged', 'clear_avatar'):
            if key in raw:
                if raw[key] not in ('true', 'false'):
                    raise RuleError('确认选项格式无效')
                raw[key] = raw[key] == 'true'
    else:
        raw = data(request)
    try:
        return validate_payload(raw)
    except ValueError as exc:
        raise RuleError(str(exc)) from None


@api(('GET', 'PUT', 'POST'))
def personal_profile(request):
    if request.method == 'GET':
        return private_response(JsonResponse(account_payload(request.user)))
    d = payload(request)
    upload = request.FILES.get('file')
    if upload and d.get('clear_avatar'):
        raise RuleError('不能同时上传和删除头像')
    image_bytes = None
    if upload:
        limit(request, 'profile-avatar-' + str(request.user.pk), 30)
        if upload.size > MAX_AVATAR_BYTES:
            raise RuleError('头像图片不能超过5MB')
        try:
            image_bytes = normalise_avatar(upload.read(MAX_AVATAR_BYTES + 1))
        except ValueError as exc:
            raise RuleError(str(exc)) from None
    new_file = None
    try:
        with transaction.atomic():
            user = User.objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
            if not user:
                raise RuleError('登录已失效，请重新登录', 401)
            profile(user)
            p = Profile.objects.select_for_update().get(user=user)
            if d['revision'] != p.revision:
                raise RuleError('资料已在其他终端修改，请重新加载个人中心后再保存', 409)
            accepted = p.details_confirmed_at and p.details_notice_version == DETAILS_NOTICE_VERSION
            if not accepted and d.get('acknowledged') is not True:
                raise RuleError('请先阅读并同意个人资料使用说明', 400)
            changed = []
            if 'nickname' in d and d['nickname'] != user.first_name:
                user.first_name = d['nickname']
                user.save(update_fields=['first_name'])
                changed.append('nickname')
            for field in ('real_name', 'company_name', 'phone'):
                if field in d and getattr(p, field) != d[field]:
                    setattr(p, field, d[field])
                    changed.append(field)
            old_storage, old_name = p.avatar.storage, p.avatar.name
            if image_bytes is not None:
                p.avatar.save(uuid.uuid4().hex + '.jpg', ContentFile(image_bytes), save=False)
                new_file = (p.avatar.storage, p.avatar.name)
                p.avatar_url = ''
                changed.append('avatar')
            elif d.get('clear_avatar'):
                p.avatar = ''
                p.avatar_url = ''
                changed.append('avatar')
            now = timezone.now()
            if not accepted:
                p.details_confirmed_at = now
                p.details_notice_version = DETAILS_NOTICE_VERSION
            if not p.profile_confirmed_at:
                p.profile_confirmed_at = now
                p.profile_notice_version = IDENTITY_NOTICE_VERSION
            p.revision += 1
            p.updated_at = now
            p.save()
            # Audit the changed field names, not private values or uploaded content.
            PlatformAudit.objects.create(actor=user, action='profile_update', target=str(user.pk),
                                         before={}, after={'fields': changed})
            if old_name and old_name != p.avatar.name:
                transaction.on_commit(lambda: delete_avatar(old_storage, old_name))
            request.user = user
    except Exception:
        if new_file:
            delete_avatar(*new_file)
        raise
    return private_response(JsonResponse(account_payload(request.user)))


@require_GET
def avatar_file(request, uid):
    try:
        token = signing.loads(request.GET.get('token', ''), salt='ebook-profile-avatar', max_age=AVATAR_TOKEN_AGE)
        if type(token) is not dict or token.get('uid') != uid:
            raise ValueError()
        viewer = User.objects.get(pk=token['viewer'], is_active=True)
        if token['stamp'] != viewer.get_session_auth_hash() or (viewer.pk != uid and not viewer.is_superuser):
            raise ValueError()
        p = Profile.objects.select_related('user').get(user_id=uid, user__is_active=True)
        if not p.avatar.name or token.get('version') != avatar_version(p):
            raise ValueError()
        response = FileResponse(p.avatar.open('rb'), content_type='image/jpeg')
        response['X-Content-Type-Options'] = 'nosniff'
        response['Content-Disposition'] = 'inline; filename="avatar.jpg"'
        return private_response(response)
    except (signing.BadSignature, KeyError, TypeError, ValueError, User.DoesNotExist, Profile.DoesNotExist, OSError):
        return private_response(JsonResponse({'error': '头像链接失效，请刷新页面'}, status=403))
