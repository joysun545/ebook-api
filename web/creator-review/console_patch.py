"""Add the enterprise review entry to E·BOOK's management workbench."""
import argparse
from pathlib import Path
import re

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('template', type=Path)
parser.add_argument('--apply', action='store_true')
args = parser.parse_args()
source = args.template.read_text(encoding='utf-8')
entry = (
    '<nav aria-label="创作权限审核" style="padding:12px 5vw;background:#f3f4ee">'
    '<a id="creatorReviewLink" href="/ebook/console/creator-applications/">创作权限审核</a></nav>'
)
binding = '<a id="websiteWechatBind" href="/ebook/login/wechat/?bind=1">绑定微信网页登录</a>'
entry = entry.replace('</nav>', ' · ' + binding + '</nav>')
if 'id="websiteWechatBind"' in source:
    print(f'已应用 {args.template}')
else:
    if 'id="creatorReviewLink"' in source:
        pattern = r'(<a id="creatorReviewLink"[^>]*>[^<]*</a>)'
        updated, count = re.subn(pattern, lambda match: match[0] + ' · ' + binding, source, count=1)
    else:
        updated, count = re.subn(r'<body\b[^>]*>', lambda match: match[0] + entry, source,
                             count=1, flags=re.IGNORECASE)
    if count != 1:
        parser.error('管理工作台模板缺少 body 标签。')
    if args.apply:
        args.template.write_text(updated, encoding='utf-8')
    print(f'{"已更新" if args.apply else "模板检查通过"} {args.template}')
