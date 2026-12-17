import json
from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase, Client, override_settings
from django.contrib.auth.models import User
from django.contrib import admin
from django.core import signing
from django.core.management import call_command
from django.utils import timezone
from .models import Profile, LoginChallenge, AdministratorAccount, PlatformAudit, Tier, Book


class PortalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_tiers', verbosity=0)
        cls.user = User.objects.create_user('wechat_user', password='secret-test')
        Profile.objects.create(user=cls.user, openid='test-openid')
        cls.legacy_staff = User.objects.create_user('legacy_manager', password='secret-test', is_staff=True)
        Profile.objects.create(user=cls.legacy_staff, openid='staff-openid')
        cls.root = User.objects.create_superuser('system', password='secret-test')
        # Phone confirmation requires a WeChat-bound account, including superadmins.
        # This is a test fixture only; it does not bind or change any live account.
        Profile.objects.create(user=cls.root, openid='root-test-openid')

    def post(self, c, path, d=None, token=None, method='post'):
        return getattr(c, method)(
            '/ebook/api/' + path,
            data=json.dumps(d or {}),
            content_type='application/json',
            **({'HTTP_AUTHORIZATION': 'Bearer ' + token} if token else {}),
        )

    def tok(self, u):
        return signing.dumps({'uid': u.id, 'stamp': u.get_session_auth_hash()}, salt='ebook-api')

    def start(self, c):
        with patch('books.qr_login.make_code', return_value='data:image/png;base64,AAAA'):
            r = self.post(c, 'qr/start/')
            self.assertEqual(r.status_code, 200, r.content)
            return r.json()['id']

    def test_landing_studio_console_routing(self):
        r = self.client.get('/ebook/')
        self.assertContains(r, '让企业形象')
        self.assertNotContains(r, 'id="shelf"')
        self.assertEqual(self.client.get('/ebook/studio/').status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/ebook/console/').url, '/ebook/studio/')
        self.assertEqual(self.client.get('/ebook/studio/').status_code, 200)
        self.client.force_login(self.root)
        self.assertEqual(self.client.get('/ebook/studio/').url, '/ebook/console/')
        self.assertContains(self.client.get('/ebook/console/'), '用户与权限')

    def test_ordinary_staff_is_not_platform_admin(self):
        self.client.force_login(self.legacy_staff)
        self.assertEqual(self.client.get('/ebook/api/console/users/').status_code, 403)
        self.assertEqual(self.client.get('/ebook/console/').url, '/ebook/studio/')

    def test_qr_requires_explicit_phone_confirmation(self):
        browser = Client()
        pk = self.start(browser)
        phone = Client()
        self.assertEqual(self.post(browser, f'qr/{pk}/consume/').status_code, 409)
        self.assertEqual(self.post(phone, f'qr/{pk}/confirm/', {'action': 'approve'}, self.tok(self.user)).status_code, 200)
        self.assertEqual(browser.get(f'/ebook/api/qr/{pk}/status/').json()['state'], 'approved')
        r = self.post(browser, f'qr/{pk}/consume/')
        self.assertEqual(r.json()['redirect'], '/ebook/studio/')
        self.assertEqual(browser.get('/ebook/api/me/').json()['id'], self.user.pk)
        self.assertEqual(self.post(browser, f'qr/{pk}/consume/').status_code, 409)

    def test_existing_pldp_bridge_challenge_is_no_longer_redeemable(self):
        browser = Client()
        pk = self.start(browser)
        from .models import LoginChallenge
        LoginChallenge.objects.filter(pk=pk).update(state='bridge')
        session = browser.session
        session['ebook_pldp_challenge'] = {'id': pk, 'handle': 'legacy-handle'}
        session.save()
        with patch('books.pldp_bridge.call') as bridge:
            self.assertEqual(browser.get(f'/ebook/api/qr/{pk}/status/').json()['state'], 'expired')
            self.assertEqual(self.post(browser, f'qr/{pk}/consume/').status_code, 409)
        bridge.assert_not_called()

    def test_qr_browser_binding(self):
        a, b = Client(), Client()
        pk = self.start(a)
        self.start(b)
        self.assertEqual(b.get(f'/ebook/api/qr/{pk}/status/').status_code, 404)
        self.post(Client(), f'qr/{pk}/confirm/', {'action': 'approve'}, self.tok(self.user))
        self.assertEqual(self.post(b, f'qr/{pk}/consume/').status_code, 404)
        self.assertEqual(self.post(a, f'qr/{pk}/consume/').status_code, 200)

    def test_qr_deny_expire_and_double_confirmation(self):
        c = Client()
        pk = self.start(c)
        self.assertEqual(self.post(Client(), f'qr/{pk}/confirm/', {'action': 'deny'}, self.tok(self.user)).status_code, 200)
        self.assertEqual(self.post(c, f'qr/{pk}/consume/').status_code, 409)
        self.assertEqual(self.post(Client(), f'qr/{pk}/confirm/', {'action': 'approve'}, self.tok(self.root)).status_code, 409)
        pk = self.start(c)
        LoginChallenge.objects.filter(pk=pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.post(Client(), f'qr/{pk}/confirm/', {'action': 'approve'}, self.tok(self.user)).status_code, 409)

    def test_super_admin_scan_enters_console(self):
        c = Client()
        pk = self.start(c)
        confirmed = self.post(Client(), f'qr/{pk}/confirm/', {'action': 'approve'}, self.tok(self.root))
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        consumed = self.post(c, f'qr/{pk}/consume/')
        self.assertEqual(consumed.status_code, 200, consumed.content)
        self.assertEqual(consumed.json()['redirect'], '/ebook/console/')
        self.assertEqual(c.get('/ebook/api/me/').json()['id'], self.root.pk)
        self.assertEqual(LoginChallenge.objects.get(pk=pk).state, 'consumed')


    def test_qr_confirm_requires_wechat_bound_super_admin(self):
        # A superuser flag alone must never bypass the phone identity requirement.
        for profile_state in ('missing', 'null_openid', 'empty_openid'):
            with self.subTest(profile_state=profile_state):
                Profile.objects.filter(user=self.root).delete()
                if profile_state != 'missing':
                    Profile.objects.create(
                        user=self.root,
                        openid=None if profile_state == 'null_openid' else '',
                    )
                browser = Client()
                pk = self.start(browser)
                r = self.post(Client(), f'qr/{pk}/confirm/', {'action': 'approve'}, self.tok(self.root))
                self.assertEqual(r.status_code, 403, r.content)
                self.assertEqual(r.json()['error'], '请在微信小程序中确认登录')
                challenge = LoginChallenge.objects.get(pk=pk)
                self.assertEqual(challenge.state, 'pending')
                self.assertIsNone(challenge.user_id)
                self.assertEqual(self.post(browser, f'qr/{pk}/consume/').status_code, 409)

    def test_qr_confirm_rejects_browser_session_without_bearer(self):
        browser = Client()
        pk = self.start(browser)
        session_client = Client()
        session_client.force_login(self.root)
        r = self.post(session_client, f'qr/{pk}/confirm/', {'action': 'approve'})
        self.assertEqual(r.status_code, 403, r.content)
        self.assertEqual(r.json()['error'], '请在微信小程序中确认登录')
        self.assertEqual(LoginChallenge.objects.get(pk=pk).state, 'pending')

    def test_qr_approved_account_cannot_be_replaced(self):
        browser = Client()
        pk = self.start(browser)
        first = self.post(Client(), f'qr/{pk}/confirm/', {'action': 'approve'}, self.tok(self.user))
        self.assertEqual(first.status_code, 200, first.content)
        replay = self.post(Client(), f'qr/{pk}/confirm/', {'action': 'approve'}, self.tok(self.root))
        self.assertEqual(replay.status_code, 409, replay.content)
        challenge = LoginChallenge.objects.get(pk=pk)
        self.assertEqual(challenge.state, 'approved')
        self.assertEqual(challenge.user_id, self.user.pk)
        consumed = self.post(browser, f'qr/{pk}/consume/')
        self.assertEqual(consumed.status_code, 200, consumed.content)
        self.assertEqual(consumed.json()['redirect'], '/ebook/studio/')
        self.assertEqual(browser.get('/ebook/api/me/').json()['id'], self.user.pk)

    @override_settings(WX_APPID='wx-unit-test', WX_SECRET='unit-test-secret-not-a-real-key')
    def test_super_admin_wechat_login_to_console(self):
        # Only the WeChat network response is mocked. Token verification, account
        # lookup, challenge confirmation, session creation and permissions are real.
        with patch('books.views.requests.get') as wechat_get:
            wechat_get.return_value.json.return_value = {'openid': 'root-test-openid'}
            login_response = self.post(Client(), 'wechat-login/', {'code': 'unit-test-code'})
            self.assertEqual(login_response.status_code, 200, login_response.content)
            wechat_get.assert_called_once()
        token = login_response.json()['token']
        phone_me = Client().get('/ebook/api/me/', HTTP_AUTHORIZATION='Bearer ' + token)
        self.assertEqual(phone_me.status_code, 200, phone_me.content)
        self.assertEqual(phone_me.json()['id'], self.root.pk)
        self.assertEqual(phone_me.json()['role'], 'super_admin')
        browser = Client()
        pk = self.start(browser)
        confirmed = self.post(Client(), f'qr/{pk}/confirm/', {'action': 'approve'}, token)
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        consumed = self.post(browser, f'qr/{pk}/consume/')
        self.assertEqual(consumed.status_code, 200, consumed.content)
        self.assertEqual(consumed.json()['redirect'], '/ebook/console/')
        self.assertEqual(browser.get('/ebook/api/console/users/').status_code, 200)
        self.assertEqual(browser.get('/ebook/api/books/').status_code, 403)
        self.assertEqual(User.objects.count(), 3)

    def test_qr_session_csrf(self):
        c = Client(enforce_csrf_checks=True)
        self.assertEqual(self.post(c, 'qr/start/').status_code, 403)
        c.get('/ebook/')
        with patch('books.qr_login.make_code', return_value='data:image/png;base64,AAAA'):
            self.assertEqual(c.post('/ebook/api/qr/start/', data='{}', content_type='application/json', HTTP_X_CSRFTOKEN=c.cookies['ebook_csrf'].value).status_code, 200)

    def test_console_permissions_user_status_and_audit(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/ebook/api/console/users/').status_code, 403)
        self.client.force_login(self.root)
        r = self.post(self.client, f'console/users/{self.user.pk}/', {'name': '新名称', 'active': False}, method='put')
        self.assertEqual(r.status_code, 200, r.content)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)
        self.assertEqual(self.user.first_name, '新名称')
        self.assertEqual(PlatformAudit.objects.filter(action='user_update').count(), 1)
        self.assertEqual(self.post(self.client, f'console/users/{self.root.pk}/', {'active': False}, method='put').status_code, 404)
        self.assertEqual(self.post(self.client, f'console/users/{self.user.pk}/', {'is_staff': True}, method='put').status_code, 400)

    def test_tier_management_is_super_admin_only(self):
        self.client.force_login(self.root)
        r = self.post(self.client, 'console/tiers/', {'code': 'B', 'name': '基础版', 'max_books': 6, 'max_pages': 400, 'storage_mb': 1024}, method='put')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Tier.objects.get(pk='B').max_books, 6)
        self.assertEqual(set(admin.site._registry), {AdministratorAccount})

    def test_system_admin_promotes_existing_user_to_super_admin(self):
        self.client.force_login(self.root)
        r = self.client.post('/ebook/admin/books/administratoraccount/add/', {'account': self.user.pk, 'is_active': 'on', '_save': 'Save'})
        self.assertEqual(r.status_code, 302, r.content)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_staff)
        self.assertTrue(self.user.is_superuser)
        self.assertEqual(PlatformAudit.objects.filter(action='super_admin_role').count(), 1)
        self.assertEqual(User.objects.count(), 3)

    def test_share_shell_and_disabled_owner(self):
        b = Book.objects.create(owner=self.user, published={'title': 'Book', 'settings': {}, 'pages': []})
        self.assertEqual(self.client.get(f'/ebook/read/{b.share_key}/').status_code, 200)
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertEqual(self.client.get(f'/ebook/api/read/{b.share_key}/').status_code, 403)
