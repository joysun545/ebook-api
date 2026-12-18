"""Use in-memory fixtures only. No credentials or real media are sent to WeChat."""
import base64
from datetime import timedelta
import hashlib
from io import BytesIO
import json
import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlencode
from xml.sax.saxutils import escape

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from PIL import Image
import requests

from . import wechat_security as security
from .models import WechatCredential
from .phone_login import APP

SECRET = 'private-fixture-appsecret'
TOKEN = 'privateFixturePushToken'
AES = bytes(range(32))
PUSH = {'EBOOK_AUDIT_TOKEN': TOKEN, 'EBOOK_AUDIT_AES_KEY': base64.b64encode(AES).decode()[:-1]}
MEDIA = 'https://ebook.joysundigitech.com/ebook/security/media/opaque123-test.jpg'
TRACE = '1234-abcDef_56'
USER = 'openid-fixture'
MODULE = 'books.wechat_security.'


def response(data, status=200, content=b''):
    return Mock(status_code=status, content=content, json=Mock(return_value=data))


def credential(token='fixture-token'):
    return response({'access_token': token, 'expires_in': 7200})


@override_settings(WX_APPID=APP, WX_SECRET=SECRET)
class SecurityTests(TestCase):
    def setUp(self):
        for name in ('post', 'get'):
            patcher = patch(MODULE + 'requests.' + name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.code_key = 'ebook:audit:home:' + APP
        cache.delete(self.code_key)
        self.addCleanup(cache.delete, self.code_key)

    @override_settings(WX_APPID='different-app', WX_SECRET='different-secret')
    @patch.dict(os.environ, EBOOK_MINIAPP_APPID=APP, EBOOK_MINIAPP_SECRET=SECRET)
    def test_exchange_dedicated(self):
        self.get.return_value = response({'openid': USER, 'unionid': 'cross-app', 'session_key': 'discard'})
        self.assertEqual(security.exchange('login-code'), (USER, 'cross-app'))
        args, kwargs = self.get.call_args
        self.assertEqual(args[0], 'https://api.weixin.qq.com/sns/jscode2session')
        self.assertEqual(kwargs['params'], {'appid': APP, 'secret': SECRET, 'grant_type': 'authorization_code',
                                            'js_code': 'login-code'})
        self.assertFalse(kwargs['allow_redirects'])
        self.get.return_value = response({'openid': USER})
        self.assertEqual(security.exchange('short'), (USER, ''))

    @override_settings(WX_APPID='different-app', WX_SECRET=SECRET)
    @patch.dict(os.environ, EBOOK_MINIAPP_APPID='', EBOOK_WECHAT_MP_APPID=APP, EBOOK_WECHAT_MP_SECRET=SECRET)
    def test_never_falls_back_to_official_account(self):
        with self.assertRaisesRegex(security.SecurityError, '^config$'):
            security.exchange('code')
        self.get.assert_not_called()

    def test_reject_invalid_responses_without_leaking(self):
        for bad in (response([], 200), response({'errcode': 40029, 'errmsg': SECRET}),
                    response({'openid': None}), response({'openid': USER, 'unionid': []}),
                    response({'errcode': SECRET}), response({}, 302), response({}, 500)):
            self.get.return_value = bad
            with self.assertRaises(security.SecurityError) as exc:
                security.exchange('code')
            self.assertNotIn(SECRET, str(exc.exception))
        self.get.side_effect = requests.Timeout('https://example.test?secret=' + SECRET)
        with self.assertRaisesRegex(security.SecurityError, '^network$'):
            security.exchange('code')

    def test_preflight_requires_push_keys_and_checks_live_token(self):
        with patch.dict(os.environ, EBOOK_AUDIT_TOKEN='', EBOOK_AUDIT_AES_KEY=''):
            with self.assertRaisesRegex(security.SecurityError, '^push_config$'):
                security.preflight()
        self.post.assert_not_called()
        with patch.dict(os.environ, PUSH):
            self.post.return_value = credential()
            security.preflight()
            self.assertEqual(self.post.call_args.args[0], 'https://api.weixin.qq.com/cgi-bin/stable_token')
            self.assertEqual(self.post.call_args.kwargs['json'], {
                'grant_type': 'client_credential', 'appid': APP, 'secret': SECRET, 'force_refresh': False})
            cached = WechatCredential.objects.get(appid=APP)
            self.assertTrue(timezone.now() < cached.expires_at <= timezone.now() + timedelta(seconds=6900))
            self.post.return_value = response({'errcode': 40164, 'errmsg': 'IP redacted'})
            with self.assertRaisesRegex(security.SecurityError, '^wx_40164$'):
                security.preflight()

    def test_verify_text_and_submit_image_share_cached_token(self):
        self.post.side_effect = [credential()] + [
            response({'errcode': 0, 'result': {'suggest': verdict}}) for verdict in security.VERDICTS
        ] + [response({'errcode': 0, 'trace_id': TRACE})]
        for verdict in security.VERDICTS:
            self.assertEqual(security.check_text(USER, '产品介绍'), verdict)
        self.assertEqual(security.submit_image(USER, MEDIA), TRACE)
        self.assertEqual(self.post.call_count, 5)
        subject = {'openid': USER, 'version': 2, 'scene': 3}
        text = self.post.call_args_list[1]
        self.assertEqual(text.args[0], 'https://api.weixin.qq.com/wxa/msg_sec_check')
        self.assertEqual(text.kwargs['json'], dict(subject, content='产品介绍'))
        image = self.post.call_args
        self.assertEqual(image.args[0], 'https://api.weixin.qq.com/wxa/media_check_async')
        self.assertEqual(image.kwargs['json'], dict(subject, media_url=MEDIA, media_type=2))
        self.assertEqual(image.kwargs['params'], {'access_token': 'fixture-token'})
        self.assertFalse(image.kwargs['allow_redirects'])

    def test_expired_token_retries_once_and_other_apps_are_untouched(self):
        for app in [APP, 'another']:
            WechatCredential.objects.create(appid=app, token='old', expires_at=timezone.now()+timedelta(hours=1))
        self.post.side_effect = [response({'errcode': 42001}), credential(), response({'errcode': 40014})]
        with self.assertRaisesRegex(security.SecurityError, '^wx_40014$'):
            security.submit_image(USER, MEDIA)
        self.assertEqual(self.post.call_count, 3)
        self.assertEqual(WechatCredential.objects.get(appid='another').token, 'old')

    def test_reject_malformed_token_without_writing_cache(self):
        for invalid in ({'expires_in': 7200}, {'access_token': SECRET, 'expires_in': -1}):
            self.post.return_value = response(invalid)
            with self.assertRaisesRegex(security.SecurityError, '^token$'):
                security.check_text(USER, 'text')
        self.assertFalse(WechatCredential.objects.exists())

    def test_fail_closed(self):
        self.post.side_effect = [credential(), response({'errcode': 0, 'result': {'suggest': 'unknown'}}),
                                 response({'result': {'suggest': 'pass'}}),
                                 response({'errcode': 87014, 'result': {'suggest': 'pass'}}),
                                 response({'errcode': 0, 'trace_id': ''}), response({'errcode': 0})]
        for _ in range(3):
            with self.assertRaises(security.SecurityError):
                security.check_text(USER, 'text')
        for _ in range(2):
            with self.assertRaises(security.SecurityError):
                security.submit_image(USER, MEDIA)

    def test_local_input_validation(self):
        for value in (None, '', 'x' * 2501):
            with self.assertRaises(security.SecurityError):
                security.check_text(USER, value)
            with self.assertRaises(security.SecurityError):
                security.exchange(value)
        with self.assertRaises(security.SecurityError):
            security.check_text('miniapp:hashed', 'hello')
        for url in (None, MEDIA.replace('https:', 'http:'), MEDIA.replace('ebook.', 'other.'),
                    MEDIA + '?next=x', MEDIA.replace('media/', 'media/../')):
            with self.assertRaises(security.SecurityError):
                security.submit_image(USER, url)
        self.post.assert_not_called()
        self.get.assert_not_called()

    def test_public_mini_code_normalized_png_and_cached(self):
        source = BytesIO()
        Image.new('RGB', (32, 32)).save(source, format='JPEG')
        self.post.side_effect = [credential(), response(None, content=source.getvalue())]
        uri = security.mini_code()
        self.assertTrue(uri.startswith('data:image/png;base64,'))
        with Image.open(BytesIO(base64.b64decode(uri.split(',')[1]))) as output:
            self.assertEqual(output.format, 'PNG')
        self.assertEqual(security.mini_code(), uri)
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.post.call_args.args[0], 'https://api.weixin.qq.com/wxa/getwxacode')
        self.assertEqual(self.post.call_args.kwargs['json'], {'path': 'pages/home/index', 'width': 430})

    def test_mini_code_rejects_non_image(self):
        self.post.side_effect = [credential(), response({}, content=b'\xff\xd8\xffinvalid')]
        with self.assertRaisesRegex(security.SecurityError, '^mini_code$'):
            security.mini_code()


def encrypt(body, app=APP, length=None, bad_pad=False):
    # Reproduce the WeChat wire format independently of the production unpadder.
    size = len(body) if length is None else length
    packet = bytes(range(16)) + size.to_bytes(4, 'big') + body + app.encode()
    pad = 32 - len(packet) % 32
    packet += bytes([pad]) * pad
    if bad_pad:
        packet = packet[:-1] + b'\0'
    cipher = Cipher(algorithms.AES(AES), modes.CBC(AES[:16])).encryptor()
    return base64.b64encode(cipher.update(packet) + cipher.finalize()).decode()


def query(ciphertext=None, offset=0):
    params = {'timestamp': str(int(time.time()) + offset), 'nonce': '4376'}
    parts = [TOKEN, *params.values()]
    params['signature'] = hashlib.sha1(''.join(sorted(parts)).encode()).hexdigest()
    if ciphertext is not None:
        params['encrypt_type'] = 'aes'
        params['msg_signature'] = hashlib.sha1(''.join(sorted(parts + [ciphertext])).encode()).hexdigest()
    return params


def event(**extra):
    return json.dumps(dict({'Event': 'wxa_media_check', 'MsgType': 'event', 'version': 2, 'appid': APP,
                            'trace_id': TRACE, 'result': {'suggest': 'pass'}}, **extra)).encode()


@patch.dict(os.environ, PUSH)
class CallbackTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.on_result = Mock(return_value=True)
        modules = patch.dict(sys.modules, {'books.moderation': SimpleNamespace(on_result=self.on_result)})
        modules.start()
        self.addCleanup(modules.stop)

    def post(self, ciphertext, params=None, xml=False):
        if params is None:
            params = query(ciphertext)
        data = ('<xml><Encrypt><![CDATA[' + ciphertext + ']]></Encrypt></xml>' if xml
                else json.dumps({'Encrypt': ciphertext}))
        request = self.factory.post('/?' + urlencode(params), data=data,
                                    content_type='application/xml' if xml else 'application/json')
        return security.callback(request)

    def test_verify_url_plain_and_encrypted(self):
        for ciphertext in (None, encrypt(b'challenge')):
            params = query(ciphertext)
            params['echostr'] = ciphertext or 'challenge'
            result = security.callback(self.factory.get('/', params))
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.content, b'challenge')
            self.assertTrue(result.headers['Content-Type'].startswith('text/plain'))
        self.on_result.assert_not_called()

    def test_refuse_invalid_or_expired_signatures(self):
        for offset in (-600, 600):
            self.assertEqual(security.callback(self.factory.get('/', dict(query(offset=offset), echostr='x'))).status_code, 403)
        wrong = dict(query(), signature='0' * 40, echostr='x')
        self.assertEqual(security.callback(self.factory.get('/', wrong)).status_code, 403)
        encrypted = encrypt(event())
        for values in (query(), query(encrypted, -600), dict(query(encrypted), msg_signature='a' * 40),
                       dict(query(encrypted), encrypt_type='raw'), query(encrypt(event(version=1)))):
            self.assertEqual(self.post(encrypted, values).status_code, 403)
        self.on_result.assert_not_called()

    def test_json_event_and_retry(self):
        self.on_result.return_value = False
        payload = encrypt(event())
        self.assertEqual(self.post(payload).status_code, 503)
        self.on_result.return_value = True
        self.assertEqual(self.post(payload).content, b'success')
        self.on_result.assert_called_with(TRACE, 'pass')

    def test_xml_event(self):
        data = f"""<xml><MsgType><![CDATA[event]]></MsgType><Event>wxa_media_check</Event>
        <trace_id>{escape(TRACE)}</trace_id><appid>{APP}</appid><version>2</version>
        <detail><item><errcode>0</errcode></item></detail>
        <result><suggest><![CDATA[risky]]></suggest><label>100</label></result></xml>"""
        self.assertEqual(self.post(encrypt(data.encode()), xml=True).content, b'success')
        self.on_result.assert_called_once_with(TRACE, 'risky')

    def test_reject_unsigned_plaintext_envelopes_and_wrong_appid(self):
        for invalid in [encrypt(event(), app='wrong'), encrypt(event(appid='wrong')), encrypt(event(MsgType='text')),
                        encrypt(event(), bad_pad=True), encrypt(event(), length=100000),
                        encrypt(event(trace_id=' ')), encrypt(event(trace_id='t' * 129)),
                        'not-base64', base64.b64encode(b'z' * 32).decode()]:
            self.assertEqual(self.post(invalid).status_code, 403)
        for data in (event(), b'{}', b'X' * (security.MAX_ENVELOPE + 1),
                     b'<!DOCTYPE xml [<!ENTITY msg "hi">]><xml><Encrypt>&msg;</Encrypt></xml>',
                     b'{"Encrypt":"a","Encrypt":"b"}'):
            request = self.factory.post('/?' + urlencode(query()), data=data, content_type='application/octet-stream')
            self.assertEqual(security.callback(request).status_code, 403)
        self.on_result.assert_not_called()

    def test_fail_closed_on_error_or_unknown_result(self):
        for params in ({'status_code': 2}, {'errcode': 40123}, {'version': 1}, {'result': None},
                       {'result': {'suggest': 'unexpected'}}):
            self.assertEqual(self.post(encrypt(event(**params))).status_code, 200)
            self.on_result.assert_called_with(TRACE, 'error')
        self.post(encrypt(event(result={'suggest': 'review'})))
        self.on_result.assert_called_with(TRACE, 'review')

    def test_malformed_outer_appid_and_duplicate_parameters(self):
        encrypted = encrypt(event())
        payload = json.dumps({'Encrypt': encrypted, 'AppId': 'wrong'})
        request = self.factory.post('/?' + urlencode(query(encrypted)), data=payload, content_type='application/json')
        self.assertEqual(security.callback(request).status_code, 403)
        duplicate = dict(query(encrypted), nonce=['4376', '4376'])
        request = self.factory.post('/?' + urlencode(duplicate, doseq=True),
                                    data=json.dumps({'Encrypt': encrypted}), content_type='application/json')
        self.assertEqual(security.callback(request).status_code, 403)
        self.on_result.assert_not_called()

    def test_ignore_other_authenticated_events(self):
        self.assertEqual(self.post(encrypt(event(Event='other'))).content, b'success')
        self.on_result.assert_not_called()
