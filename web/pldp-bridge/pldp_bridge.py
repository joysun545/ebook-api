"""E·BOOK client for the local PLDP identity service."""
import os
from urllib.parse import urlsplit
from uuid import uuid4

import requests
from django.conf import settings
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction

from .domain import RuleError
from .models import Profile

SESSION_KEY = "ebook_pldp_challenge"


def local_only():
    return os.environ.get("EBOOK_LOCAL_LOGIN_ONLY") == "1"


def enabled():
    return not local_only() and bool(os.environ.get("EBOOK_PLDP_BRIDGE_KEY"))


def call(action, payload):
    if local_only():
        raise RuleError("当前使用 E·BOOK 本地账号登录", 409)
    key = os.environ.get("EBOOK_PLDP_BRIDGE_KEY", "")
    if len(key) < 32:
        raise RuleError("微信授权服务尚未配置", 503)
    url = f"http://127.0.0.1:8001/pldp/web/portal/api/ebook/{action}/"
    try:
        response = requests.post(
            url, json=payload, headers={"Authorization": "Bearer " + key},
            timeout=20 if action == "start" else 5, allow_redirects=False,
        )
        result = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise RuleError("微信授权服务暂不可用", 502) from exc
    if not response.ok or result.get("code") != 0:
        if response.status_code == 410:
            raise RuleError("微信授权已失效，请重新开始", 410)
        raise RuleError("微信授权服务暂不可用", 502)
    return result["data"]


def display_fields(result, mobile):
    if mobile:
        link = result.get("url_link", "")
        parsed = urlsplit(link)
        if parsed.scheme != "https" or parsed.netloc not in {"wxaurl.cn", "wxmpurl.cn"}:
            raise RuleError("微信未返回有效的授权链接", 502)
        return {"url_link": link}
    image = result.get("image", "")
    if not image.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")):
        raise RuleError("微信未返回有效的登录二维码", 502)
    return {"image": image}


def verified_openid(identity):
    if not identity.get("appid") or identity["appid"] != settings.WX_APPID:
        raise RuleError("微信应用身份尚未匹配，请联系平台管理员", 503)
    openid = identity.get("openid")
    if not isinstance(openid, str) or not openid or len(openid) > 128:
        raise RuleError("微信身份核验失败", 403)
    return openid


def account_for(openid):
    identity = Profile.objects.select_related("user").filter(openid=openid)
    profile = identity.first()
    if profile is None:
        try:
            with transaction.atomic():
                user = User(username=f"wx_{uuid4().hex[:24]}", first_name="微信用户")
                user.set_unusable_password()
                user.save()
                profile = Profile.objects.create(user=user, openid=openid, can_create_books=False)
        except IntegrityError:
            profile = identity.first()
            if profile is None:
                raise
    if not profile.user.is_active:
        raise RuleError("账号已停用", 403)
    return profile.user
