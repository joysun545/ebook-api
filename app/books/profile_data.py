"""Shared identity serializers: private contacts never enter book/share serializers."""
import hashlib
from urllib.parse import urlencode, urlsplit
from django.conf import settings
from django.core import signing
from .domain import profile, capacity, usage, available, can_create

IDENTITY_NOTICE_VERSION = '2026-09-18-v1'
DETAILS_NOTICE_VERSION = '2026-09-18-profile-v2'
AVATAR_TOKEN_AGE = 86400


def display_name(user, p=None):
    return user.first_name.strip() or ('超级管理员' if user.is_superuser else '微信用户')


def avatar_version(p):
    return hashlib.sha256(p.avatar.name.encode()).hexdigest()[:32]


def avatar_url(user, p, viewer):
    if p.avatar.name:
        token = signing.dumps({'uid': user.pk, 'viewer': viewer.pk,
                               'stamp': viewer.get_session_auth_hash(),
                               'version': avatar_version(p)}, salt='ebook-profile-avatar')
        return settings.PUBLIC_ORIGIN + '/ebook/avatar/' + str(user.pk) + '/?' + urlencode({'token': token})
    # Legacy external avatar URLs remain readable, but are not fetched by this server.
    old = (p.avatar_url or '').strip()
    try:
        parts = urlsplit(old)
        if parts.scheme == 'https' and parts.netloc and not parts.username and not parts.password:
            return old
    except ValueError:
        pass
    return ''


def details_dict(user, p=None, viewer=None):
    p = p or profile(user)
    viewer = viewer or user
    return {
        'nickname': display_name(user, p), 'avatar_url': avatar_url(user, p, viewer),
        'has_avatar': bool(p.avatar.name or p.avatar_url),
        'real_name': p.real_name, 'company_name': p.company_name, 'phone': p.phone,
        'phone_verified': False, 'wechat_bound': bool(p.openid) or user.websitewechatidentity_set.exists(),
        'confirmed': bool(p.profile_confirmed_at), 'notice_version': IDENTITY_NOTICE_VERSION,
        'details_confirmed': bool(p.details_confirmed_at and p.details_notice_version == DETAILS_NOTICE_VERSION),
        'details_notice_version': DETAILS_NOTICE_VERSION,
        'revision': p.revision, 'updated_at': p.updated_at.isoformat() if p.updated_at else None,
        'complete': bool(p.real_name and p.company_name and p.phone),
    }


def account_payload(user):
    p = profile(user)
    detail = details_dict(user, p)
    approved = can_create(user)
    result = {'id': user.pk, 'name': detail['nickname'], 'nickname': detail['nickname'],
              'avatar_url': detail['avatar_url'],
              'role': 'super_admin' if user.is_superuser else 'creator' if approved else 'reader',
              'can_create_books': approved,
              'super_admin': user.is_superuser, 'admin': user.is_superuser, 'profile': detail}
    if user.is_superuser:
        result.update(capacity=None, usage=None, usable=True)
    else:
        result.update(capacity=capacity(user), usage=usage(user), usable=available(user))
    return result


def private_response(response):
    response['Cache-Control'] = 'private, no-store'
    response['Vary'] = 'Cookie, Authorization'
    response['Referrer-Policy'] = 'no-referrer'
    return response
