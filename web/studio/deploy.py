"""Install the single-screen E·BOOK studio shelf into its template."""
import argparse
import os
from pathlib import Path
import re
import shutil
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("template", type=Path)
parser.add_argument("--apply", action="store_true")
args = parser.parse_args()
target = args.template.resolve(strict=True)
source = target.read_text(encoding="utf-8")
shelf = re.compile(r'<main id="shelf"[^>]*>.*?</main>', re.S)
if source.count("</head>") != 1 or 'id="editor"' not in source or 'id="reader"' not in source:
    parser.error("请选择 E·BOOK 创作页 app.html 模板。")
directory = Path(__file__).resolve().parent
markup = (directory / "shelf.html").read_text(encoding="utf-8")
patched, count = shelf.subn(lambda _: markup.rstrip(), source)
if count != 1:
    parser.error("未找到唯一的画册主页内容区。")
patched = patched.replace(
    '<button id="library">我的书架</button>',
    '<button id="library">我的画册</button>',
).replace("<title>EBookPlatform · 云端书房</title>", "<title>E·BOOK · 企业画册</title>")
button = '<button type="button" id="readerFullscreen" aria-pressed="false">全屏阅读</button>'
share_button = '<button type="button" id="readerShare" hidden>分享</button>'
share_sign_in = (
    '<dialog id="readerShareSignIn" aria-labelledby="readerShareSignInTitle">'
    '<h2 id="readerShareSignInTitle">请先使用微信登录，再分享这本画册</h2>'
    '<a class="button primary" href="/ebook/?login=1">微信登录</a>'
    '<form method="dialog"><button>关闭</button></form></dialog>'
)
patched = patched.replace(share_button, "").replace(share_sign_in, "")
patched = patched.replace(button, "")
next_page = '<button id="next">下一页 →</button>'
if patched.count(next_page) != 1 or 'id="readerFullscreen"' in patched:
    parser.error("未找到唯一的阅读器翻页工具栏。")
patched = patched.replace(next_page, next_page + share_button + button, 1)
share_dialog = '<dialog id="shareDialog">'
if patched.count(share_dialog) != 1 or 'id="readerShare"' in source.replace(share_button, ""):
    parser.error("未找到唯一的分享弹窗或阅读工具栏已有其他分享按钮。")
patched = patched.replace(share_dialog, share_sign_in + share_dialog, 1)
miniapp_marker = '{% if miniapp_workbench %}<meta name="ebook-miniapp-workbench" content="1">{% endif %}'
patched = patched.replace(miniapp_marker, "")
miniapp_sdk = '{% if miniapp_workbench %}<script src="https://res.wx.qq.com/open/js/jweixin-1.6.0.js" async></script>{% endif %}'
patched = patched.replace(miniapp_sdk, "")
patched = patched.replace("</head>", miniapp_marker + miniapp_sdk + "</head>", 1)
patched = re.sub(
    r"<!-- EBOOK STUDIO BEGIN -->.*?<!-- EBOOK STUDIO END -->\s*",
    "",
    patched,
    flags=re.S,
)
app_asset = re.compile(r"""(ebook/app\.js(?:['"]\s*%\})?)(\?[^"']*)?(?=["'])""")
def version_app(match):
    query = (match[2] or "?")[1:].split("&")
    fields = [field for field in query if field and not field.startswith("shelf=")]
    return match[1] + "?" + "&".join([*fields, "shelf=webview3"])

patched, count = app_asset.subn(version_app, patched)
if count != 1:
    parser.error("未找到唯一的画册主页脚本引用。")

background_asset = re.compile(r"""(ebook/background-library\.js(?:['"]\s*%\})?)(\?[^"']*)?(?=["'])""")
patched = background_asset.sub(version_app, patched)

css = (directory / "studio.css").read_text(encoding="utf-8")
script = "\n".join(
    (directory / file).read_text(encoding="utf-8")
    for file in ("browser-dialogs.js", "studio.js", "reader-fullscreen.js", "reader-share.js")
)
block = f"<!-- EBOOK STUDIO BEGIN -->\n<style>\n{css}</style>\n<script>\n{script}</script>\n<!-- EBOOK STUDIO END -->\n"
patched = patched.replace("</head>", block + "</head>", 1)
if patched == source:
    print(f"已应用 {target}")
elif not args.apply:
    print(f"模板检查通过 {target}")
else:
    backup = Path(tempfile.mkdtemp(prefix="ebook-studio-backup-", dir=target.parent)) / target.name
    shutil.copy2(target, backup)
    fd, name = tempfile.mkstemp(prefix=".ebook-studio-", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(patched)
        shutil.copymode(target, temporary)
        if os.geteuid() == 0:
            info = target.stat()
            os.chown(temporary, info.st_uid, info.st_gid)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"已更新 {target}\n备份 {backup}")
