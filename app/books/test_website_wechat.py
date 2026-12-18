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
        for status in [302,302,200]:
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
            self.assertContains(response, '打开微信小程序')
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

    @patch('books.phone_login.url_link', return_value='weixin://dl/business/?t=test')
    @patch('books.views.requests.get')
    def test_mobile_browser_approval(self, get, link):
        from .phone_login import APP
        from .website_wechat import key
        WebsiteWechatIdentity.objects.create(user=self.owner, appid='wx-website-test', openid='web', union_key=key('wx-website-test','same'))
        edge = Client(enforce_csrf_checks=True, HTTP_USER_AGENT='Android Mobile')
        edge.get(reverse('ebook-website-wechat-start'))
        csrf = edge.cookies['ebook_csrf'].value
        self.assertEqual(edge.post('/ebook/phone/start/').status_code,403)
        start = edge.post('/ebook/phone/start/',HTTP_X_CSRFTOKEN=csrf).json()
        pk = start['id']
        path = '/ebook/phone/'+pk+'/'
        self.assertEqual(edge.get(path+'status/').json()['state'],'phone_wait')
        get.return_value.json.return_value = {'openid':'mini','unionid':'same'}
        payload = {'appid':APP,'phone_ticket':pk,'action':'approve','code':'valid'}
        with self.settings(WX_APPID=APP,WX_SECRET='test'):
            self.assertEqual(Client().post('/ebook/api/wechat-login/',payload,content_type='application/json').status_code,200)
            self.assertEqual(Client().post('/ebook/api/wechat-login/',payload,content_type='application/json').status_code,409)
        self.assertEqual(Client().post(path+'consume/').status_code,409)
        result = edge.get(path+'status/').json()
        self.assertEqual(result['state'],'phone_ok')
        self.assertEqual(edge.post(path+'consume/').status_code,403)
        self.assertEqual(edge.post(path+'consume/',HTTP_X_CSRFTOKEN=result['csrf']).json()['redirect'],'/ebook/studio/')
        self.assertEqual(edge.session['_auth_user_id'], str(self.owner.pk))
        self.assertEqual(edge.post(path+'consume/',HTTP_X_CSRFTOKEN=edge.cookies['ebook_csrf'].value).status_code,409)
        self.assertEqual(get_user_model().objects.count(),1)

    @patch('books.phone_login.wechat')
    def test_launch_scheme_and_fallback(self, call):
        from .phone_login import APP, url_link
        call.side_effect = [{'access_token':'token'}, {'openlink':'weixin://dl/business/?t=a'},
                            {'errcode':400}, {'url_link':'https://wxaurl.cn/test'}]
        with self.settings(WX_APPID=APP,WX_SECRET='test'):
            self.assertEqual(url_link('a'*32),'weixin://dl/business/?t=a')
            self.assertEqual(url_link('b'*32),'https://wxaurl.cn/test')

    def test_mobile_approval_rejects_cross_account_and_unknown(self):
        from .phone_login import APP, approve
        from .website_wechat import key
        from .models import Profile
        from .domain import RuleError
        other = get_user_model().objects.create_user(username='other-mobile')
        Profile.objects.create(user=other,openid='other-mini')
        WebsiteWechatIdentity.objects.create(user=self.owner,appid='wx-website-test',openid='web',union_key=key('wx-website-test','same'))
        for openid, union, status in [('other-mini','same',409),('unknown',None,403)]:
            with self.assertRaises(RuleError) as error:
                approve(APP,openid,union,'a'*32,'approve')
            self.assertEqual(error.exception.status,status)
        self.assertEqual(get_user_model().objects.count(),2)
