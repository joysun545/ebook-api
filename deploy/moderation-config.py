"""Private provisioning and callback diagnostics for moderation-release.sh (Linux)."""
import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import time
from urllib.parse import urlencode

ENV = Path('/etc/ebook-audit.env')
HOST = 'ebook.joysundigitech.com'
URL = f'https://{HOST}/ebook/security/callback/'
NAMES = ('EBOOK_AUDIT_TOKEN', 'EBOOK_AUDIT_AES_KEY')


def live(pid):
    if pid <= 0:
        sys.exit('请先启动 ebookplatform.service')
    raw = Path(f'/proc/{pid}/environ').read_bytes()
    return dict(os.fsdecode(row).split('=', 1) for row in raw.split(b'\0') if b'=' in row)


def validate(pair):
    token, aes = pair
    if not re.fullmatch('[a-zA-Z0-9]{3,32}', token):
        sys.exit('Token 应为 3 至 32 个英文字母或数字')
    if not re.fullmatch('[a-zA-Z0-9+/]{43}', aes):
        sys.exit('EncodingAESKey 应为 43 位 Base64 字符')
    return pair


def saved():
    if not ENV.is_file() or ENV.is_symlink() or ENV.stat().st_uid != 0 or ENV.stat().st_mode & 0o077:
        sys.exit('回调配置必须是 root 独占的普通文件，请检查 /etc/ebook-audit.env')
    rows = ENV.read_text().splitlines()
    values = dict(row.split('=', 1) for row in rows if '=' in row)
    if set(values) != set(NAMES) or len(rows) != 2:
        sys.exit('已有回调配置格式异常，保留原文件并停止')
    return validate(tuple(values[name] for name in NAMES))


def provision(pid, manual):
    env = live(pid)
    pair = tuple(env.get(name, '') for name in NAMES)
    # Preserve the active credentials even if provisioned outside this script.
    if any(pair):
        validate(pair)
    if manual and (ENV.exists() or any(pair)):
        sys.exit('已有回调参数，禁止覆盖。请先核对 --show 的结果。')
    if ENV.exists():
        previous = saved()
        if any(pair) and not all(hmac.compare_digest(a, b) for a, b in zip(pair, previous)):
            sys.exit('运行服务与现有回调文件的参数不一致，已停止')
        return
    if manual:
        try:
            with open('/dev/tty', 'w', encoding='utf-8') as terminal:
                pair = validate((getpass.getpass('已有小程序 Token（隐藏输入） ', stream=terminal),
                                 getpass.getpass('已有 EncodingAESKey（隐藏输入） ', stream=terminal)))
        except (OSError, EOFError):
            sys.exit('请在交互式服务器终端输入待导入的回调参数')
    elif not any(pair):
        # Canonical 32-byte key, restricted to the console's alphanumeric form.
        while True:
            aes = base64.b64encode(secrets.token_bytes(32)).decode()[:-1]
            if aes.isalnum():
                break
        pair = (secrets.token_hex(16), aes)
    with open(ENV, 'x', opener=secure_open) as stream:
        for name, value in zip(NAMES, pair):
            print(f'{name}={value}', file=stream)


def secure_open(path, flags):
    return os.open(path, flags, 0o600)


def probe(token, expected, encrypted=None):
    timestamp = str(int(time.time()))
    nonce = secrets.token_hex(12)
    args = dict(timestamp=timestamp, nonce=nonce)
    values = [token, timestamp, nonce]
    options, body = [], None
    if encrypted:
        values.append(encrypted)
        args['encrypt_type'] = 'aes'
        options = ['-H', 'Content-Type: application/json', '--data-binary', '@-']
        body = json.dumps({'Encrypt': encrypted}).encode()
    else:
        args['echostr'] = expected
    args['msg_signature' if encrypted else 'signature'] = hashlib.sha1(
        ''.join(sorted(values)).encode()).hexdigest()
    # Do not accept redirects, fallback HTML, a response from another host, or a stale echo.
    response = subprocess.run(
        ['curl', '-q', '--noproxy', '*', '--max-time', '15', '-sS',
         '--resolve', HOST + ':443:127.0.0.1', '-w', '%{http_code}', *options, URL + '?' + urlencode(args)],
        input=body, stdout=subprocess.PIPE,
    )
    if response.returncode or response.stdout != (expected + '200').encode():
        sys.exit('回调网址 HTTPS 校验失败，请检查 Nginx 和小程序回调配置')


def check_callback(pid):
    token, aes = saved()
    env = live(pid)
    if (token, aes) != tuple(env.get(name, '') for name in NAMES):
        sys.exit('服务未加载预期的微信回调参数')
    probe(token, secrets.token_hex(16))
    print('PASS 本机 HTTPS 微信回调 URL 验签与回显通过')


def check_encrypted():
    # Runs inside the app interpreter. No trace ID and no user data in the event.
    from books.phone_login import APP
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = base64.b64decode(os.environ[NAMES[1]] + '=', validate=True)
    event = json.dumps({'MsgType': 'event', 'Event': 'ebook_deployment_probe', 'appid': APP}).encode()
    packet = secrets.token_bytes(16) + len(event).to_bytes(4, 'big') + event + APP.encode()
    padder = padding.PKCS7(256).padder()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).encryptor()
    data = encryptor.update(padder.update(packet) + padder.finalize()) + encryptor.finalize()
    probe(os.environ[NAMES[0]], 'success', base64.b64encode(data).decode())
    print('PASS 本机 HTTPS 模拟 AES 消息通过')


def backup_sqlite(path, destination):
    uri = Path(path).resolve(strict=True).as_uri() + '?mode=ro'
    with sqlite3.connect(uri, uri=True) as source, sqlite3.connect(destination) as target:
        source.backup(target, pages=512)
        if target.execute('PRAGMA quick_check').fetchone() != ('ok',):
            sys.exit('数据库备份校验失败，停止部署')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'show', 'check', 'backup', 'path'])
    parser.add_argument('--pid', type=int)
    parser.add_argument('--manual', action='store_true')
    parser.add_argument('--database')
    parser.add_argument('--destination')
    options = parser.parse_args()
    if options.action == 'prepare':
        provision(options.pid, options.manual)
    elif options.action == 'check':
        check_callback(options.pid)
    elif options.action == 'show':
        if not sys.stdout.isatty():
            sys.exit('仅允许在交互式服务器终端查看回调参数')
        token, aes = saved()
        print('仅填写到 JSEBook 小程序消息推送后台，请勿截图、转发或粘贴到聊天中。')
        print(f'URL = {URL}\nToken = {token}\nEncodingAESKey = {aes}')
    elif options.action == 'backup':
        backup_sqlite(options.database, options.destination)
    elif options.action == 'path':
        # Only needed for hosts running distribution Python instead of a service venv.
        py_path = live(options.pid).get('PYTHONPATH', '')
        if not re.fullmatch(r'[a-zA-Z0-9._:/-]*', py_path):
            sys.exit('请在服务虚拟环境中安装 cryptography，现有 PYTHONPATH 无法安全扩展')
        print(py_path)
