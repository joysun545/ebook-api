"""Install the single-screen E·BOOK homepage into its template."""
import argparse
import base64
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
if source.count("</head>") != 1 or 'class="sitehead"' not in source:
    parser.error("请选择 E·BOOK 首页模板。")

hero = re.compile(r'(<main(?:\s[^>]*)?>)\s*<section class="editorial-hero"[^>]*>.*?</main>', re.S)
directory = Path(__file__).resolve().parent
artwork = base64.b64encode((directory / "corporate-catalogs.webp").read_bytes()).decode("ascii")
hero_markup = (directory / "hero.html").read_text(encoding="utf-8").replace("{{ARTWORK}}", artwork)
patched, sections = hero.subn(lambda match: match[1] + "\n" + hero_markup + "</main>", source)
patched = re.sub(r'<dialog id="loginModal"[^>]*>.*?</dialog>', '', patched, flags=re.S)
patched, titles = re.subn(r"<title>[^<]*</title>", "<title>E·BOOK · 企业宣传画册制作平台</title>", patched)
patched = re.sub(r'<a href="#(?:possibilities|experience)"[^>]*>.*?</a>', '', patched, flags=re.S)
patched, entries = re.subn(
    r'(<button\b[^>]*class="enter login-trigger"[^>]*>).*?(</button>)',
    r"\1登录/注册\2",
    patched,
    flags=re.S,
)
if (sections, entries, titles) != (1, 1, 1):
    parser.error("首页主视觉或登录入口结构与预期不符，已停止。")
patched = re.sub(
    r"<!-- EBOOK HOME BEGIN -->.*?<!-- EBOOK HOME END -->\s*",
    "",
    patched,
    flags=re.S,
)
css = Path(__file__).with_name("homepage.css").read_text(encoding="utf-8")
block = f'<!-- EBOOK HOME BEGIN -->\n<style>\n{css}</style>\n<!-- EBOOK HOME END -->\n'
patched = patched.replace("</head>", block + "</head>", 1)
if patched == source:
    print(f"已应用 {target}")
elif not args.apply:
    print(f"模板检查通过 {target}")
else:
    backup = Path(tempfile.mkdtemp(prefix="ebook-home-backup-", dir=target.parent)) / target.name
    shutil.copy2(target, backup)
    fd, name = tempfile.mkstemp(prefix=".ebook-home-", dir=target.parent)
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
