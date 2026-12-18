"""Summarize one reader's WeChat tests from Nginx combined logs, without raw identifiers."""
import re
import sys
from collections import deque
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID


def summary(rows, key):
    reader = f'/ebook/read/{key}/'
    agent_types = ('MicroMessenger', 'WeChat', 'okhttp', 'Dalvik', 'CFNetwork', 'WebKit')
    groups = {'full': '原图', 'small': '小图'}
    for line in rows:
        if reader not in line:
            continue
        fields = line.split('"')
        if len(fields) < 7 or fields[5].lower().startswith('curl/'):
            continue
        request = fields[1].split()
        result = fields[2].split()
        stamp = re.search(r'\[(\d{2}/[A-Za-z]{3}/\d{4}:\d{2}:\d{2}:\d{2}) ', fields[0])
        if not stamp or len(request) != 3 or request[0] not in ('GET', 'HEAD'):
            continue
        if len(result) != 2 or not all(s.isdigit() for s in result):
            continue
        if not request[1].startswith(reader):
            continue
        url = urlsplit(request[1])
        query = parse_qs(url.query, keep_blank_values=True)
        probe = query.get('shareprobe', [])
        thumbnail = query.get('wxcover', [])
        if url.path == reader and query.get('wxcard') == ['1']:
            label = '好友目标网址'
        elif url.path == reader and len(probe) == 1 and probe[0] in groups:
            label = '对照入口-' + groups[probe[0]]
        elif url.path.startswith(reader + 'cover/') and len(thumbnail) == 1 and thumbnail[0] in groups:
            label = '好友封面-' + groups[thumbnail[0]]
        else:
            continue
        agent = next((t for t in agent_types if t.lower() in fields[5].lower()), '其他UA')
        ref = '无来源' if fields[3] in ('', '-') else '有来源'
        yield f'{stamp[1]} {label} {request[0]} HTTP {result[0]} {result[1]} 字节 {agent} {ref}'


if __name__ == '__main__':
    try:
        key = UUID(sys.argv[1])
    except (ValueError, IndexError):
        sys.exit('用法  python3 deploy/wechat-probe-log.py 画册UUID')
    recent = deque(maxlen=30)
    for name in ('access.log.1', 'access.log'):
        path = Path('/var/log/nginx') / name
        if path.is_file():
            with path.open(encoding='utf-8', errors='replace') as log:
                recent.extend(summary(log, key))
    print('\n'.join(recent) or '没有匹配的记录，请核对是否打开对照入口及 Nginx 日志格式。')
