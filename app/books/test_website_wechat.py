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

    @patch('books.website_wechat.exchange', return_value='website-openid')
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

    @patch('books.website_wechat.exchange', return_value='unbound-openid')
    def test_unbound_identity_does_not_create_or_attach_account(self, exchange):
        state = self.authorize(self.client, 'ebook-website-wechat-start')
        response = self.client.get(reverse('ebook-website-wechat-callback'), {'state': state, 'code': 'login'})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(WebsiteWechatIdentity.objects.exists())
        self.assertEqual(get_user_model().objects.count(), 1)

    @patch('books.website_wechat.exchange', return_value='already-bound')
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
