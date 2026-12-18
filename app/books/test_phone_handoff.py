"""Test the permission fallback and operator probe without live credentials."""
from io import StringIO
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.test import Client, TestCase, override_settings

from . import phone_login as phone
from .models import LoginChallenge, Profile, WechatCredential

START = '/ebook/phone/start/'
READER = '/ebook/read/11111111-1111-4111-8111-111111111111/#page=36'
IMAGE = b'\xff\xd8\xfftest'


@override_settings(WX_APPID=phone.APP, WX_SECRET='test-secret')
class HandoffTests(TestCase):
    def setUp(self):
        self.browser = Client(enforce_csrf_checks=True, HTTP_USER_AGENT='Android Mobile')
        self.browser.get('/ebook/wechat/website/start/')
        self.csrf = self.browser.cookies['ebook_csrf'].value
        self.provider = patch.object(phone, 'wechat', side_effect=self.response)
        self.wechat = self.provider.start()
        self.addCleanup(self.provider.stop)
        self.enabled = False

    def response(self, endpoint, payload, token=None):
        if endpoint == 'cgi-bin/stable_token':
            return {'access_token': 'fake-access-token'}
        self.assertEqual(token, 'fake-access-token')
        if endpoint in (phone.SCHEME, phone.LINK):
            return {'errcode': 85407, 'errmsg': 'private'}
        if endpoint == phone.PLAIN:
            if self.enabled:
                params = parse_qs(urlsplit(payload['scheme']).query)
                return {'scheme_info': {k: v[0] for k, v in params.items()}}
            return {'errcode': 85405, 'errmsg': 'private'}
        if endpoint == phone.PROBE:
            self.assertIs(payload['check_path'], True)
            self.assertEqual(payload['page'], phone.CONFIRM_PAGE)
            self.assertEqual(payload['env_version'], 'release')
        else:
            self.assertEqual(endpoint, phone.CODE)
        return {'image': IMAGE}

    def post(self, **data):
        return self.browser.post(START, data, HTTP_X_CSRFTOKEN=self.csrf)

    def test_only_request_code_after_explicit_choice_and_permission_failure(self):
        self.assertEqual(self.post(mode='code').status_code, 409)
        self.assertFalse(self.wechat.called)
        failure = self.post()
        self.assertEqual(failure.status_code, 409)
        self.assertTrue(failure.json()['canUseCode'])
        self.assertIn('85407', failure.json()['error'])
        self.assertIn('85405', failure.json()['error'])
        self.assertNotIn('private', failure.json()['error'])
        self.assertFalse(LoginChallenge.objects.exists())
        self.assertEqual(self.browser.post(START, {'mode': 'code'}).status_code, 403)
        self.assertNotIn(phone.CODE, [c.args[0] for c in self.wechat.call_args_list])
        response = self.post(mode='code', next=READER)
        self.assertIn('no-store', response['Cache-Control'])
        data = response.json()
        self.assertTrue(data['image'].startswith('data:image/jpeg;base64,'))
        self.assertNotIn('url', data)
        pk = data['id']
        self.wechat.assert_called_with(phone.CODE, {
            'path': 'pages/confirm/index?ticket=' + pk, 'env_version': 'release', 'width': 430,
        }, 'fake-access-token')
        self.assertEqual(self.post(mode='code').status_code, 409)
        user = get_user_model().objects.create_user('bound')
        Profile.objects.create(user=user, openid='same-mini-id')
        phone.approve(phone.APP, 'same-mini-id', None, pk, 'approve')
        path = '/ebook/phone/' + pk + '/consume/'
        self.assertEqual(Client().post(path).status_code, 409)
        self.assertEqual(self.browser.post(path, HTTP_X_CSRFTOKEN=self.csrf).json()['redirect'], READER)
        self.assertEqual(self.browser.session['_auth_user_id'], str(user.pk))

    def test_plain_scheme_cancel_and_new_ticket(self):
        self.enabled = True
        item = self.post().json()
        self.assertEqual(item['check'], item['id'][-6:].upper())
        self.assertNotIn('image', item)
        self.assertEqual(parse_qs(urlsplit(item['url']).query)['query'], ['ticket=' + item['id']])
        phone.approve(phone.APP, 'mini', None, item['id'], 'deny')
        path = '/ebook/phone/' + item['id'] + '/'
        self.assertEqual(self.browser.get(path + 'status/').json()['state'], 'phone_deny')
        self.assertEqual(self.browser.post(path + 'consume/', HTTP_X_CSRFTOKEN=self.csrf).status_code, 409)
        self.assertNotEqual(self.post().json()['id'], item['id'])
        self.assertEqual(self.browser.get(path + 'status/').json()['state'], 'expired')

    def test_a_late_mobile_approval_cannot_replace_an_authenticated_session(self):
        self.enabled = True
        pk = self.post().json()['id']
        other = get_user_model().objects.create_user('another-user')
        original = get_user_model().objects.create_user('original')
        Profile.objects.create(user=original, openid='mini-id')
        phone.approve(phone.APP, 'mini-id', None, pk, 'approve')
        self.browser.force_login(other)
        path = f'/ebook/phone/{pk}/consume/'
        response = self.browser.post(path, HTTP_X_CSRFTOKEN=self.browser.cookies['ebook_csrf'].value)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.browser.session['_auth_user_id'], str(other.pk))

    def test_probe_reports_capabilities_without_creating_or_disclosing_any_ticket(self):
        for self.enabled in (False, True):
            out = StringIO()
            if self.enabled:
                call_command('check_phone_login', stdout=out)
                self.assertIn('PASS 明文 Scheme', out.getvalue())
            else:
                with self.assertRaises(CommandError):
                    call_command('check_phone_login', stdout=out)
                self.assertIn('85405', out.getvalue())
            self.assertIn('85407', out.getvalue())
            self.assertIn('PASS 正式版确认页路径', out.getvalue())
            for value in ('test-secret', 'fake-access-token', 'private', 'weixin://', 'ticket='):
                self.assertNotIn(value, out.getvalue())
            self.assertFalse(LoginChallenge.objects.exists())
            self.assertFalse(WechatCredential.objects.exists())
            self.assertNotIn(phone.CODE, [c.args[0] for c in self.wechat.call_args_list])


class ProviderTests(TestCase):
    @patch('books.phone_login.requests.post')
    def test_only_wechat_image_responses_become_login_codes(self, post):
        post.return_value = Mock(status_code=200, content=IMAGE)
        self.assertEqual(phone.wechat(phone.CODE, {}, 'token'), {'image': IMAGE})
        post.return_value = Mock(status_code=200, content=b'{"errcode":45029}')
        post.return_value.json.return_value = {'errcode': 45029}
        self.assertEqual(phone.wechat(phone.CODE, {}, 'token'), {'errcode': 45029})
        post.return_value = Mock(status_code=302, content=IMAGE)
        with self.assertRaises(phone.RuleError):
            phone.wechat(phone.CODE, {}, 'token')
        self.assertFalse(post.call_args.kwargs['allow_redirects'])
