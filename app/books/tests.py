import io, json, tempfile
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit, urlunsplit
from django.conf import settings
from PIL import Image
from django.test import TestCase, Client, override_settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from django.core import signing
from .models import Book, Profile, Page, Tier, MembershipAudit
from ._review_test import approve_creator, reviewed_publish


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(), DEBUG=True, SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False)
class PlatformTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_tiers', verbosity=0)
        cls.user = User.objects.create_user('alice', password='test-strong-password')
        cls.other = User.objects.create_user('bob', password='test-strong-password')
        cls.admin = User.objects.create_superuser('admin', password='test-strong-password')
        approve_creator(cls.user, openid='openid-test')

    def setUp(self):
        self.client.force_login(self.user)

    def req(self, path, method='post', body=None):
        return getattr(self.client, method)('/ebook/api/' + path, data=json.dumps(body or {}), content_type='application/json')

    def create(self):
        r = self.req('books/', body={'title': '测试书'})
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def upload(self, b):
        buf = io.BytesIO()
        Image.new('RGB', (100, 150), 'red').save(buf, 'PNG')
        r = self.client.post(
            f"/ebook/api/books/{b['id']}/upload/",
            {'revision': b['revision'], 'file': SimpleUploadedFile('test.png', buf.getvalue(), content_type='image/png')},
        )
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def test_trial_no_reset_after_delete(self):
        b = self.create()
        start = Profile.objects.get(user=self.user).trial_started
        self.assertEqual(self.req('books/').status_code, 403)
        self.req(f"books/{b['id']}/", 'delete', {'revision': b['revision']})
        self.create()
        self.assertEqual(Profile.objects.get(user=self.user).trial_started, start)

    def test_spread_publish_isolation_and_freeze(self):
        b = self.upload(self.create())
        b['pages'][0]['spread'] = True
        r = self.req(f"books/{b['id']}/", 'put', b)
        self.assertEqual(r.status_code, 200, r.content)
        b = r.json()
        self.assertEqual(self.client.get('/ebook/api/me/').json()['usage']['pages'], 2)
        b = reviewed_publish(self.client, b['id'], b['revision']).json()
        key = b['share']
        b['title'] = '修改草稿'
        self.req(f"books/{b['id']}/", 'put', b)
        visitor = Client()
        r = visitor.get(f'/ebook/api/read/{key}/')
        self.assertEqual(r.json()['title'], '测试书')
        a = b['pages'][0]['asset']
        self.assertEqual(visitor.get(f'/ebook/image/{a}/').status_code, 403)
        self.assertEqual(visitor.get(f'/ebook/image/{a}/?share={key}').status_code, 200)
        Profile.objects.filter(user=self.user).update(trial_started=timezone.now() - timedelta(hours=25))
        self.assertEqual(visitor.get(f'/ebook/api/read/{key}/').status_code, 403)
        self.assertEqual(visitor.get(f'/ebook/image/{a}/?share={key}').status_code, 403)
        self.assertEqual(self.req('books/').status_code, 403)

    def test_ownership_revision_and_quota(self):
        b = self.upload(self.create())
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(f"/ebook/api/books/{b['id']}/").status_code, 404)
        self.client.force_login(self.user)
        old = dict(b)
        b['title'] = 'v2'
        self.assertEqual(self.req(f"books/{b['id']}/", 'put', b).status_code, 200)
        self.assertEqual(self.req(f"books/{b['id']}/", 'put', old).status_code, 409)
        tier = Tier.objects.get(pk='B')
        tier.max_pages = 1
        tier.save()
        p = Profile.objects.get(user=self.user)
        p.tier = tier
        p.expires_at = timezone.now() + timedelta(days=1)
        p.save()
        b = self.client.get(f"/ebook/api/books/{b['id']}/").json()
        b['pages'][0]['spread'] = True
        self.assertEqual(self.req(f"books/{b['id']}/", 'put', b).status_code, 403)
        self.assertFalse(Page.objects.get(book_id=b['id']).spread)

    def test_permission_level_requires_super_admin_and_audits(self):
        body = {'tier': 'P', 'days': 365}
        path = f'users/{self.other.id}/membership/'
        self.assertEqual(self.req(path, 'put', body).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.req(path, 'put', body).status_code, 200)
        self.assertEqual(Profile.objects.get(user=self.other).tier_id, 'P')
        self.assertEqual(MembershipAudit.objects.count(), 1)
        self.assertEqual(self.req(path, 'put', {'tier': 'P', 'days': 0}).status_code, 400)

    def test_super_admin_has_no_personal_book_api(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get('/ebook/api/books/').status_code, 403)
        me = self.client.get('/ebook/api/me/').json()
        self.assertTrue(me['super_admin'])
        self.assertIsNone(me['capacity'])

    def test_profile_notice_confirmation(self):
        r = self.req('profile/consent/', body={'acknowledged': True, 'nickname': '小书友', 'avatar_url': 'https://example.com/a.png'})
        self.assertEqual(r.status_code, 200, r.content)
        self.user.refresh_from_db()
        p = Profile.objects.get(user=self.user)
        self.assertEqual(self.user.first_name, '小书友')
        self.assertTrue(p.profile_confirmed_at)
        self.assertEqual(p.profile_notice_version, '2026-09-18-v1')

    def test_bridge_single_use_and_csrf(self):
        r = self.req('bridge/')
        self.assertEqual(r.status_code, 200, r.content)
        # PUBLIC_ORIGIN is deployment-specific. Pass only path + query to Client.
        parsed = urlsplit(r.json()['url'])
        origin = urlsplit(settings.PUBLIC_ORIGIN)
        self.assertEqual((parsed.scheme, parsed.netloc), (origin.scheme, origin.netloc))
        self.assertEqual(parsed.path, '/ebook/bridge/')
        self.assertIn('ticket', parse_qs(parsed.query))
        url = urlunsplit(('', '', parsed.path, parsed.query, ''))
        visitor = Client()
        self.assertRedirects(visitor.get(url), '/ebook/studio/', fetch_redirect_response=False)
        self.assertEqual(visitor.get(url).status_code, 403)
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.user)
        self.assertEqual(c.post('/ebook/api/books/', data='{}', content_type='application/json').status_code, 403)
        c.get('/ebook/')
        csrf = c.cookies['ebook_csrf'].value
        self.assertEqual(c.post('/ebook/api/books/', data='{}', content_type='application/json', HTTP_X_CSRFTOKEN=csrf).status_code, 201)

    def test_token_and_revocation(self):
        tok = signing.dumps({'uid': self.user.id, 'stamp': self.user.get_session_auth_hash()}, salt='ebook-api')
        c = Client()
        self.assertEqual(c.get('/ebook/api/me/', HTTP_AUTHORIZATION='Bearer ' + tok).status_code, 200)
        self.user.set_password('new-password')
        self.user.save()
        self.assertEqual(c.get('/ebook/api/me/', HTTP_AUTHORIZATION='Bearer ' + tok).status_code, 401)

    def test_unpublish_revoke_and_delete_with_assets(self):
        b = self.upload(self.create())
        b = reviewed_publish(self.client, b['id'], b['revision']).json()
        old = b['share']
        b = self.req(f"books/{b['id']}/publish/", 'delete', {'revision': b['revision']}).json()
        self.assertEqual(Client().get(f'/ebook/api/read/{old}/').status_code, 404)
        self.assertEqual(self.req(f"books/{b['id']}/", 'delete', {'revision': b['revision']}).status_code, 200)

    @override_settings(WX_APPID='', WX_SECRET='')
    def test_malformed_payload_and_unconfigured_wechat(self):
        # This test must not inherit real credentials from config.local.json.
        self.assertEqual(self.client.post('/ebook/api/books/', data='[]', content_type='application/json').status_code, 400)
        with patch('books.views.requests.get') as wechat_get:
            r = Client().post('/ebook/api/wechat-login/', data='{}', content_type='application/json')
            self.assertEqual(r.status_code, 503, r.content)
            self.assertIn('AppID', r.json()['error'])
            wechat_get.assert_not_called()

    @override_settings(WX_APPID='wx-unit-test', WX_SECRET='unit-test-secret-not-a-real-key')
    def test_configured_wechat_requires_login_code(self):
        # Configured, but missing code, is a client error rather than a service error.
        with patch('books.views.requests.get') as wechat_get:
            r = Client().post('/ebook/api/wechat-login/', data='{}', content_type='application/json')
            self.assertEqual(r.status_code, 400, r.content)
            self.assertIn('code', r.json()['error'])
            wechat_get.assert_not_called()

    def test_bridge_accepts_different_public_origins(self):
        # No request is made to these hosts; Client runs the local Django URLconf.
        for origin in ('http://127.0.0.1:8003', 'https://ebook.example.test'):
            with self.subTest(origin=origin), self.settings(PUBLIC_ORIGIN=origin):
                r = self.req('bridge/')
                self.assertEqual(r.status_code, 200, r.content)
                parsed = urlsplit(r.json()['url'])
                self.assertEqual(parsed.scheme + '://' + parsed.netloc, origin)
                self.assertEqual(parsed.path, '/ebook/bridge/')
                self.assertIn('ticket', parse_qs(parsed.query))
                local_url = urlunsplit(('', '', parsed.path, parsed.query, ''))
                visitor = Client()
                self.assertRedirects(visitor.get(local_url), '/ebook/studio/', fetch_redirect_response=False)
                self.assertEqual(visitor.get('/ebook/api/me/').json()['id'], self.user.pk)
                self.assertEqual(visitor.get(local_url).status_code, 403)
