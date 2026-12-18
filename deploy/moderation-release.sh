#!/bin/bash
# Extract this script from the desired Git commit before deploying; see moderation.md.
set -Eeuo pipefail
set +x
cd /root/ebook-api
unit=ebookplatform.service
worker=ebook-moderation.service
host=ebook.joysundigitech.com
static=/var/www/ebook-static/ebook
service=/etc/systemd/system/$worker
dropin=/etc/systemd/system/$unit.d/ebook-audit.conf
prestart=/etc/systemd/system/$unit.d/ebook-audit-migrate.conf
envfile=/etc/ebook-audit.env
config=deploy/moderation-config.py
fail() { echo "$*" >&2; exit 1; }
[[ $EUID == 0 ]] || fail '请在服务器 root 终端执行。'
if [[ ${1:-} == --show ]]; then exec python3 "$config" show; fi
exec 9>/run/lock/ebook-share.lock
flock -n 9 || fail '另一个发布任务正在运行。'
live_pid() {
    pid=$(systemctl show "$unit" -p MainPID --value)
    [[ $pid -gt 0 && $(readlink -f "/proc/$pid/cwd") == "$PWD/app" ]]
}
manage() { python3 web/creator-review/manage_live.py "$pid" "$@"; }
verify() {
    systemctl is-active "$unit"
    systemctl is-active "$worker"
    live_pid
    manage migrate books --check
    python3 "$config" check --pid "$pid"
    manage shell -v 0 -c 'import runpy; runpy.run_path("../deploy/moderation-config.py")["check_encrypted"]()'
    manage moderate_books --check-wechat
    echo '本机回调和小程序凭证检查通过。真实图片异步回调仍需发布测试画册验证。'
}
if [[ ${1:-} == --verify ]]; then verify; exit; fi
if [[ ${1:-} == --status ]]; then live_pid; manage moderate_books --status; exit; fi
target=${1:-}
[[ $target =~ ^[0-9a-f]{40}$ && $# -le 2 && (${2:-} == '' || $2 == --import) ]] || fail '用法  bash moderation-release.sh 完整提交号 [--import]'
manual=()
if [[ ${2:-} == --import ]]; then manual+=(--manual); fi
[[ $(git branch --show-current) == main && $(git rev-parse origin/main) == "$target" ]] || fail '分支或远程提交不匹配。'
old=$(git rev-parse HEAD)
git merge-base --is-ancestor "$old" "$target"
git cat-file -e "$target:app/books/migrations/0012_hold_legacy.py"
git diff --exit-code --stat HEAD --
[[ -d "$static" ]] || fail '找不到 Nginx 静态目录。'
live_pid || fail '主服务未运行或工作目录不符。'
nginx -t
for f in "$service" "$dropin" "$prestart"; do
    [[ ! -L "$f" ]] || fail "$f 是外部链接，停止部署。"
    if [[ -e "$f" ]]; then
        grep -Fxq '# Managed by EBOOK moderation-release.sh' "$f" || fail "$f 已有其他配置，停止部署。"
    fi
done
if [[ ! -e "$service" && $(systemctl show "$worker" -p LoadState --value) != not-found ]]; then
    fail '已存在同名 worker，请先检查现有配置。'
fi
if [[ -e "$envfile" || -L "$envfile" ]]; then
    [[ -f "$envfile" && ! -L "$envfile" ]] || fail '微信回调凭据文件异常。'
fi
backup=$(mktemp -d /root/ebook-audit.XXXXXXXX)
echo "受保护的备份目录 $backup"
echo "$old" > "$backup/commit"
cp -a "$static" "$backup/static"
for f in "$service" "$dropin" "$envfile" "$prestart"; do
    if [[ -f "$f" ]]; then cp -p "$f" "$backup/"; fi
done
running=0
enabled=0
systemctl is-active --quiet "$worker" && running=1
systemctl is-enabled --quiet "$worker" && enabled=1
# Resolve the exact interpreter and database BEFORE changing the working tree.
py=$(manage shell -v 0 -c 'import sys; print(sys.executable)' | tail -n 1)
[[ $py =~ ^/[a-zA-Z0-9._/-]+$ && -x $py ]] || fail '无法确定服务的 Python 解释器。'
db=$(manage shell -v 0 -c 'from django.db import connection; from pathlib import Path; print(Path(connection.settings_dict["NAME"]).resolve() if connection.vendor=="sqlite" else "-")' | tail -n 1)
if [[ "$db" == - ]]; then
    manage dumpdata --all -v 0 > "$backup/database.json"
    test -s "$backup/database.json"
else
    [[ -f "$db" ]] || fail '找不到运行中服务的 SQLite 数据库。'
    git show "$target:$config" | python3 - backup --database "$db" --destination "$backup/database.sqlite3"
fi
# Do not install packages in Ubuntu's system Python. Use a private path if no venv.
pathline=
vendor=
check_crypto='from cryptography import __version__; from cryptography.hazmat.primitives.ciphers import Cipher; assert tuple(map(int, __version__.split(".")[:3])) >= (46,0,5)'
if ! manage shell -v 0 -c "$check_crypto" >/dev/null 2>&1; then
    package='cryptography>=46.0.5'
    if "$py" -c 'import sys; sys.exit(sys.prefix == sys.base_prefix)'; then
        "$py" -m pip --version >/dev/null 2>&1 || "$py" -m ensurepip
        "$py" -m pip install --disable-pip-version-check --only-binary=:all: "$package"
    else
        if ! "$py" -m pip --version >/dev/null 2>&1; then
            apt-get update
            DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-pip
        fi
        vendor=$(mktemp -d /opt/ebook-audit-python.XXXXXXXX)
        "$py" -m pip install --disable-pip-version-check --only-binary=:all: --target "$vendor" "$package"
        chmod 755 "$vendor"
        basepath=$(git show "$target:$config" | python3 - path --pid "$pid")
        pathline="Environment=PYTHONPATH=$vendor${basepath:+:$basepath}"
        PYTHONPATH="$vendor" "$py" -c "$check_crypto"
    fi
elif [[ -f "$dropin" ]]; then
    pathline=$(sed -n '/^Environment=PYTHONPATH=\/opt\/ebook-audit-python\./p' "$dropin")
fi

# No secrets in git, shell history or process arguments.
git show "$target:$config" | python3 - prepare --pid "$pid" "${manual[@]}"
cutover=0
rollback() {
    trap - ERR
    if (( BASH_SUBSHELL )); then exit 1; fi
    set +e
    if (( cutover )); then
        echo "已进入历史画册下架迁移阶段，保留新版和当前数据库，禁止回启旧版。备份目录 $backup" >&2
        echo "请在服务器检查 journalctl -u $unit -u $worker -n 60，排除故障后按 deploy/moderation.md 恢复。" >&2
        exit 1
    fi
    echo "迁移前部署失败，恢复上一版 $old。不覆盖当前数据库。" >&2
    if [[ -f "$service" ]]; then
        systemctl stop "$worker"
        if [[ $enabled == 0 ]]; then systemctl disable "$worker"; fi
    fi
    for f in "$service" "$dropin" "$envfile" "$prestart"; do
        if [[ -f "$backup/${f##*/}" ]]; then
            cp -p "$backup/${f##*/}" "$f"
        elif [[ -f "$f" ]]; then
            mv "$f" "$backup/failed-${f##*/}"
        fi
    done
    if [[ $(git rev-parse HEAD) == "$target" && "$target" != "$old" ]]; then
        git reset --keep "$old" || echo '请核对工作树，未强制覆盖本地文件。' >&2
    fi
    cp -a "$backup/static/." "$static/"
    systemctl daemon-reload
    systemctl restart "$unit"
    if [[ $running == 1 ]]; then systemctl restart "$worker"; fi
    exit 1
}
trap rollback ERR
if [[ $running == 1 ]]; then systemctl stop "$worker"; fi
git merge --ff-only "$target"
install -D -m 0644 deploy/ebook-moderation.service "$service"
{
    echo '# Managed by EBOOK moderation-release.sh'
    echo '[Service]'
    if [[ -n "$pathline" ]]; then echo "$pathline"; fi
    echo "EnvironmentFile=$envfile"
} > "$backup/dropin"
install -D -m 0644 "$backup/dropin" "$dropin"
if [[ -z "$vendor" ]]; then manage check; fi
git ls-files app/static/ebook/ > "$backup/manifest"
test -s "$backup/manifest"
while read -r f; do
    dest="$static/${f#app/static/ebook/}"
    git show "HEAD:$f" | cmp - "$f"
    install -D -m 0644 "$f" "$dest.new.$$"
    mv -f "$dest.new.$$" "$dest"
done < "$backup/manifest"
# Stop all old publishers before moving their public snapshots to HeldPublication.
# Do not start the new server unless migration succeeds, including on a reboot.
{
    echo '# Managed by EBOOK moderation-release.sh'
    echo '[Service]'
    echo 'TimeoutStartSec=10min'
    echo "ExecStartPre=$py $PWD/app/manage.py check"
    echo "ExecStartPre=$py $PWD/app/manage.py migrate books --noinput"
} > "$backup/prestart"
install -D -m 0644 "$backup/prestart" "$prestart"
cutover=1
systemctl daemon-reload
systemctl restart "$unit"
fetch() {
    local status
    status=$(curl -q --noproxy '*' -fsS --max-time 15 --retry 6 --retry-delay 2 --retry-connrefused \
        --resolve "$host:443:127.0.0.1" "https://$host/ebook/$1" -o "$backup/response" -w '%{http_code}')
    test "$status" = 200 && test -s "$backup/response"
}
fetch ''
live_pid
manage showmigrations books | grep -F '[X] 0012_hold_legacy'
manage migrate books --check
mv "$prestart" "$backup/migrated.conf"
systemctl daemon-reload
manage shell -v 0 -c "$check_crypto"
python3 "$config" check --pid "$pid"
while read -r f; do
    fetch "static/ebook/${f#app/static/ebook/}?audit=$target"
    cmp "$f" "$backup/response"
done < "$backup/manifest"
systemctl enable "$worker"
systemctl restart "$worker"
worker_pid=$(systemctl show "$worker" -p MainPID --value)
sleep 4
systemctl is-active "$unit"
systemctl is-active "$worker"
test "$worker_pid" -gt 0
test "$(systemctl show "$worker" -p MainPID --value)" = "$worker_pid"
git diff --exit-code --stat HEAD --
test "$(git rev-parse HEAD)" = "$target"
trap - ERR
echo "PASS Web、后端、审核服务和本机 HTTPS 检查通过 $target"
echo '在服务器运行 bash deploy/moderation-release.sh --show 查看回调信息。'
echo '小程序后台保存消息推送后，运行 bash deploy/moderation-release.sh --verify 并测试新画册发布。'
