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
[[ $appid =~ ^wx[[:alnum:]]{16}$ && $secret =~ ^[[:alnum:]]{32}$ ]] || exit 1
manage migrate books 0010_mobile_identity --noinput
umask 077
mkdir -p "/etc/systemd/system/$unit.d"
printf 'EBOOK_WECHAT_MP_APPID=%s\nEBOOK_WECHAT_MP_SECRET=%s\n' "$appid" "$secret" > /etc/ebook-mobile.env
unset secret
printf '[Service]\nEnvironmentFile=/etc/ebook-mobile.env\n' > "/etc/systemd/system/$unit.d/mobile-login.conf"
systemctl daemon-reload
systemctl restart "$unit"
sleep 3
for pair in 'iPhone MicroMessenger|oauth2/authorize' 'Mozilla|qrconnect'; do
  curl -sS --resolve ebook.joysundigitech.com:443:127.0.0.1 -A "${pair%|*}" -o /dev/null -w '%{redirect_url}' https://ebook.joysundigitech.com/ebook/wechat/website/start/ | grep -Fq "https://open.weixin.qq.com/connect/${pair#*|}?"
done
echo '手机与电脑授权跳转检查通过，请实测微信回调。'
