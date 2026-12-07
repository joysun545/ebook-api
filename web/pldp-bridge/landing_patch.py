"""Replace the login script in the deployed E·BOOK landing template."""
import argparse
from pathlib import Path
import re

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("template", type=Path)
args = parser.parse_args()
text = args.template.read_text(encoding="utf-8")
script = Path(__file__).with_name("landing.js").read_text(encoding="utf-8")
qr_library = Path(__file__).resolve().parent.parent / "miniapp/qrcode.js"
script = qr_library.read_text(encoding="utf-8") + "\n" + script
block = f"<!-- EBOOK PLDP BRIDGE BEGIN -->\n<style>#ebook-wechat-open[hidden]{{display:none}}</style>\n<script>\n{script}</script>\n<!-- EBOOK PLDP BRIDGE END -->"
pattern = (
    r"<!-- EBOOK PLDP BRIDGE BEGIN -->.*?<!-- EBOOK PLDP BRIDGE END -->"
    r"|<script\b(?=[^>]*\blanding\.js\b)[^>]*>\s*</script>"
)
updated, count = re.subn(pattern, lambda _: block, text, flags=re.S)
if count != 1 or 'id="loginModal"' not in text:
    parser.error("未匹配到唯一的 E·BOOK 首页登录脚本。")
updated = re.sub(
    r'<p class="qr-note">.*?</p>',
    '<p class="qr-note">请使用微信确认身份后继续。</p>',
    updated, flags=re.S,
)
updated = re.sub(
    r'<p class="modal-desc">.*?</p>',
    '<p class="modal-desc">使用微信授权登录 E·BOOK。</p>',
    updated, count=1, flags=re.S,
)
sys_backup = args.template.with_name(args.template.name + ".before-pldp-bridge")
if updated != text:
    if not sys_backup.exists():
        sys_backup.write_text(text, encoding="utf-8")
        sys_backup.chmod(0o600)
    args.template.write_text(updated, encoding="utf-8")
print(args.template)
