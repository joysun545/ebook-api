"""Desktop WeChat QR login must complete in the browser that requested it."""
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import WebsiteWechatIdentity
from .website_wechat import key


class EmbeddedLoginTests(TestCase):
    qr = '/ebook/wechat/website/qr/'
    appid = 'wx-website-test'
    secret = 'test-secret'
    reader = '/ebook/read/12345678-abcd-4321-9876-123456789abc/#page=36'

    def setUp(self):
        self.callback = reverse('ebook-website-wechat-callback')
        self.owner = get_user_model().objects.create_user(username='existing-owner')
        self.identity = WebsiteWechatIdentity.objects.create(
            user=self.owner, appid=self.appid, openid='website-openid')
        for name, result in (
            ('credentials', (self.appid, self.secret)),
            ('service_credentials', ('wx-service-test', 'service-secret')),
            ('exchange', (self.identity.openid, None)),
        ):
            mock = patch('books.website_wechat.' + name, return_value=result)
            self.addCleanup(mock.stop)
            setattr(self, name, mock.start())

    def begin(self, client=None, target='', **headers):
        url = self.qr + '?' + urlencode({'next': target})
        response = (client or self.client).post(url, {}, **headers)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        data = response.json()
        self.assertEqual(data['expiresIn'], 300)
        self.assertNotIn(self.secret, response.content.decode())
        url = urlsplit(data['url'])
        self.assertEqual((url.scheme, url.netloc, url.path),
                         ('https', 'open.weixin.qq.com', '/connect/qrconnect'))
        params = parse_qs(url.query)
        for name, value in {
            'appid': self.appid, 'scope': 'snsapi_login', 'response_type': 'code',
            'login_type': 'jssdk', 'self_redirect': 'true',
            'redirect_uri': 'https://ebook.joysundigitech.com' + self.callback + '?embedded=1',
        }.items():
            self.assertEqual(params[name], [value])
        state, = params['state']
        self.assertRegex(state, r'^[a-zA-Z0-9_-]{43}$')
        return state

    def complete(self, state, code='approved', client=None, **headers):
        return (client or self.client).post(
            self.callback, {'state': state, 'code': code}, **headers)

    def assert_error(self, response, status):
        self.assertEqual(response.status_code, status)
        self.assertRegex(response.json()['error'], '[一-鿿]')
        self.assertNotIn('redirect', response.json())

    def test_landing_keeps_login_inside_artwork_and_loads_wechat_on_demand(self):
        page = self.client.get('/ebook/', HTTP_USER_AGENT='Windows NT')
        self.assertContains(page, 'class="enter login-trigger"', count=1)
        self.assertContains(page, 'id="loginModal"', count=1)
        self.assertIn('no-store', page['Cache-Control'])
        html = page.content.decode()
        art = html.split('<figure class="ebook-catalog-art">', 1)[1].split('</figure>', 1)[0]
        self.assertIn('id="loginModal" role="dialog"', art)
        self.assertIn('id="qrSlot"', art)
        self.assertIn('data-qr="' + self.qr + '"', art)
        self.assertIn('data-phone="no"', art)
        self.assertNotIn('<iframe', html)
        self.assertNotIn('showModal()', html)
        self.assertNotIn('ebook_website_wechat', self.client.session)
        self.assertContains(self.client.get('/ebook/', HTTP_USER_AGENT='Android Mobile'), 'data-phone="yes"')
        self.credentials.return_value = ('', '')
        fallback = self.client.get('/ebook/')
        self.assertNotContains(fallback, 'data-qr=')
        self.assertContains(fallback, 'id="qrImage"')

    def test_iframe_get_is_a_stateless_bridge_parent_post_completes_once(self):
        state = self.begin()
        query = {'embedded': '1', 'state': state, 'code': 'iframe-only-code'}
        for browser in (Client(), self.client):
            bridge = browser.get(self.callback, query)
            self.assertEqual(bridge.status_code, 200)
            self.assertEqual(bridge['X-Frame-Options'], 'SAMEORIGIN')
            self.assertIn("frame-ancestors 'self'", bridge['Content-Security-Policy'])
            self.assertEqual(bridge['Referrer-Policy'], 'no-referrer')
            self.assertIn('no-store', bridge['Cache-Control'])
            self.assertNotIn('<script', bridge.content.decode().lower())
            self.assertNotContains(bridge, query['code'])
            self.assertNotContains(bridge, state)
            self.assertFalse(bridge.cookies)
            self.assertNotIn('_auth_user_id', browser.session)
        self.exchange.assert_not_called()
        response = self.complete(state, query['code'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'redirect': '/ebook/studio/'})
        self.assertEqual(self.client.session['_auth_user_id'], str(self.owner.pk))
        self.assert_error(self.complete(state), 409)
        self.exchange.assert_called_once_with(self.appid, self.secret, query['code'])

    def test_start_and_completion_both_require_csrf(self):
        browser = Client(enforce_csrf_checks=True)
        browser.get('/ebook/')
        csrf = browser.cookies['ebook_csrf'].value
        self.assertEqual(browser.get(self.qr).status_code, 405)
        self.assertEqual(browser.post(self.qr).status_code, 403)
        state = self.begin(browser, self.reader, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(self.complete(state, client=browser).status_code, 403)
        self.exchange.assert_not_called()
        response = self.complete(state, client=browser, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(response.json(), {'redirect': self.reader})
        self.assertEqual(browser.session['_auth_user_id'], str(self.owner.pk))

    def test_other_browser_cannot_redeem_or_cancel_the_original_attempt(self):
        state = self.begin()
        other = Client()
        self.assertNotEqual(state, self.begin(other))
        self.assert_error(self.complete(state, client=other), 400)
        self.assertNotIn('_auth_user_id', other.session)
        self.exchange.assert_not_called()
        self.assertEqual(self.complete(state).json(), {'redirect': '/ebook/studio/'})

    def test_mobile_and_unconfigured_desktops_do_not_issue_a_qr(self):
        for ua in ('Android Mobile', 'iPhone MicroMessenger'):
            response = self.client.post(self.qr, HTTP_USER_AGENT=ua)
            self.assert_error(response, 400)
            self.assertNotIn('url', response.json())
        self.credentials.return_value = ('', '')
        self.assert_error(self.client.post(self.qr), 503)
        self.exchange.assert_not_called()

    def test_cancel_or_malformed_code_cannot_authorize(self):
        for payload in ({}, {'code': 'x' * 257}, {'code': 'approved', 'error': 'access_denied'}):
            state = self.begin()
            self.assert_error(self.client.post(self.callback, {'state': state, **payload}), 400)
            self.assert_error(self.complete(state), 400)
        self.exchange.assert_not_called()
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_expired_and_duplicate_parameters_are_rejected_before_exchange(self):
        state = self.begin()
        future = time.time() + 301
        with patch('books.website_wechat.time') as clock:
            clock.time.return_value = future
            self.assert_error(self.complete(state), 400)
        state = self.begin()
        self.assert_error(self.complete(['bad', state]), 400)
        self.assert_error(self.complete(self.begin(), ['bad', 'approved']), 400)
        self.exchange.assert_not_called()
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_untrusted_next_cannot_redirect_or_open_the_console(self):
        for target in ('//example.org/', '/ebook/console/', self.reader + '&next=evil'):
            with self.subTest(target=target):
                browser = Client()
                state = self.begin(browser, target)
                response = browser.post(self.callback, {
                    'state': state, 'code': 'approved', 'next': 'https://example.org/',
                })
                self.assertEqual(response.json(), {'redirect': '/ebook/studio/'})

    def test_superuser_uses_admin_destination(self):
        self.owner.is_superuser = True
        self.owner.save(update_fields=['is_superuser'])
        self.assertEqual(self.complete(self.begin()).json(), {'redirect': '/ebook/console/'})

    def test_unbound_or_disabled_wechat_cannot_create_or_replace_accounts(self):
        self.exchange.return_value = ('unbound', None)
        response = self.complete(self.begin())
        self.assert_error(response, 403)
        self.assertIs(response.json()['unbound'], True)
        self.exchange.return_value = (self.identity.openid, None)
        self.owner.is_active = False
        self.owner.save(update_fields=['is_active'])
        disabled = self.complete(self.begin())
        self.assert_error(disabled, 403)
        self.assertFalse(disabled.json().get('unbound'))
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(WebsiteWechatIdentity.objects.get().openid, self.identity.openid)

    def test_exchange_failure_and_union_conflict_keep_original_identity(self):
        self.exchange.return_value = None
        state = self.begin()
        self.assert_error(self.complete(state), 400)
        self.assert_error(self.complete(state), 400)
        self.assertEqual(self.exchange.call_count, 1)
        self.identity.union_key = key(self.appid, 'original')
        self.identity.save(update_fields=['union_key'])
        self.exchange.return_value = (self.identity.openid, 'different')
        self.assert_error(self.complete(self.begin()), 409)
        self.assertEqual(WebsiteWechatIdentity.objects.get().union_key, self.identity.union_key)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_embedded_state_is_not_an_ordinary_redirect_login(self):
        state = self.begin()
        response = self.client.get(self.callback, {'state': state, 'code': 'not-embedded'})
        self.assertEqual(response.status_code, 400)
        self.exchange.assert_not_called()
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(self.complete(state).json(), {'redirect': '/ebook/studio/'})

    def test_redirect_service_and_binding_attempts_cannot_be_posted_as_login(self):
        start = reverse('ebook-website-wechat-start')
        bind = reverse('ebook-website-wechat-bind')
        other = get_user_model().objects.create_user(username='other')
        self.identity.union_key = key(self.appid, 'same-person')
        self.identity.save(update_fields=['union_key'])
        for flow in ('website', 'service', 'binding'):
            with self.subTest(flow=flow):
                self.exchange.reset_mock()
                browser = Client()
                if flow == 'binding':
                    browser.force_login(other)
                    response = browser.post(bind)
                    self.exchange.return_value = ('other-openid', None)
                else:
                    ua = 'Android MicroMessenger' if flow == 'service' else 'Windows NT'
                    response = browser.get(start, HTTP_USER_AGENT=ua)
                    self.assertIn('snsapi_base' if flow == 'service' else 'snsapi_login', response.url)
                    openid = 'service-openid' if flow == 'service' else self.identity.openid
                    self.exchange.return_value = (openid, 'same-person')
                state, = parse_qs(urlsplit(response.url).query)['state']
                self.assert_error(self.complete(state, client=browser), 409 if flow == 'binding' else 400)
                self.exchange.assert_not_called()
                expected = str(other.pk) if flow == 'binding' else None
                self.assertEqual(browser.session.get('_auth_user_id'), expected)
                # Wrong-channel requests must not consume the ordinary flow's state.
                ordinary = browser.get(self.callback, {'state': state, 'code': 'original'})
                if flow == 'binding':
                    self.assertEqual(ordinary.status_code, 200)
                    self.assertEqual(WebsiteWechatIdentity.objects.get(user=other).openid, 'other-openid')
                else:
                    self.assertRedirects(ordinary, '/ebook/studio/', fetch_redirect_response=False)
                    self.assertEqual(browser.session['_auth_user_id'], str(self.owner.pk))
        self.assertEqual(WebsiteWechatIdentity.objects.get(user=self.owner).openid, self.identity.openid)

    def test_account_change_in_another_tab_cannot_be_overwritten(self):
        state = self.begin()
        other = get_user_model().objects.create_user(username='other')
        self.client.force_login(other)
        response = self.complete(state)
        self.assert_error(response, 409)
        self.exchange.assert_not_called()
        self.assertEqual(self.client.post(self.qr).json(), {'redirect': '/ebook/studio/'})
        self.assertEqual(self.client.session['_auth_user_id'], str(other.pk))
        self.assertEqual(WebsiteWechatIdentity.objects.get().user_id, self.owner.pk)
