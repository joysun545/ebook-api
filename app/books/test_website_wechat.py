from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import WebsiteWechatIdentity


class WebsiteWechatTests(TestCase):
    def setUp(self):
        setup = patch('books.website_wechat.credentials', return_value=('wx-website-test', 'test-secret'))
        setup.start()
        self.addCleanup(setup.stop)
        self.owner = get_user_model().objects.create_user(username='existing-owner')

    def authorize(self, client, route, method='get'):
        response = getattr(client, method)(reverse(route))
        self.assertEqual(response.status_code, 302)
        return parse_qs(urlsplit(response.url).query)['state'][0]

    @patch('books.website_wechat.exchange', return_value=('website-openid', None))
    def test_binding_and_fresh_login_reuse_existing_account(self, exchange):
        self.client.force_login(self.owner)
        state = self.authorize(self.client, 'ebook-website-wechat-bind', 'post')
        callback = reverse('ebook-website-wechat-callback')
        self.assertEqual(self.client.get(callback, {'state': state, 'code': 'bind'}).status_code, 200)
        self.assertEqual(WebsiteWechatIdentity.objects.get().user_id, self.owner.pk)
        self.assertEqual(self.client.get(callback, {'state': state, 'code': 'replayed'}).status_code, 400)

        new_browser = Client()
        state = self.authorize(new_browser, 'ebook-website-wechat-start')
        response = new_browser.get(callback, {'state': state, 'code': 'login'})
        self.assertRedirects(response, '/ebook/studio/', fetch_redirect_response=False)
        self.assertEqual(new_browser.session['_auth_user_id'], str(self.owner.pk))
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(exchange.call_count, 2)

    @patch('books.website_wechat.exchange', return_value=('unbound-openid', None))
    def test_unbound_identity_does_not_create_or_attach_account(self, exchange):
        state = self.authorize(self.client, 'ebook-website-wechat-start')
        response = self.client.get(reverse('ebook-website-wechat-callback'), {'state': state, 'code': 'login'})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(WebsiteWechatIdentity.objects.exists())
        self.assertEqual(get_user_model().objects.count(), 1)

    @patch('books.website_wechat.exchange', return_value=('already-bound', None))
    def test_binding_cannot_move_another_accounts_identity(self, exchange):
        other = get_user_model().objects.create_user(username='other')
        WebsiteWechatIdentity.objects.create(user=other, appid='wx-website-test', openid='already-bound')
        self.client.force_login(self.owner)
        state = self.authorize(self.client, 'ebook-website-wechat-bind', 'post')
        response = self.client.get(reverse('ebook-website-wechat-callback'), {'state': state, 'code': 'bind'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(WebsiteWechatIdentity.objects.get().user_id, other.pk)

    def test_binding_requires_authentication_and_csrf(self):
        path = reverse('ebook-website-wechat-bind')
        self.assertEqual(self.client.post(path).status_code, 403)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        self.assertEqual(client.post(path).status_code, 403)

    @patch('books.website_wechat.service_credentials', return_value=('mp', 'secret'))
    @patch('books.website_wechat.exchange')
    def test_mobile_reuses_web_account(self, exchange, mp):
        WebsiteWechatIdentity.objects.create(user=self.owner, appid='wx-website-test', openid='web')
        exchange.side_effect = [('web','same'), ('phone',None), ('phone','same'), ('phone',None), ('phone','other')]
        callback = reverse('ebook-website-wechat-callback')
        state = self.authorize(self.client, 'ebook-website-wechat-start')
        self.client.get(callback, {'state':state,'code':'desktop'})
        def finish(client, response):
            state = parse_qs(urlsplit(response.url).query)['state'][0]
            return client.get(callback, {'state':state,'code':'mobile'})
        for status in [302,302,403]:
            client = Client(HTTP_USER_AGENT='iPhone MicroMessenger')
            response = client.get('/ebook/')
            self.assertIn('scope=snsapi_base',response.url)
            response = finish(client,response)
            if exchange.call_count == 2:
                self.assertIn('scope=snsapi_userinfo',response.url)
                response = finish(client,response)
            self.assertEqual(response.status_code,status)
            if status == 302:
                self.assertEqual(client.session['_auth_user_id'],str(self.owner.pk))
            else:
                self.assertNotIn('_auth_user_id',client.session)
        self.assertEqual(get_user_model().objects.count(),1)

    def test_phone_browser_does_not_show_desktop_qr(self):
        route = reverse('ebook-website-wechat-start')
        for ua in ('Android Mobile EdgA', 'iPhone Safari'):
            response = self.client.get(route, {'next': 'https://example.org'}, HTTP_USER_AGENT=ua)
            self.assertContains(response, '复制链接')
            self.assertNotContains(response, 'example.org')
        self.assertIn('/qrconnect?', self.client.get(route, HTTP_USER_AGENT='Windows NT').url)

    @patch('books.website_wechat.service_credentials', return_value=('mp', 'secret'))
    @patch('books.website_wechat.exchange', return_value=('phone', 'unmatched'))
    def test_missing_web_union(self, exchange, service):
        client = Client(HTTP_USER_AGENT='Android MicroMessenger')
        state = self.authorize(client, 'ebook-website-wechat-start')
        response = client.get(reverse('ebook-website-wechat-callback'), {'state':state,'code':'x'})
        self.assertContains(response, 'M02', status_code=403)
        self.assertNotIn('_auth_user_id',client.session)

    @patch('books.website_wechat.service_credentials', return_value=('mp', 'secret'))
    @patch('books.website_wechat.exchange', return_value=('phone', 'same'))
    def test_edge_pin(self, exchange, service):
        from .website_wechat import key
        WebsiteWechatIdentity.objects.create(user=self.owner, appid='wx-website-test', openid='web', union_key=key('wx-website-test','same'))
        edge = Client(HTTP_USER_AGENT='Android Mobile')
        wx = Client(HTTP_USER_AGENT='Android MicroMessenger')
        start = reverse('ebook-website-wechat-start')
        link = edge.get(start).context['wechat_link']
        state = parse_qs(urlsplit(wx.get(link).url).query)['state'][0]
        wx.get(start)
        pin = wx.get(reverse('ebook-website-wechat-callback'), {'state':state,'code':'valid'}).context['pin']
        path = '/ebook/wechat/website/redeem/'
        self.assertEqual(Client().post(path, {'pin':pin}).status_code,403)
        self.assertEqual(edge.post(path, {'pin':pin}).status_code,302)
        self.assertEqual(edge.session['_auth_user_id'],str(self.owner.pk))
        self.assertEqual(edge.post(path, {'pin':pin}).status_code,403)
