"""Run via PLDP manage.py shell to export a uniquely identified administrator."""
import json
import os
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model

admins = get_user_model().objects.filter(is_superuser=True, is_active=True)
selected_id = os.environ.get("EBOOK_PLDP_ADMIN_ID")
if selected_id:
    admins = admins.filter(pk=selected_id)
candidates = list(admins.values("id", "wx_openid")[:2])
if len(candidates) != 1:
    raise SystemExit("无法唯一确定 PLDP 超级管理员，请核对账号后指定 EBOOK_PLDP_ADMIN_ID。")
admin = candidates[0]
if not admin["wx_openid"] or not settings.WECHAT_APPID:
    raise SystemExit("PLDP 超级管理员缺少已绑定的微信身份或应用配置。")
Path(os.environ["EBOOK_ADMIN_EXPORT"]).write_text(
    json.dumps({"appid": settings.WECHAT_APPID, "openid": admin["wx_openid"], "user_id": admin["id"]}),
    encoding="utf-8",
)
