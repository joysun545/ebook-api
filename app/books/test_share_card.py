import hashlib
from unittest.mock import patch

from django.test import Client, SimpleTestCase, override_settings
from .design_rules import settings

HOST = 'ebook.joysundigitech.com'
KEY = '12345678-1234-1234-1234-123456789abc'
URL = f'https://{HOST}/ebook/read/{KEY}/'
API = f'/ebook/api/read/{KEY}/'


@override_settings(ALLOWED_HOSTS=[HOST], PUBLIC_ORIGIN='https://' + HOST)
class ShareCardTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST=HOST)

    @patch('books.share_preview.published_book')
    def test_public_card(self, lookup):
        book = lookup.return_value
        book.title = 'draft'
        book.published = dict(title='产品目录', settings=settings({'description': '新品 & 详情'}),
                              pages=[dict(asset=KEY, spread=True)])
        response = self.client.get(API + 'card/', secure=True)
        self.assertEqual(response.status_code, 200)
        card = response.json()
        self.assertEqual(card['url'], URL)
        self.assertEqual(card['image'], URL + 'cover/' + KEY + '/')
        self.assertEqual(card['title'], '产品目录')
        self.assertEqual(card['description'], '新品 & 详情')
        self.assertContains(self.client.get(URL, secure=True), '新品 &amp; 详情')
        del book.published['settings']['description']
        self.assertIn('2 页', self.client.get(API + 'card/', secure=True).json()['description'])

    @override_settings(PUBLIC_ORIGIN='https://joytest.site', ALLOWED_HOSTS=['joytest.site', HOST])
    @patch('books.wechat_share.service_credentials', return_value=('wxapp', 'secret'))
    @patch('books.wechat_share.ticket', return_value='ticket')
    @patch('books.share_preview.published_book')
    def test_web_share_with_separate_native_origin(self, lookup, ticket, credentials):
        lookup.return_value.published = {'title': '画册', 'pages': [{'asset': KEY}]}
        legacy = Client(HTTP_HOST='joytest.site')
        for client in (self.client, legacy):
            card = client.get(API + 'card/', secure=True).json()
            self.assertEqual(card['url'], URL)
            self.assertEqual(card['image'], URL + 'cover/' + KEY + '/')
            reader = client.get(f'/ebook/read/{KEY}/', secure=True)
            self.assertContains(reader, f'property="og:url" content="{URL}"')
            self.assertContains(reader, f'property="og:image" content="{card["image"]}"')

        path = API + 'signature/'
        for client, url in [(legacy, URL), (self.client, URL.replace(HOST, 'joytest.site')),
                            (legacy, URL.replace(HOST, 'joytest.site'))]:
            self.assertEqual(client.get(path, {'url': url}, secure=True).status_code, 400)
        ticket.assert_not_called()
        self.assertEqual(self.client.get(path + '?url=' + URL, secure=True).status_code, 200)
        self.assertEqual(self.client.get(path, {'url': URL}, secure=True).status_code, 200)

    @patch('books.wechat_share.service_credentials', return_value=('wxapp', 'secret'))
    @patch('books.wechat_share.ticket', return_value='ticket')
    def test_signature(self, ticket, credentials):
        for url in ('https://example.org/', URL + '#x', URL.replace(KEY, 'other')):
            self.assertEqual(self.client.get(API + 'signature/', {'url': url}, secure=True).status_code, 400)
        ticket.assert_not_called()
        url = URL + '?from=chat&name=a%20b'
        data = self.client.get(API + 'signature/', {'url': url}, secure=True).json()
        raw = f"jsapi_ticket=ticket&noncestr={data['nonceStr']}&timestamp={data['timestamp']}&url={url}"
        self.assertEqual(data['signature'], hashlib.sha1(raw.encode()).hexdigest())
        self.assertEqual(set(data), {'signature', 'nonceStr', 'timestamp', 'appId'})

    @patch('books.share_preview.published_book')
    def test_unpublished_card(self, lookup):
        from .domain import RuleError
        lookup.side_effect = RuleError('已撤销发布', 404)
        response = self.client.get(API + 'card/', secure=True)
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('image', response.json())

    @patch('books.wechat_share.requests.get')
    @patch('books.wechat_share.requests.post')
    def test_cache_ticket(self, post, get):
        from .wechat_share import ticket
        from django.core.cache import cache
        cache.delete('ebook:jsapi:testapp')
        self.addCleanup(cache.delete, 'ebook:jsapi:testapp')
        post.return_value.json.return_value = {'access_token': 'token'}
        get.return_value.json.return_value = {'ticket': 'cached', 'expires_in': 7200}
        for _ in range(2):
            self.assertEqual(ticket('testapp', 'secret'), 'cached')
        self.assertEqual(post.call_count, 1)
        self.assertEqual(get.call_count, 1)
