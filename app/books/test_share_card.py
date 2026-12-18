import hashlib
from io import BytesIO
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import Client, TestCase, override_settings
from django.contrib.auth.models import User
from PIL import Image
from .design_rules import settings

HOST = 'ebook.joysundigitech.com'
KEY = '12345678-1234-1234-1234-123456789abc'
URL = f'https://{HOST}/ebook/read/{KEY}/'
API = f'/ebook/api/read/{KEY}/'


@override_settings(ALLOWED_HOSTS=[HOST], PUBLIC_ORIGIN='https://' + HOST)
class ShareCardTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST=HOST)
        self.user = User.objects.create_user('reader')
        self.client.force_login(self.user)
        published = patch('books.wechat_share.published_book')
        self.signature_book = published.start()
        self.addCleanup(published.stop)

    @patch('books.share_preview.published_book')
    def test_anonymous_read_only(self, lookup):
        lookup.return_value.published = dict(title='书', settings={}, pages=[dict(asset=KEY)])
        guest = Client(HTTP_HOST=HOST)
        self.assertNotContains(guest.get(URL, secure=True), 'id="wxShareDiagnostics"')
        for endpoint in ['card/', 'signature/']:
            self.assertEqual(guest.get(API + endpoint, {'url': URL}, secure=True).status_code, 401)
        self.signature_book.assert_not_called()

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
        self.assertEqual(card['image'], URL + 'cover/' + KEY + '.jpg')
        self.assertEqual(card['title'], '产品目录')
        self.assertEqual(card['description'], '新品 & 详情')
        reader = self.client.get(URL, secure=True)
        self.assertContains(reader, '新品 &amp; 详情')
        self.assertContains(reader, 'property="og:image:secure_url" content="' + card['image'] + '"')
        self.assertContains(reader, 'id="wxShareDiagnostics"', count=1)
        del book.published['settings']['description']
        self.assertIn('2 页', self.client.get(API + 'card/', secure=True).json()['description'])

    @override_settings(PUBLIC_ORIGIN='https://joytest.site', ALLOWED_HOSTS=['joytest.site', HOST])
    @patch('books.wechat_share.service_credentials', return_value=('wxapp', 'secret'))
    @patch('books.wechat_share.ticket', return_value='ticket')
    @patch('books.share_preview.published_book')
    def test_web_share_with_separate_native_origin(self, lookup, ticket, credentials):
        lookup.return_value.published = {'title': '画册', 'pages': [{'asset': KEY}]}
        legacy = Client(HTTP_HOST='joytest.site')
        legacy.force_login(self.user)
        for client in (self.client, legacy):
            card = client.get(API + 'card/', secure=True).json()
            self.assertEqual(card['url'], URL)
            self.assertEqual(card['image'], URL + 'cover/' + KEY + '.jpg')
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
        self.assertEqual(self.client.get(URL + 'cover/' + KEY + '.jpg', secure=True).status_code, 404)

    @patch('books.share_preview.Asset.objects.filter')
    @patch('books.share_preview.published_book')
    def test_jpeg_and_legacy_preview_are_public_only_for_the_published_cover(self, lookup, assets):
        lookup.return_value.published = {'pages': [{'asset': KEY}]}
        source = BytesIO()
        Image.new('RGB', (80, 120), 'red').save(source, 'WEBP')
        assets.return_value.first.return_value.image.open.side_effect = lambda _: ContentFile(source.getvalue())
        for suffix in ('.jpg', '/'):
            response = self.client.get(URL + 'cover/' + KEY + suffix, secure=True)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Content-Type'], 'image/jpeg')
            with Image.open(BytesIO(response.content)) as cover:
                self.assertEqual((cover.format, cover.size), ('JPEG', (600, 600)))
                self.assertGreater(cover.getpixel((300, 300))[0], 245)
                self.assertLess(cover.getpixel((300, 300))[1], 10)
        self.assertEqual(self.client.get(URL + 'cover/' + KEY + '.jpg?wxcover=full', secure=True).content,
                         response.content)
        small = self.client.get(URL + 'cover/' + KEY + '.jpg?wxcover=small', secure=True)
        self.assertEqual(small['Content-Type'], 'image/jpeg')
        self.assertLess(len(small.content), 30 * 1024)
        with Image.open(BytesIO(small.content)) as cover:
            self.assertEqual((cover.format, cover.size), ('JPEG', (300, 300)))
            self.assertGreater(cover.getpixel((150, 150))[0], 245)
        lookup.return_value.published = {'pages': [{'asset': 'changed'}]}
        self.assertEqual(self.client.get(URL + 'cover/' + KEY + '.jpg?wxcover=small', secure=True).status_code, 404)
        self.assertEqual(self.client.get(URL + 'cover/' + KEY + '.jpg', secure=True).status_code, 404)

    @patch('books.wechat_share.service_credentials', return_value=('wxapp', 'secret'))
    @patch('books.wechat_share.ticket')
    def test_safe_ticket_diagnostics(self, ticket, credentials):
        for reason, extra in [('40164', {'wechatCode': 40164}), ('retry', {'retry': True}),
                              ('secret?access_token=private', {})]:
            ticket.side_effect = ValueError(reason)
            response = self.client.get(API + 'signature/', {'url': URL}, secure=True)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {'error': 'ticket unavailable', **extra})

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
