"""Probe the local HTTPS virtual host anonymously. Never print the response bodies."""
from html.parser import HTMLParser
import json
import re
import subprocess
import sys
import time
from urllib.parse import urlencode
from uuid import UUID

HOST = 'ebook.joysundigitech.com'
ROOT = f'https://{HOST}/ebook/'


class CheckError(Exception):
    pass


class Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta':
            name = attrs.get('property') or attrs.get('name')
            self.fields.setdefault(name, attrs.get('content'))
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.fields.setdefault('canonical', attrs.get('href'))


def request(label, url, mime):
    # Pin TLS to loopback, ignore proxy/curlrc and do not follow redirects.
    result = subprocess.run([
        'curl', '-q', '--noproxy', '*', '-s', '--max-time', '20',
        '--resolve', HOST + ':443:127.0.0.1', '-w', r'\n%{http_code} %{content_type}', url,
    ], stdout=subprocess.PIPE)
    if result.returncode:
        raise CheckError(f'{label}连接失败，curl 错误码 {result.returncode}')
    body, _, status = result.stdout.rpartition(b'\n')
    code, _, content_type = status.partition(b' ')
    if code != b'200':
        reason = ''
        if label == '微信签名':
            errors = {
                'invalid URL': '请核对阅读网址和 Host',
                'configuration': '服务号凭据未配置',
                'ticket unavailable': '未取得微信 JS-SDK 票据',
            }
            try:
                data = json.loads(body)
                reason = errors.get(data.get('error'), '')
                if type(data.get('wechatCode')) is int:
                    reason += f"（微信错误码 {data['wechatCode']}）"
                if data.get('retry') is True:
                    reason = '服务端正在刷新票据，稍后重试'
            except (ValueError, AttributeError, TypeError):
                pass
        elif code in (b'403', b'404'):
            reason = '请检查画册发布状态、访问权限和分享编号'
        raise CheckError(f'{label} HTTP {int(code)} {reason}')
    if content_type.partition(b';')[0].strip().lower() != mime:
        raise CheckError(f'{label}响应类型错误')
    if mime == b'application/json':
        try:
            data = json.loads(body)
        except ValueError:
            raise CheckError(f'{label}没有返回有效 JSON') from None
        if not isinstance(data, dict):
            raise CheckError(f'{label}响应结构错误')
        return data
    return body


def check_card(reader, api, probes=False):
    card = request('画册卡片', api + 'card/', b'application/json')
    for name in ('title', 'description', 'url', 'image'):
        if not isinstance(card.get(name), str) or not card[name].strip():
            raise CheckError(f'画册卡片缺少 {name}')
    if card['url'] != reader:
        raise CheckError('画册卡片链接与公开阅读网址不一致')
    # An unexpected URL from the API must never cause a request to a different host.
    if not re.fullmatch(re.escape(reader) + r'cover/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.jpg', card['image']):
        raise CheckError('画册封面网址异常')
    html = request('公开阅读页', reader, b'text/html').decode('utf-8')
    metadata = Metadata()
    metadata.feed(html)
    expected = {'canonical': reader, 'description': card['description'], 'og:image:type': 'image/jpeg',
                'og:image:secure_url': card['image']}
    for name in ('title', 'description', 'url', 'image'):
        expected['og:' + name] = card[name]
    for name, value in expected.items():
        if metadata.fields.get(name) != value:
            raise CheckError(f'公开阅读页 {name} 缺失或与卡片不一致')
    jpeg = request('匿名访问封面', card['image'], b'image/jpeg')
    if not jpeg.startswith(b'\xff\xd8\xff') or not jpeg.endswith(b'\xff\xd9'):
        raise CheckError('封面 JPEG 文件头或结束标记异常')
    print(f'PASS 公开阅读页与分享卡片一致，匿名访问 JPEG 封面成功（{len(jpeg)} 字节）')
    if probes:
        if '?wxcard=1' not in html or '?wxcover=' not in html:
            raise CheckError('线上模板未包含好友分享对照功能')
        for mode, label in [('full', '原图'), ('small', '小图')]:
            thumbnail = request(label, card['image'] + '?wxcover=' + mode, b'image/jpeg')
            if not thumbnail.startswith(b'\xff\xd8\xff') or not thumbnail.endswith(b'\xff\xd9'):
                raise CheckError(label + ' JPEG 标记异常')
            if mode == 'full' and thumbnail != jpeg:
                raise CheckError('原图组与默认封面内容不一致')
            if mode == 'small' and (thumbnail == jpeg or len(thumbnail) >= 30 * 1024):
                raise CheckError('小图组未替换封面或超过对照目标')
            url = reader + '?shareprobe=' + mode
            check_signature(url, api)
            print(f'PASS 好友{label}组 {len(thumbnail)} 字节  {url}')


def check_signature(reader, api):
    data = request('微信签名', api + 'signature/?' + urlencode({'url': reader}), b'application/json')
    if (not isinstance(data.get('appId'), str) or not re.fullmatch('wx[0-9a-zA-Z]+', data['appId'])
            or not isinstance(data.get('nonceStr'), str) or not data['nonceStr'].strip()
            or type(data.get('timestamp')) is not int or abs(data['timestamp'] - time.time()) > 300
            or not isinstance(data.get('signature'), str)
            or not re.fullmatch('[0-9a-f]{40}', data['signature'])):
        raise CheckError('微信签名字段或时间戳异常')
    print(f"PASS 微信签名 HTTP 200，响应字段检查通过，服务号 AppID 尾号 {data['appId'][-4:]}。")


def main(book, probes=False):
    key = str(UUID(book)) if book else str(UUID(int=0))
    reader = ROOT + f'read/{key}/'
    api = ROOT + f'api/read/{key}/'
    errors = []
    if book:
        try:
            check_card(reader, api, probes)
        except CheckError as error:
            errors.append(str(error))
    else:
        print('未指定画册 UUID，只检查签名接口，跳过真实画册和封面。')
    try:
        check_signature(reader, api)
    except CheckError as error:
        errors.append(str(error))
    if errors:
        raise CheckError('\n'.join(errors))
    print('卡片显示仍需在微信客户端验证。')


if __name__ == '__main__':
    try:
        if len(sys.argv) > 2 and sys.argv[2:] != ['--probe']:
            sys.exit('用法  python3 deploy/check-share.py [画册UUID [--probe]]')
        main(sys.argv[1] if len(sys.argv) > 1 else '', len(sys.argv) == 3)
    except CheckError as error:
        sys.exit(str(error))
    except (ValueError, OSError):
        sys.exit('请检查画册 UUID、页面编码和 curl 是否可用')
