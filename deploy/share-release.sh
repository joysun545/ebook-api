#!/bin/bash
set -Eeuo pipefail
cd /root/ebook-api
unit=ebookplatform.service
host=ebook.joysundigitech.com
static=/var/www/ebook-static/ebook
target=${1:?commit required}
exec 9>/run/lock/ebook-share.lock
flock -n 9
old=$(git rev-parse HEAD)
test "$(git branch --show-current)" = main
test "$(git rev-parse origin/main)" = "$target"
git merge-base --is-ancestor "$old" "$target"
git diff --exit-code --stat HEAD
test -d "$static"
pid=$(systemctl show "$unit" -p MainPID --value)
test "$(readlink -f /proc/$pid/cwd)" = "$PWD/app"
nginx -t
backup=$(mktemp -d /root/ebook-share.XXXXXXXX)
echo "备份目录 $backup"
echo "$old" > "$backup/commit"
cp -a "$static" "$backup/static"
git merge --ff-only "$target"
restore() {
    trap - ERR
    echo "部署失败，恢复到 $old" >&2
    git reset --keep "$old" || echo '请检查 Git 工作区' >&2
    cp -a "$backup/static/." "$static/" || echo '静态文件恢复失败' >&2
    systemctl restart "$unit" || echo '服务重启失败' >&2
    exit 1
}
trap restore ERR
python3 web/creator-review/manage_live.py "$pid" check
git ls-files app/static/ebook/ > "$backup/manifest"
test -s "$backup/manifest"
while read -r file; do
    dest="$static/${file#app/static/ebook/}"
    git show "HEAD:$file" | cmp - "$file"
    install -D -m 0644 "$file" "$dest.new.$$"
    mv -f "$dest.new.$$" "$dest"
    cmp "$file" "$dest"
done < "$backup/manifest"
systemctl restart "$unit"
get() {
    curl -fsS --max-time 15 --retry 4 --retry-delay 2 --retry-connrefused \
      --resolve "$host:443:127.0.0.1" "https://$host/ebook/$1" -o "$backup/response"
}
key=00000000-0000-0000-0000-000000000000
get "read/$key/"
grep -q 'updateAppMessageShareData' "$backup/response"
grep -q 'updateTimelineShareData' "$backup/response"
grep -q 'shareDescription' "$backup/response"
while read -r file; do
    get "static/ebook/${file#app/static/ebook/}?audit=$target"
    cmp "$file" "$backup/response"
done < "$backup/manifest"
git diff --exit-code --stat HEAD
test "$(git rev-parse HEAD)" = "$target"
systemctl is-active "$unit"
trap - ERR
echo "PASS Git、模板、静态文件和本机 Nginx 响应检查通过，静态资源 $(wc -l < "$backup/manifest") 项"
git log -1 --oneline
if get "api/read/$key/signature/?url=https://$host/ebook/read/$key/" && grep -q '"signature"' "$backup/response"; then
    echo "PASS 服务号 JS-SDK 签名可用，请在微信内实测卡片"
else
    echo "WARN 服务号签名不可用，请检查服务号凭据、出口 IP 白名单与网络"
fi
