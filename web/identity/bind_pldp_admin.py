"""Run via E·BOOK manage.py shell after exporting a verified PLDP administrator."""
import json
import sys
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction

from books.models import PlatformAudit, Profile


def bind_admin(identity):
    appid = identity.get("appid")
    openid = identity.get("openid")
    if not appid or appid != settings.WX_APPID:
        raise SystemExit("两端微信 AppID 不一致，需要先验证并绑定 E·BOOK 的微信身份。")
    if not isinstance(openid, str) or not openid.strip() or len(openid) > 128:
        raise SystemExit("指定的 PLDP 管理员缺少有效的微信身份。")

    with transaction.atomic():
        profile = Profile.objects.select_for_update().filter(openid=openid).first()
        if profile is None:
            user = User(username=f"wx_{uuid4().hex[:24]}", first_name="平台管理员")
            user.set_unusable_password()
            user.save()
            Profile.objects.create(user=user, openid=openid)
        else:
            user = User.objects.select_for_update().get(pk=profile.user_id)
        if not user.is_active:
            raise SystemExit("对应的 E·BOOK 账号已停用，请先核对账号状态。")
        if user.is_superuser and user.is_staff:
            print(f"E·BOOK 用户 #{user.pk} 已是超级管理员")
            return

        before = {"is_superuser": user.is_superuser, "is_staff": user.is_staff}
        user.is_superuser = user.is_staff = True
        user.save(update_fields=["is_superuser", "is_staff"])
        PlatformAudit.objects.create(
            actor=user,
            action="bootstrap_pldp_super_admin",
            target=str(user.pk),
            before=before,
            after={"is_superuser": True, "is_staff": True, "pldp_user_id": identity["user_id"]},
        )
        print(f"已绑定 E·BOOK 超级管理员 #{user.pk}")


bind_admin(json.load(sys.stdin))
