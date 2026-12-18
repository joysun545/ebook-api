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
metadata = (directory.parent / "sharing/share-meta.html").read_text(encoding="utf-8")
patched = re.sub(r"<!-- EBOOK SHARE META BEGIN -->.*?<!-- EBOOK SHARE META END -->\s*", "",
                 patched, flags=re.S)
patched = patched.replace("<title>E·BOOK · 企业画册</title>",
                          "<title>{% if share_preview %}{{ share_preview.title }} · E·BOOK"
                          "{% else %}E·BOOK · 企业画册{% endif %}</title>", 1)
patched = patched.replace("</head>", "<!-- EBOOK SHARE META BEGIN -->\n" + metadata
                          + "<!-- EBOOK SHARE META END -->\n</head>", 1)
button = '<button type="button" id="readerFullscreen" aria-pressed="false">全屏阅读</button>'
share_button = '<button type="button" id="readerShare" hidden>分享</button>'
guarded_button = '{% if can_share %}' + share_button + '{% endif %}'
patched = re.sub(r'<dialog id="readerShareSignIn"[^>]*>.*?</dialog>', "", patched, flags=re.S)
patched = patched.replace(guarded_button, "").replace(share_button, "")
patched = patched.replace(button, "")
next_page = '<button id="next">下一页 →</button>'
if patched.count(next_page) != 1 or 'id="readerFullscreen"' in patched:
    parser.error("未找到唯一的阅读器翻页工具栏。")
patched = patched.replace(next_page, next_page + guarded_button + button, 1)
share_dialog = '<dialog id="shareDialog">'
patched = re.sub(r'{% if can_share %}(<dialog id="shareDialog">.*?</dialog>){% endif %}',
                 r'\1', patched, flags=re.S)
share_channels = (directory / 'share-channels.html').read_text(encoding='utf-8').strip()
patched = re.sub(r'<div id="webShareChannels".*?</div></div></div>', '', patched, flags=re.S)
patched = patched.replace('<button id="closeShare">关闭</button>', share_channels + '<button id="closeShare">关闭</button>', 1)

if patched.count(share_dialog) != 1 or 'id="readerShare"' in source.replace(share_button, ""):
    parser.error("未找到唯一的分享弹窗或阅读工具栏已有其他分享按钮。")
share_marker = '{% if can_share %}<meta name="ebook-reader-share" content="1">{% endif %}'
patched = patched.replace(share_marker, "")
miniapp_marker = '{% if miniapp_workbench %}<meta name="ebook-miniapp-workbench" content="1">{% endif %}'
patched = patched.replace(miniapp_marker, "")
miniapp_sdk = '{% if miniapp_workbench %}<script src="https://res.wx.qq.com/open/js/jweixin-1.6.0.js" async></script>{% endif %}'
patched = patched.replace(miniapp_sdk, "")
patched = patched.replace("</head>", share_marker + miniapp_marker + miniapp_sdk + "</head>", 1)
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

patched = patched.replace("ebook/app.js' %}?v=share1", "ebook/app.js' %}?v=review1")
patched = patched.replace("ebook/book-binding-editor.js' %}?v=BF1", "ebook/book-binding-editor.js' %}?v=review1")
patched = patched.replace('id="publish">发布 / 更新</button>', 'id="publish">提交审核</button>')
patched = patched.replace('确认规则并发布', '确认规则并提交审核')
patched = patched.replace('访客无需登录。试用或权限到期后，分享链接同步冻结。',
                          '访客无需登录即可阅读，登录后才能转发。创作权限到期后，分享链接暂停访问。')
patched = patched.replace('<a class="button" href="/ebook/backgrounds/">背景素材库</a>',
                          '<a class="button" id="materialLibrary" href="/ebook/backgrounds/" hidden>背景素材库</a>')
notice = '<div id="reviewNotice" role="status" hidden></div>'
patched = patched.replace(notice, '')
identity = (directory / "publication-review.html").read_text(encoding="utf-8").strip()
patched = re.sub(r'<dialog id="reviewIdentity".*?</dialog>', '', patched, flags=re.S)
patched = re.sub(r'<dialog id="shareDialog">.*?</dialog>',
                 lambda item: identity + '{% if can_share %}' + item[0] + '{% endif %}',
                 patched, count=1, flags=re.S)

settings_button = '<button type="button" id="mobileEditorSettings" hidden>整书设置</button>'
settings_dialog = '<dialog id="mobileEditorPanel"><button type="button" id="mobileEditorClose">返回画布</button></dialog>'
patched = patched.replace(settings_button, "").replace(settings_dialog, "")
editor_workspace = '</div><div class="workspace">'
if patched.count(editor_workspace) != 1:
    parser.error("未找到唯一的编辑器工作区。")
patched = patched.replace(editor_workspace, notice + settings_button + editor_workspace, 1)
patched = re.sub(r'(<main id="editor"[^>]*>.*?)(</main>)',
                 lambda match: match[1] + settings_dialog + match[2], patched, count=1, flags=re.S)

css = (directory / "studio.css").read_text(encoding="utf-8")
script = "\n".join(
    (directory / file).read_text(encoding="utf-8")
    for file in ("browser-dialogs.js", "studio.js", "publication-review.js", "reader-fullscreen.js",
                 "wechat-share.js", "share-poster.js", "reader-share.js")
)
qr = (directory.parent / "miniapp/qrcode.js").read_text(encoding="utf-8")
# Keep the reader's encoder private even if the page loads another QR library.
script = "const ebookShareQr = (() => {\n" + qr + "\nreturn qrcode;\n})();\n" + script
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
