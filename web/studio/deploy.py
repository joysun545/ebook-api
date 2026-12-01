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
patched = patched.replace(button, "")
next_page = '<button id="next">下一页 →</button>'
if patched.count(next_page) != 1 or 'id="readerFullscreen"' in patched:
    parser.error("未找到唯一的阅读器翻页工具栏。")
patched = patched.replace(next_page, next_page + button, 1)
patched = re.sub(
    r"<!-- EBOOK STUDIO BEGIN -->.*?<!-- EBOOK STUDIO END -->\s*",
    "",
    patched,
    flags=re.S,
)
css = (directory / "studio.css").read_text(encoding="utf-8")
script = "\n".join(
    (directory / file).read_text(encoding="utf-8")
    for file in ("studio.js", "reader-fullscreen.js")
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
