# 小程序扫码登录电脑

本次添加网页登录方式「用 E·BOOK 小程序扫码」。网页和已登录小程序通过 E·BOOK 的一次性挑战完成确认，新的扫码方式无需微信网站应用或 PLDP 服务。账号解析使用已有 `/ebook/api/wechat-login/`。

## 手动部署

适用于当前运行 `ba4423d` 或 `81002c6` 部署文件的 E·BOOK 服务器。如果此前部署过独立微信网站应用版，请先恢复该版本上线前的应用代码备份。服务器的微信小程序配置须与导入小程序时选择的 AppID 一致。

在服务器 root 终端运行：

```bash
(
  set -euo pipefail
  repo=/root/ebook-api
  service=ebookplatform.service
  git -C "$repo" fetch origin main
  git -C "$repo" merge --ff-only origin/main

  pid=$(systemctl show "$service" -p MainPID --value)
  test "$pid" -gt 0
  app=$(readlink -f "/proc/$pid/cwd")
  test -f "$app/manage.py"

  static_root=$(nginx -T | awk '
    $1 == "location" { active = ($2 == "/ebook/static/" || $3 == "/ebook/static/") }
    active && $1 == "alias" { sub(/;$/, "", $2); print $2; active = 0 }
    $1 == "}" { active = 0 }
  ' | sort -u)

  if [[ -z "$static_root" || "$static_root" == *$'\n'* ]]; then
    echo '未找到唯一的 E·BOOK 静态目录'
    exit 1
  fi

  release="$repo/web/creator-review"
  python3 "$release/deploy.py" "$app" "$static_root"
  python3 "$release/deploy.py" "$app" "$static_root" --apply
  python3 "$release/manage_live.py" "$pid" check
  python3 "$release/manage_live.py" "$pid" migrate --noinput
  systemctl restart "$service"
  systemctl is-active "$service"
  curl -fsS --retry 5 --retry-all-errors --retry-delay 2 --max-time 10 \
    https://ebook.joysundigitech.com/ebook/ | grep -F '用 E·BOOK 小程序扫码'
)
```

本次新增管理员微信身份绑定表。部署前请备份 E·BOOK 数据库。部署脚本打印应用文件备份目录。

## 扫码接口

浏览器使用同源 Cookie 和 CSRF 验证创建挑战、轮询和领取。小程序调用 `wechat-login/` 获取 E·BOOK Bearer 凭证，在明确同意后提交确认。二维码三分钟过期，并以一次性状态更新防止重复领取。扫码结果既不包含用户信息，也不包含登录凭证。

## 营业执照识别

原生小程序和网页申请表共用服务器本地的 Tesseract 中文 OCR。Ubuntu 安装：

```bash
apt-get update
apt-get install -y tesseract-ocr tesseract-ocr-chi-sim
tesseract --list-langs
```

列表应包含 `chi_sim` 和 `eng`。识别接口需要已登录。识别凭证在 30 分钟内有效，提交时须使用识别时的同一张图片。企业名称以服务端识别结果为准。
