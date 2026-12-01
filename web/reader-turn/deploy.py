"""Patch the served reader scripts and version their template URLs."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("template", type=Path)
parser.add_argument("static_root", type=Path)
parser.add_argument("--apply", action="store_true")
args = parser.parse_args()
directory = Path(__file__).resolve().parent
template = args.template.resolve(strict=True)
html = template.read_text(encoding="utf-8")
version = "turn=back1"

with tempfile.TemporaryDirectory(prefix="ebook-reader-turn-check-") as folder:
    work = Path(folder)
    updates = {}
    for name in ("book-structure", "book-reader"):
        asset = (args.static_root / "ebook" / f"{name}.js").resolve(strict=True)
        candidate = work / asset.name
        shutil.copy2(asset, candidate)
        patch = (directory / f"{name}.patch").read_bytes()
        command = ["patch", "--batch"]
        applied = subprocess.run(
            [*command, "--forward", "--dry-run", str(candidate)],
            input=patch, capture_output=True
        )
        if applied.returncode == 0:
            subprocess.run([*command, "--forward", str(candidate)], input=patch, check=True)
        else:
            reverse = subprocess.run(
                [*command, "-R", "--dry-run", str(candidate)], input=patch, capture_output=True
            )
            if reverse.returncode:
                parser.error(f"线上脚本与补丁版本不匹配 {asset}")
        if candidate.read_bytes() != asset.read_bytes():
            updates[asset] = candidate.read_bytes()

        pattern = rf"""(<script\b[^>]*\bsrc=["'][^>]*?ebook/{name}\.js(?:['"]\s*%\}})?)(\?[^"']*)?(?=["'])"""
        def version_url(match):
            query = (match[2] or "?")[1:]
            fields = [field for field in query.split("&") if field and not field.startswith("turn=")]
            return match[1] + "?" + "&".join([*fields, version])
        html, count = re.subn(pattern, version_url, html)
        if count != 1:
            parser.error(f"未找到唯一的脚本引用 {name}")

    if html != template.read_text(encoding="utf-8"):
        updates[template] = html.encode("utf-8")
    if not updates or not args.apply:
        print("已应用" if not updates else "模板和脚本检查通过")
    else:
        backup = Path(tempfile.mkdtemp(prefix="ebook-reader-turn-backup-", dir=template.parent))
        for target in updates:
            shutil.copy2(target, backup / target.name)
        for target, body in updates.items():
            fd, path = tempfile.mkstemp(prefix=".ebook-reader-turn-", dir=target.parent)
            temp = Path(path)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(body)
                shutil.copymode(target, temp)
                if os.geteuid() == 0:
                    info = target.stat()
                    os.chown(temp, info.st_uid, info.st_gid)
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
        print(f"已更新阅读器。备份目录 {backup}")
