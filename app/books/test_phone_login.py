"""Isolate the mobile launch flow from WeChat and from real app credentials."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from .domain import RuleError
from .models import WechatCredential
from .phone_login import APP, url_link


TOKEN = 'cgi-bin/stable_token'
SCHEME = 'wxa/generatescheme'
LINK = 'wxa/generate_urllink'
QUERY = 'wxa/queryscheme'
TICKET = 'ae' * 16
TARGET = {'path': 'pages/confirm/index', 'query': 'ticket=' + TICKET, 'env_version': 'release'}
INFO = {'appid': APP, **TARGET}
ENCRYPTED = 'weixin://dl/business/?t=aBC_12-3'
PLAIN = (f'weixin://dl/business/?appid={APP}&path=pages/confirm/index'
         f'&query=ticket%3D{TICKET}&env_version=release')


def failure(code):
    return {'errcode': code, 'errmsg': 'private-provider-diagnostic', 'rid': 'private-request-id'}


@override_settings(WX_APPID=APP, WX_SECRET='mock-secret')
class PhoneLaunchTests(TestCase):
    def setUp(self):
        api = patch('books.phone_login.wechat')
        self.wechat = api.start()
        self.addCleanup(api.stop)
        WechatCredential.objects.create(appid=APP, token='cached-token',
                                        expires_at=timezone.now() + timedelta(hours=1))

    def mock_responses(self, scheme, link=None, query=None):
        responses = {SCHEME: scheme, LINK: link, QUERY: query}

        def reply(endpoint, payload, token=None):
            self.assertEqual(token, 'cached-token')
            self.assertIsNotNone(responses[endpoint], f'Unexpected call to {endpoint}')
            return responses[endpoint]

        self.wechat.reset_mock()
        self.wechat.side_effect = reply

    def endpoints(self):
        return [call.args[0] for call in self.wechat.call_args_list]

    def assert_rejected(self):
        with self.assertRaises(RuleError) as caught:
            url_link(TICKET)
        for private in ('private-provider-diagnostic', 'private-request-id', TICKET,
                        'mock-secret', 'cached-token', 'new-token'):
            self.assertNotIn(private, caught.exception.message)

    def test_encrypted_scheme_has_priority(self):
        self.mock_responses({'errcode': 0, 'openlink': ENCRYPTED})
        self.assertEqual(url_link(TICKET), ENCRYPTED)
        self.assertEqual(self.endpoints(), [SCHEME])
        payload = self.wechat.call_args.args[1]
        self.assertEqual(payload['jump_wxa'], TARGET)
        self.assertIs(payload['is_expire'], True)

    def test_url_link_accepts_both_official_hosts_and_preserves_ticket(self):
        for host in ('wxaurl.cn', 'wxmpurl.cn'):
            with self.subTest(host=host):
                url = f'https://{host}/aBC_12-3'
                self.mock_responses(failure(85407), {'errcode': 0, 'url_link': url})
                self.assertEqual(url_link(TICKET), url)
                self.assertEqual(self.endpoints(), [SCHEME, LINK])
                payload = self.wechat.call_args.args[1]
                self.assertEqual({key: payload[key] for key in TARGET}, TARGET)
                self.assertEqual(payload['expire_type'], 0)
                self.assertGreater(payload['expire_time'], timezone.now().timestamp())
                self.assertLessEqual(payload['expire_time'], timezone.now().timestamp() + 600)

    def test_plain_scheme_requires_successful_query_of_the_exact_launch_uri(self):
        for scheme, link in ((85407, 85407), (400, 85407), (85407, 400)):
            with self.subTest(scheme=scheme, link=link):
                self.mock_responses(failure(scheme), failure(link), {'errcode': 0, 'scheme_info': INFO})
                self.assertEqual(url_link(TICKET), PLAIN)
                self.assertEqual(self.endpoints(), [SCHEME, LINK, QUERY])
                self.assertEqual(self.wechat.call_args.args[1]['scheme'], PLAIN)

    def test_plain_scheme_rejects_missing_or_mismatched_target_fields(self):
        for key, wrong in (('appid', 'wx-other'), ('path', 'pages/home/index'),
                           ('query', 'ticket=' + 'f' * 32), ('env_version', 'trial')):
            for missing in (True, False):
                with self.subTest(key=key, missing=missing):
                    info = dict(INFO)
                    if missing:
                        del info[key]
                    else:
                        info[key] = wrong
                    self.mock_responses(failure(85407), failure(85407),
                                        {'errcode': 0, 'scheme_info': info})
                    self.assert_rejected()
                    self.assertEqual(self.endpoints(), [SCHEME, LINK, QUERY])

    def test_plain_scheme_query_denied_or_malformed(self):
        for result in (failure(85405), {**failure(85405), 'scheme_info': INFO},
                       {'errcode': 0}, {'errcode': 0, 'scheme_info': ['not-an-object']}):
            with self.subTest(result=result):
                self.mock_responses(failure(85407), failure(85407), result)
                self.assert_rejected()
                self.assertEqual(self.endpoints(), [SCHEME, LINK, QUERY])

    def test_forbidden_errors_cannot_be_masked_by_another_endpoint(self):
        for code in (40165, 41030, 85079, 85408, 85406, 44993, 40164):
            for scheme, link in ((code, code), (code, 85407), (85407, code)):
                with self.subTest(scheme=scheme, link=link):
                    self.mock_responses(failure(scheme), failure(link))
                    self.assert_rejected()
                    self.assertNotIn(QUERY, self.endpoints())

    def test_nonzero_error_is_not_a_success_even_with_a_valid_looking_url(self):
        self.mock_responses({**failure(85079), 'openlink': ENCRYPTED},
                            {**failure(85079), 'url_link': 'https://wxmpurl.cn/test'})
        self.assert_rejected()

    def test_provider_urls_are_validated_before_handoff(self):
        for scheme in ('weixin://dl/business/?t=', ENCRYPTED + '\n', PLAIN,
                       'weixin://dl.example.org/business/?t=abc', 'javascript:alert(1)', None):
            with self.subTest(scheme=scheme):
                self.mock_responses({'openlink': scheme}, failure(85079))
                self.assert_rejected()
        for link in ('https://wxmpurl.cn.attacker.invalid/a', 'http://wxmpurl.cn/a',
                     'https://wxaurl.cn@attacker.invalid/a', 'https://wxaurl.cn/',
                     'https://wxmpurl.cn:8000/a', 'https://wxaurl.cn/test\n', None):
            with self.subTest(link=link):
                self.mock_responses(failure(400), {'url_link': link})
                self.assert_rejected()

    def test_token_failure_refreshes_once_then_restarts_with_the_same_ticket(self):
        for stage, code in ((SCHEME, 40001), (LINK, 40014), (QUERY, 42001)):
            with self.subTest(stage=stage, code=code):
                WechatCredential.objects.filter(appid=APP).update(token='cached-token')

                def reply(endpoint, payload, token=None):
                    if endpoint == TOKEN:
                        self.assertEqual(payload['appid'], APP)
                        return {'access_token': 'new-token', 'expires_in': 7200}
                    if token == 'new-token':
                        self.assertEqual(endpoint, SCHEME)
                        self.assertEqual(payload['jump_wxa'], TARGET)
                        return {'openlink': ENCRYPTED}
                    return failure(code if endpoint == stage else 85407)

                self.wechat.reset_mock()
                self.wechat.side_effect = reply
                self.assertEqual(url_link(TICKET), ENCRYPTED)
                self.assertIn(stage, self.endpoints())
                self.assertEqual(self.endpoints().count(TOKEN), 1)
                self.assertEqual(WechatCredential.objects.get(appid=APP).token, 'new-token')

    def test_persistent_token_failure_stops_after_one_retry(self):
        def reply(endpoint, payload, token=None):
            if endpoint == TOKEN:
                return {'access_token': 'new-token', 'expires_in': 7200}
            return failure(40014)

        self.wechat.side_effect = reply
        self.assert_rejected()
        self.assertEqual(self.endpoints().count(TOKEN), 1)
        self.assertNotIn(QUERY, self.endpoints())

    def test_stable_token_failure_does_not_disclose_provider_details(self):
        WechatCredential.objects.filter(appid=APP).delete()
        for code in (40164, 'private-provider-diagnostic', {'token': 'cached-token'}):
            with self.subTest(code=code):
                self.wechat.reset_mock()
                self.wechat.return_value = failure(code)
                self.assert_rejected()
                self.assertEqual(self.endpoints(), [TOKEN])
