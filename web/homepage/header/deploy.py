"""Install the JoySun portal and application header layouts."""
import argparse
import json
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
if source.count("</head>") != 1 or "<header" not in source:
    parser.error("请选择具有完整页面结构的 JoySun 首页模板。")
directory = Path(__file__).resolve().parent
css = (directory / "header.css").read_text(encoding="utf-8")
shadow = json.dumps((directory / "shadow.css").read_text(encoding="utf-8"))
js = (directory / "header.js").read_text(encoding="utf-8")
patched = re.sub(
    r"<!-- JOYSUN PORTAL HEADER BEGIN -->.*?<!-- JOYSUN PORTAL HEADER END -->\s*",
    "",
    source,
    flags=re.S,
)
block = (
    "<!-- JOYSUN PORTAL HEADER BEGIN -->\n"
    f"<style>\n{css}</style>\n"
    f"<script>\n{js}\n"
    f"window.addEventListener('load', () => updateJoySunHeader({shadow}), {{once: true}});"
    "</script>\n"
    "<!-- JOYSUN PORTAL HEADER END -->\n"
)
patched = patched.replace("</head>", block + "</head>", 1)
if patched == source:
    print(f"已应用 {target}")
elif not args.apply:
    print(f"模板检查通过 {target}")
else:
    backup = Path(tempfile.mkdtemp(prefix="joysun-portal-header-backup-", dir=target.parent)) / target.name
    shutil.copy2(target, backup)
    fd, name = tempfile.mkstemp(prefix=".joysun-portal-header-", dir=target.parent)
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
