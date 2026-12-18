#!/bin/bash
set -euo pipefail
cd /root/ebook-api
unit=ebookplatform.service
pid=$(systemctl show "$unit" -p MainPID --value)
test "$(readlink -f /proc/$pid/cwd)" = "$PWD/app"
manage() { python3 web/creator-review/manage_live.py "$pid" "$@"; }
manage check
manage shell -c 'from books.website_wechat import enabled; assert enabled(), "Website login credentials missing"'
read -rp '服务号 AppID: ' appid </dev/tty
read -rsp '服务号 AppSecret: ' secret </dev/tty
echo
[[ $appid =~ ^wx[[:alnum:]]{16}$ && $secret =~ ^[[:alnum:]]{32}$ ]] || { echo '服务号凭证格式错误'; exit 1; }
umask 077
backup=$(mktemp -d /root/ebook-login.XXXXXXXX)
echo "登录绑定备份目录 $backup"
manage shell -c 'from books.models import WebsiteWechatIdentity as W; import json,sys; json.dump(list(W.objects.values("id","user_id","appid","openid")),sys.stdout)' --verbosity 0 > "$backup/bindings.json"
python3 -m json.tool "$backup/bindings.json" >/dev/null
envfile=/etc/ebook-mobile.env
dropin="/etc/systemd/system/$unit.d/mobile-login.conf"
for f in "$envfile" "$dropin"; do
  if [[ -f "$f" ]]; then cp -p "$f" "$backup/"; fi
done
restore_config() {
  trap - ERR
  for f in "$envfile" "$dropin"; do
    if [[ -f "$backup/${f##*/}" ]]; then
      cp -p "$backup/${f##*/}" "$f"
    elif [[ -f "$f" ]]; then
      mv "$f" "$backup/failed-${f##*/}"
    fi
  done
  systemctl daemon-reload
  systemctl restart "$unit"
  echo '已恢复原登录配置，保留新增数据库字段。' >&2
}
manage migrate books 0010_mobile_identity --noinput
trap restore_config ERR
mkdir -p "/etc/systemd/system/$unit.d"
printf 'EBOOK_WECHAT_MP_APPID=%s\nEBOOK_WECHAT_MP_SECRET=%s\n' "$appid" "$secret" > /etc/ebook-mobile.env
chmod 600 "$envfile"
unset secret
printf '[Service]\nEnvironmentFile=/etc/ebook-mobile.env\n' > "/etc/systemd/system/$unit.d/mobile-login.conf"
systemctl daemon-reload
systemctl restart "$unit"
sleep 3
for pair in 'iPhone MicroMessenger|oauth2/authorize' 'Mozilla|qrconnect'; do
  curl --retry 5 --retry-connrefused --max-time 10 -sS --resolve ebook.joysundigitech.com:443:127.0.0.1 -A "${pair%|*}" -o /dev/null -w '%{redirect_url}' https://ebook.joysundigitech.com/ebook/wechat/website/start/ | grep -Fq "https://open.weixin.qq.com/connect/${pair#*|}?"
done
trap - ERR
echo '手机与电脑授权跳转检查通过，请实测微信回调。'
