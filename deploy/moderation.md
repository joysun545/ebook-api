# JSEBook 统一内容审核部署

适用于 Ubuntu 主机的 root 终端，后端目录 `/root/ebook-api`，主服务 `ebookplatform.service`，Nginx 对外域名 `ebook.joysundigitech.com`。预留数据库和静态目录的备份空间，选择低访问时段。迁移期间会短暂停服。

**历史分享会下架。** 首次运行迁移 0012 时，所有已发布版本都移到待补审表，保留原快照、分享标识和独立草稿。原链接要等作者补审通过才能再次访问。重复部署不会重复执行这次迁移。微信凭据或回调不通时，新提交的内容不能发布。

## 1. 服务器更新

先检查 **JSEBook 小程序**（`wxb86b724a2679ec4e`）的消息推送配置。若已有其他业务，请保留原 URL 和密钥，先安排原系统按事件分流。这个回调只处理图片安全结果，不能接管其他业务。首次部署如需沿用本小程序已有的 Token 与 EncodingAESKey，把下方 `bash "$SCRIPT" "$REV"` 改成 `bash "$SCRIPT" "$REV" --import`，在终端按提示输入。已有服务器参数时脚本会拒绝覆盖。

在 SSH 终端执行下列整段，在提示处输入交付的完整 40 位提交号。脚本要求版本与远端 main 一致，拒绝覆盖本地已跟踪文件的修改。切勿提前执行 `git pull`，部署脚本需要从运行中的旧版读取环境并备份。

```bash
bash <<'EOF'
set -Eeuo pipefail
cd /root/ebook-api
read -r -p '请输入交付的完整 Git 提交号 ' REV </dev/tty
[[ "$REV" =~ ^[0-9a-f]{40}$ ]]
git fetch origin main
test "$(git rev-parse origin/main)" = "$REV"
SCRIPT=$(mktemp)
trap 'rm -f "$SCRIPT"' EXIT
git show "$REV:deploy/moderation-release.sh" > "$SCRIPT"
bash "$SCRIPT" "$REV"
git log -1 --format='%H %s'
bash deploy/moderation-release.sh --status
EOF
```

部署会备份数据库、静态资源、原提交号和相关配置到 `/root/ebook-audit.*`。SQLite 采用在线备份并校验，其他数据库导出 Django 数据，使用外部数据库时还应保留数据库原生快照。备份含私密资料，请限制访问并按保留期限清理。安装依赖优先使用现有虚拟环境；使用系统 Python 时安装到独立的 `/opt/ebook-audit-python.*` 目录。脚本会在旧进程退出后通过临时 systemd 启动前命令执行迁移，成功后移除该命令，核对 Nginx 实际返回的静态文件，再启用审核进程 `ebook-moderation.service`。

## 2. 微信后台

在服务器交互终端单独执行以下命令。只把显示的两个密钥填到小程序后台，不要截图或发到聊天、工单和代码库。

```bash
cd /root/ebook-api
bash deploy/moderation-release.sh --show
```

- 在微信开发者平台选择 **JSEBook 小程序**。确认服务器使用小程序 AppID 和 AppSecret，沿用手机登录的 `WX_APPID`、`WX_SECRET` 或 `EBOOK_MINIAPP_APPID`、`EBOOK_MINIAPP_SECRET`。服务号的开发密钥和 IP 白名单无法代替小程序配置。
- 检查小程序服务端 API IP 白名单，保留原有地址并添加服务器的实际出口公网 IP。确认已具备文本内容安全 `msgSecCheck` 和音频图片内容安全 `mediaCheckAsync` 调用权限。若用网站微信身份关联作者，小程序与网站应用需关联到同一个微信开放平台账号。
- 在小程序「消息推送」选择 URL 方式，填写 `https://ebook.joysundigitech.com/ebook/security/callback/`，末尾保留斜线。按 `--show` 填入 Token 和 EncodingAESKey，选择 **安全模式（AES）** 和 **JSON**，保存并启用。服务也支持 XML。平台保存时可用 GET 验证网址，事件 POST 必须加密。若页面提供事件订阅，确认接收 `wxa_media_check`。
- 公网 HTTPS 需能直达回调和 `/ebook/security/media/` 下的限时签名图片。确保 Nginx、安全防护和 CDN 没有要求登录、重定向、拦截 POST、改写查询参数或缓存这些响应。服务器需可访问 `api.weixin.qq.com`，并保持系统时间同步。

## 3. 验收与排错

```bash
cd /root/ebook-api
bash deploy/moderation-release.sh --verify
bash deploy/moderation-release.sh --status
```

`--verify` 检查服务、迁移、本机 HTTPS GET 验签、模拟 AES 事件 POST 和小程序取令牌。它不能证明微信已能从公网下载图片或推送真实结果。请用同一微信登录更新后的小程序，分别从小程序和 Web 提交包含自有图片、书名与简介的小画册。提交后、审核通过后各执行一次 `--status`，检查文字通过、图片送审数、图片通过数和最终状态 `approved`，再验证分享链接。对历史画册也需由作者提交补审。无需仅因保存微信后台配置而重启服务。

若 `--verify` 报 `config`，先核对小程序凭据；报 `wx_40164`，先核对小程序服务器出口 IP 白名单。若已送审但图片一直未通过，检查公网回调、消息推送模式、服务器时间和微信能否拉取限时图片。不要粘贴密钥、完整回调 URL 参数、图片签名或原始日志到聊天中。

迁移前失败会尝试恢复旧代码和静态文件。**进入迁移阶段后禁止直接回退旧版、反向迁移或用旧库覆盖线上数据**，防止绕过审核和丢失新数据。先在服务器本地查看服务错误。

```bash
cd /root/ebook-api
systemctl status ebookplatform.service ebook-moderation.service --no-pager
journalctl -u ebookplatform.service -u ebook-moderation.service -n 60 --no-pager
```

排除依赖、磁盘或服务配置故障并确认工作树仍是本次目标提交后，若 Web 未启动，保留临时的 `ebook-audit-migrate.conf`，执行 `systemctl daemon-reload` 和 `systemctl restart ebookplatform.service`，它会先重试未完成的迁移。随后重新执行第 1 步（不带 `--import`）与第 3 步。不要删除历史待补审记录或跳过失败的迁移。

## 4. 创作权限与历史补审

- 游客可在小程序首页直接打开六页内置样册，也可浏览已经通过审核的分享画册。游客没有创作、上传和站内转发入口。网页会请求微信隐藏菜单，无法控制浏览器和操作系统提供的复制网址或截图功能。
- 普通微信用户在「我的书架」点「申请创作权限」，管理员在 Web 控制台审核企业申请。授权依据包括微信绑定、有效的管理员通过记录和账号创作开关。原有会员等级、旧试用标记都不能单独授权。已批准作者继续使用原有期限和容量限制。
- 作者可在书架点「补审原发布版」。核验通过后原链接恢复，当前草稿保持不变。若另行在编辑器中提交草稿并通过，该草稿会替换原版并沿用原链接。撤销发布会取消审核并使原链接永久失效。
- Web 端提示验证时，用同一微信打开 JSEBook，点「我的书架」登录，或在已登录状态点「刷新发布验证」，再回 Web 端重新提交。小程序身份在本服务的审核缓存里加密保存，90 分钟后失效。刷新身份不会授予创作权限或合并两个账号。
- 每次审核绑定提交时的内容和版本号。标题、简介、页标题和背景名称经微信文字检查，封面、内页、文档转换页、背景和纹理经微信图片检查。全部通过后才替换公开版。修改草稿会取消未完成的审核。更新未通过或回调超时，已批准的旧版继续可读。异常任务 45 分钟超时，须排查原因后重新提交。
- 提审前请同步小程序隐私保护指引，注明用户选择的图片、文件转换生成的书页、发布时的文字和图片内容安全检查。用实际已获批作者录制提交到审核通过的流程，附在审核材料中。请勿提供个人微信密码或服务器密钥。

相关微信接口见 [文本内容安全检查](https://developers.weixin.qq.com/miniprogram/dev/api-backend/open-api/sec-check/security.msgSecCheck.html) 和 [音频图片内容安全检查](https://developers.weixin.qq.com/miniprogram/dev/api-backend/open-api/sec-check/security.mediaCheckAsync.html)。
