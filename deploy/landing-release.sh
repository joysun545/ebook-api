#!/bin/bash
# git fetch origin main && git show "$V:deploy/landing-release.sh" | bash -s -- "$V"
set -Eeuo pipefail
set +x
cd /root/ebook-api
v=${1:?请指定完整提交号}
base=a45509ca2ecd994d5a8107822b155cd66ca62458
unit=ebookplatform.service
fail() { echo "$*" >&2; exit 1; }
clean() {
    git diff --exit-code --stat --cached HEAD --
    git diff --exit-code --stat --
}
exec 9>/run/lock/ebook-share.lock
flock -n 9 || fail '其他 E·BOOK 发布正在运行。'
[[ $v =~ ^[0-9a-f]{40}$ && $(git rev-parse origin/main) == "$v" &&
   $(git rev-list -1 --parents "$v") == "$v $base" ]] || fail '远程版本或登录补丁基线不符。'
clean
git diff --exit-code --stat "$base" "$v" -- . \
    ':!app/books/'{website_wechat,views,test_embedded_login}.py ':!app/config/urls.py' \
    ':!app/templates/landing.html' ':!web/homepage/'{deploy.py,hero.html,homepage.css} \
    ':!web/pldp-bridge/'{landing.js,landing_patch.py} ':!deploy/landing-release.sh'
old=$(git rev-parse HEAD)
main=$(git rev-parse refs/heads/main)
branch=$(git branch --show-current)
live_pid() {
    pid=$(systemctl show "$unit" -p MainPID --value)
    [[ $pid -gt 0 && $(readlink -f "/proc/$pid/cwd") == "$PWD/app" ]] || fail 'E·BOOK 运行目录异常。'
}
manage() { python3 web/creator-review/manage_live.py "$pid" "$@"; }
live_pid
[[ $(systemctl show "$unit" -p ExecStartPre --value) != *migrate* ]] || fail '启动时有迁移任务，请先完成原部署。'
manage check
manage migrate books --check
appid=$(manage shell -v 0 -c 'from books.website_wechat import credentials; a,s=credentials(); print(a if s else "")' | tail -1)
[[ $appid =~ ^wx[[:alnum:]]{16}$ ]] || fail '网站应用登录凭据未就绪。'

backup=$(mktemp -d /root/ebook-landing.XXXXXXXX)
echo "备份目录 $backup"
printf '%s %s\n' "$branch" "$old" > "$backup/previous"
git diff --name-only --no-renames "$base" "$v" > "$backup/files"
mapfile -t files < "$backup/files"
git ls-tree -r --name-only HEAD -- "${files[@]}" | tar -cf "$backup/files.tar" -T -
case $main in
    "$base"|"$v")
        [[ $branch == main ]] || fail '当前不是 main 分支。'
        release=main
        target=$v ;;
    de09206a7225d6910f9560bd467828bd18fd3d8b|1f554301c84758d5e6e2881f768aea738ef8b587|efac78da97db400230efe1d09f1db472e6fd6a25)
        # Build a login-only commit in a private index. Never merge pending releases.
        release=ebook-login-${v:0:12}
        [[ $branch == main || $branch == "$release" ]] || fail '当前分支不是已知部署版本。'
        staged() { GIT_INDEX_FILE="$backup/index" git "$@"; }
        staged read-tree "$main"
        git diff --binary --no-renames --unified=3 "$base" "$v" | staged apply --cached
        tree=$(staged write-tree)
        if git show-ref -q --verify "refs/heads/$release"; then
            target=$(git rev-parse "refs/heads/$release")
            [[ $(git show -s --format='%T %P' "$target") == "$tree $main" ]] || fail '本地登录分支已有其他改动。'
        else
            target=$(git -c user.name='EBOOK Deploy' -c user.email=deploy@localhost \
                commit-tree "$tree" -p "$main" -m "EBOOK login only from $v")
            git branch "$release" "$target"
        fi ;;
    *) fail '服务器版本不在已核实范围，未更新代码。' ;;
esac

rollback() {
    trap - EXIT
    echo "验收未完成，核对原版本 $old" >&2
    if [[ $old != "$target" && $(git rev-parse HEAD) == "$target" && $(git branch --show-current) == "$release" ]]; then
        clean
        if [[ $release == main ]]; then git reset --keep "$old"; else git switch --no-overwrite-ignore main; fi
        systemctl restart "$unit"
        echo "已恢复 $old" >&2
    fi
    exit 1
}
trap rollback EXIT
if [[ $old != "$target" ]]; then
    if [[ $release == main ]]; then git merge --ff-only --no-overwrite-ignore "$target"; else git switch --no-overwrite-ignore "$release"; fi
    test "$(git rev-parse HEAD)" = "$target"
    manage check
    systemctl restart "$unit"
fi

# Check the local HTTPS virtual host only. Keep CSRF, session cookies and OAuth state in memory.
python3 - "$appid" <<'PY'
import http.client, http.cookies, json, re, socket, ssl, sys, time
from urllib.parse import parse_qs, urlsplit

host = 'ebook.joysundigitech.com'
origin = 'https://' + host
callback = '/ebook/wechat/website/callback/?embedded=1'
tls = ssl.create_default_context()
def check(ok, message):
    if not ok:
        raise SystemExit(message)

def request(path, headers=None):
    conn = http.client.HTTPSConnection(host)
    with tls.wrap_socket(socket.create_connection(('127.0.0.1', 443), 12), server_hostname=host) as conn.sock:
        conn.request('POST' if headers else 'GET', path, headers=headers or {})
        r = conn.getresponse()
        return r.status, r.headers, r.read()

for attempt in range(8):
    code, headers, page = request('/ebook/')
    if code not in (502, 503, 504):
        break
    time.sleep(2)
check(code == 200 and page.count(b'id="loginModal"') == page.count(b'id="qrSlot"') == 1, f'首页登录框异常 HTTP {code}')
cookies = http.cookies.SimpleCookie()
for line in headers.get_all('Set-Cookie', []):
    cookies.load(line)
csrf = re.search(rb'data-csrf="([a-zA-Z0-9]{64})"', page)
check(csrf and cookies, '首页缺少 CSRF 或 Cookie。')
code, headers, body = request('/ebook/wechat/website/qr/', {
    'Origin': origin, 'Referer': origin + '/ebook/', 'X-CSRFToken': csrf[1].decode(),
    'Cookie': '; '.join(m.OutputString(attrs=[]) for m in cookies.values()),
})
check(code == 200 and headers.get_content_type() == 'application/json', f'二维码请求失败 HTTP {code}')
url = urlsplit(json.loads(body)['url'])
check((url.scheme, url.netloc, url.path) == ('https', 'open.weixin.qq.com', '/connect/qrconnect'), '微信授权地址异常。')
params = parse_qs(url.query, keep_blank_values=True)
for k, value in dict(appid=sys.argv[1], scope='snsapi_login', response_type='code',
                     redirect_uri=origin + callback, login_type='jssdk', self_redirect='true').items():
    check(params.get(k) == [value], '授权参数异常 ' + k)
check(len(params.get('state', [])) == 1 and re.fullmatch(r'[\w-]{43}', params['state'][0], re.ASCII), '微信 state 异常。')
code, headers, _ = request(callback)
check(code == 200 and headers.get_all('X-Frame-Options') == ['SAMEORIGIN'], f'回调框架策略异常 HTTP {code}')
csp = headers.get_all('Content-Security-Policy', [])
check(len(csp) == 1 and "frame-ancestors 'self'" in map(str.strip, csp[0].split(';')), '回调 CSP 异常。')
print('PASS 本机 HTTPS 首页、CSRF、微信二维码地址与内嵌回调响应头')
PY
live_pid
systemctl is-active "$unit"
test "$(git rev-parse HEAD)" = "$target"
clean
trap - EXIT
echo "PASS $release $target"
if [[ $release != main ]]; then
    echo "仅应用登录补丁 $v，main 保留在 $main。重复执行相同命令只复验。"
    echo '仅在计划部署完整新版时，先确认工作区干净，再 git switch main 并按新版流程部署。'
fi
