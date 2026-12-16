"""Profile-center integration tests; use isolated Django test DB and temporary media."""
import io
import json
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit, parse_qs
from PIL import Image
from django.contrib.auth.models import User
from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from .models import Profile, PlatformAudit, Book
from .profile_data import DETAILS_NOTICE_VERSION, avatar_version


@override_settings(DEBUG=True, SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False,
                   PUBLIC_ORIGIN='https://example.test', ALLOWED_HOSTS=['testserver', 'example.test'])
class PersonalCenterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_tiers', verbosity=0)
        cls.user = User.objects.create_user('profile-user', password='test-only-password', first_name='原昵称')
        cls.other = User.objects.create_user('profile-other', password='test-only-password')
        cls.root = User.objects.create_superuser('profile-root', password='test-only-password', first_name='管理员昵称')
        Profile.objects.create(user=cls.user, openid='profile-wechat-id')
        Profile.objects.create(user=cls.other, openid='profile-other-id')
        Profile.objects.create(user=cls.root, openid='profile-root-id')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.media = override_settings(MEDIA_ROOT=self.temp.name)
        self.media.enable()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.media.disable)
        self.client.force_login(self.user)

    def body(self, **extra):
        d = {'revision': Profile.objects.get(user=self.user).revision, 'acknowledged': True,
             'nickname': '新的昵称', 'real_name': '张先生', 'company_name': '示例制造公司', 'phone': '13800138000'}
        d.update(extra)
        return d

    def put(self, d=None, client=None):
        return (client or self.client).put('/ebook/api/profile/', data=json.dumps(d if d is not None else self.body()), content_type='application/json')

    @staticmethod
    def image():
        out = io.BytesIO()
        Image.new('RGB', (120, 170), 'blue').save(out, 'PNG')
        return SimpleUploadedFile('avatar.png', out.getvalue(), content_type='image/png')

    def upload(self, **extra):
        data = self.body(**extra)
        for k in ('acknowledged', 'clear_avatar'):
            if k in data: data[k] = 'true' if data[k] else 'false'
        data['file'] = self.image()
        return self.client.post('/ebook/api/profile/', data)

    @staticmethod
    def local_path(url):
        p = urlsplit(url)
        return urlunsplit(('', '', p.path, p.query, ''))

    def test_self_profile_requires_login(self):
        self.assertEqual(Client().get('/ebook/api/profile/').status_code, 401)
        self.assertEqual(Client().put('/ebook/api/profile/', data='{}', content_type='application/json').status_code, 401)

    def test_both_roles_can_open_personal_center(self):
        for user in (self.user, self.root):
            with self.subTest(user=user.pk):
                self.client.force_login(user)
                r = self.client.get('/ebook/profile/')
                self.assertContains(r, '个人中心')
                self.assertContains(r, '公司名称')
                self.assertContains(r, '联系电话')
                self.assertContains(r, '/ebook/console/' if user.is_superuser else '/ebook/studio/')
        self.assertEqual(Client().get('/ebook/profile/').url, '/ebook/?login=1')

    def test_save_persists_all_fields_for_each_role(self):
        for user in (self.user, self.root):
            with self.subTest(role=user.is_superuser):
                self.client.force_login(user)
                before = Profile.objects.get(user=user)
                r = self.put(self.body(revision=before.revision))
                self.assertEqual(r.status_code, 200, r.content)
                user.refresh_from_db(); p = Profile.objects.get(user=user)
                self.assertEqual(user.first_name, '新的昵称')
                self.assertEqual((p.real_name, p.company_name, p.phone), ('张先生', '示例制造公司', '13800138000'))
                self.assertEqual(p.details_notice_version, DETAILS_NOTICE_VERSION)
                self.assertTrue(p.details_confirmed_at)
                self.assertTrue(p.profile_confirmed_at)
                self.assertEqual(r.json()['super_admin'], user.is_superuser)
                if user.is_superuser:
                    self.assertIsNone(r.json()['capacity'])
                    self.assertEqual(self.client.get('/ebook/api/books/').status_code, 403)

    def test_details_notice_not_implicitly_accepted(self):
        d = self.body(); d.pop('acknowledged')
        self.assertEqual(self.put(d).status_code, 400)
        self.assertIsNone(Profile.objects.get(user=self.user).details_confirmed_at)

    def test_existing_identity_notice_is_not_details_consent(self):
        Profile.objects.filter(user=self.user).update(profile_confirmed_at=timezone.now(), profile_notice_version='2026-09-18-v1')
        self.assertEqual(self.put(self.body(acknowledged=False)).status_code, 400)

    def test_already_confirmed_details_can_update_without_reprompt(self):
        self.assertEqual(self.put().status_code, 200)
        d = self.body(phone='023-12345678'); d.pop('acknowledged')
        self.assertEqual(self.put(d).status_code, 200)

    def test_only_nickname_is_sufficient_and_does_not_start_trial(self):
        r = self.put({'revision': 1, 'acknowledged': True, 'nickname': '小书友'})
        self.assertEqual(r.status_code, 200, r.content)
        p = Profile.objects.get(user=self.user)
        self.assertEqual((p.real_name, p.company_name, p.phone), ('', '', ''))
        self.assertIsNone(p.trial_started)
        self.assertEqual(Book.objects.filter(owner=self.user).count(), 0)

    def test_contact_fields_can_be_cleared(self):
        self.assertEqual(self.put().status_code, 200)
        r = self.put(self.body(real_name='', company_name='', phone=''))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(r.json()['profile']['complete'])
        self.assertEqual(r.json()['profile']['phone'], '')

    def test_role_and_other_identity_fields_are_never_editable(self):
        for key in ('is_staff', 'is_superuser', 'role', 'tier', 'openid', 'id', 'user', 'avatar_url', 'expires_at', 'source'):
            with self.subTest(field=key):
                d = self.body(); d[key] = 'injected'
                self.assertEqual(self.put(d).status_code, 400)
        self.user.refresh_from_db(); p = Profile.objects.get(user=self.user)
        self.assertFalse(self.user.is_superuser)
        self.assertEqual(p.openid, 'profile-wechat-id')

    def test_invalid_fields_do_not_partially_save(self):
        for changes in ({'phone': 'abc'}, {'company_name': 'x' * 201}, {'nickname': ''}, {'real_name': []}, {'acknowledged': 'true'}, {'phone': '12\n3456789'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.put(self.body(**changes)).status_code, 400)
                self.user.refresh_from_db()
                self.assertEqual(self.user.first_name, '原昵称')
                self.assertEqual(Profile.objects.get(user=self.user).revision, 1)

    def test_stale_revision_is_rejected_without_overwriting(self):
        d = self.body()
        self.assertEqual(self.put(d).status_code, 200)
        d['nickname'] = '过时修改'
        self.assertEqual(self.put(d).status_code, 409)
        self.user.refresh_from_db(); self.assertEqual(self.user.first_name, '新的昵称')

    def test_authenticated_bearer_uses_current_account(self):
        token = signing.dumps({'uid': self.root.pk, 'stamp': self.root.get_session_auth_hash()}, salt='ebook-api')
        c = Client()
        r = c.put('/ebook/api/profile/', data=json.dumps(self.body()), content_type='application/json', HTTP_AUTHORIZATION='Bearer ' + token)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['id'], self.root.pk)
        self.assertEqual(Profile.objects.get(user=self.user).real_name, '')

    def test_browser_profile_write_enforces_csrf(self):
        c = Client(enforce_csrf_checks=True); c.force_login(self.user)
        self.assertEqual(self.put(client=c).status_code, 403)
        c.get('/ebook/profile/')
        r = c.put('/ebook/api/profile/', data=json.dumps(self.body()), content_type='application/json', HTTP_X_CSRFTOKEN=c.cookies['ebook_csrf'].value)
        self.assertEqual(r.status_code, 200, r.content)

    def test_profile_does_not_expose_openid_or_public_phone(self):
        self.assertEqual(self.put().status_code, 200)
        for path in ('/ebook/api/me/', '/ebook/api/profile/'):
            r = self.client.get(path)
            self.assertNotIn('profile-wechat-id', r.content.decode())
            self.assertIn('no-store', r['Cache-Control'])
            self.assertFalse(r.json()['profile']['phone_verified'])
        b = Book.objects.create(owner=self.user, published={'title': 'Public', 'settings': {}, 'pages': []})
        r = Client().get('/ebook/api/read/' + str(b.share_key) + '/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertNotIn('13800138000', r.content.decode())
        self.assertNotIn('张先生', r.content.decode())

    def test_console_can_search_contact_fields_but_users_cannot(self):
        self.assertEqual(self.put().status_code, 200)
        self.assertEqual(self.client.get('/ebook/api/console/users/?q=示例').status_code, 403)
        self.client.force_login(self.root)
        for q in ('示例', '张先生', '13800138000'):
            with self.subTest(query=q):
                r = self.client.get('/ebook/api/console/users/', {'q': q})
                self.assertEqual(r.status_code, 200, r.content)
                self.assertEqual([u['id'] for u in r.json()['users']], [self.user.pk])
                self.assertEqual(r.json()['users'][0]['company_name'], '示例制造公司')
                self.assertNotIn('profile-wechat-id', r.content.decode())

    def test_legacy_consent_cannot_overwrite_custom_nickname(self):
        self.assertEqual(self.put().status_code, 200)
        r = self.client.post('/ebook/api/profile/consent/', data=json.dumps({'acknowledged': True, 'nickname': '微信用户'}), content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.user.refresh_from_db(); self.assertEqual(self.user.first_name, '新的昵称')

    def test_superadmin_can_acknowledge_identity_notice(self):
        self.client.force_login(self.root)
        r = self.client.post('/ebook/api/profile/consent/', data='{"acknowledged":true}', content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(Profile.objects.get(user=self.root).profile_confirmed_at)

    def test_avatar_and_text_save_atomically_and_reencode(self):
        r = self.upload()
        self.assertEqual(r.status_code, 200, r.content)
        p = Profile.objects.get(user=self.user)
        self.assertTrue(p.avatar.name.startswith('avatars/'))
        self.assertTrue(Path(p.avatar.path).is_file())
        with Image.open(p.avatar.path) as image:
            self.assertEqual(image.size, (512, 512)); self.assertEqual(image.format, 'JPEG')
            self.assertFalse(image.getexif())
        self.assertEqual(p.company_name, '示例制造公司')
        self.assertTrue(r.json()['profile']['avatar_url'].startswith('https://example.test/ebook/avatar/'))

    def test_corrupt_avatar_does_not_save_text(self):
        d = self.body(); d['acknowledged'] = 'true'
        d['file'] = SimpleUploadedFile('fake.png', b'<svg onload="bad"/>', content_type='image/png')
        r = self.client.post('/ebook/api/profile/', d)
        self.assertEqual(r.status_code, 400, r.content)
        self.user.refresh_from_db(); self.assertEqual(self.user.first_name, '原昵称')
        self.assertEqual(Profile.objects.get(user=self.user).revision, 1)
        self.assertFalse(list(Path(self.temp.name).rglob('*.jpg')))

    def test_oversize_avatar_is_rejected(self):
        d = self.body(); d['acknowledged'] = 'true'
        d['file'] = SimpleUploadedFile('large.jpg', b'x' * (5 * 1024 * 1024 + 1), content_type='image/jpeg')
        self.assertEqual(self.client.post('/ebook/api/profile/', d).status_code, 400)

    def test_duplicate_multipart_files_and_fields_are_rejected(self):
        d = self.body(); d['acknowledged'] = 'true'; d['file'] = [self.image(), self.image()]
        self.assertEqual(self.client.post('/ebook/api/profile/', d).status_code, 400)
        d['file'] = self.image(); d['nickname'] = ['a', 'b']
        self.assertEqual(self.client.post('/ebook/api/profile/', d).status_code, 400)

    def test_signed_avatar_cannot_be_enumerated(self):
        r = self.upload(); self.assertEqual(r.status_code, 200, r.content)
        url = r.json()['profile']['avatar_url']
        r = Client().get(self.local_path(url))
        self.assertEqual(r.status_code, 200, r.content if not r.streaming else '')
        body = b''.join(r.streaming_content); r.close()
        self.assertTrue(body.startswith(b'\xff\xd8'))
        self.assertEqual(Client().get('/ebook/avatar/' + str(self.user.pk) + '/').status_code, 403)
        self.assertEqual(Client().get(self.local_path(url).replace('/avatar/' + str(self.user.pk) + '/', '/avatar/' + str(self.other.pk) + '/')).status_code, 403)

    def test_expired_avatar_token_is_rejected(self):
        r = self.upload(); self.assertEqual(r.status_code, 200, r.content)
        url = self.local_path(r.json()['profile']['avatar_url'])
        future = time.time() + 86402
        with patch('django.core.signing.time.time', return_value=future):
            self.assertEqual(Client().get(url).status_code, 403)

    def test_avatar_link_revoked_by_password_change(self):
        r = self.upload(); self.assertEqual(r.status_code, 200, r.content)
        url = self.local_path(r.json()['profile']['avatar_url'])
        self.user.set_password('changed-password'); self.user.save()
        self.assertEqual(Client().get(url).status_code, 403)

    def test_avatar_viewer_permission_is_rechecked(self):
        r = self.upload(); self.assertEqual(r.status_code, 200, r.content)
        p = Profile.objects.get(user=self.user)
        token = signing.dumps({'uid': self.user.pk, 'viewer': self.other.pk, 'stamp': self.other.get_session_auth_hash(), 'version': avatar_version(p)}, salt='ebook-profile-avatar')
        self.assertEqual(Client().get('/ebook/avatar/' + str(self.user.pk) + '/', {'token': token}).status_code, 403)
        self.client.force_login(self.root)
        url = self.client.get('/ebook/api/console/users/', {'q': str(self.user.pk)}).json()['users'][0]['avatar_url']
        User.objects.filter(pk=self.root.pk).update(is_superuser=False)
        self.assertEqual(Client().get(self.local_path(url)).status_code, 403)

    def test_replace_and_clear_avatar_removes_old_files_after_commit(self):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.upload()
        self.assertEqual(r.status_code, 200, r.content)
        old = Profile.objects.get(user=self.user).avatar.path
        old_url = self.local_path(r.json()['profile']['avatar_url'])
        with self.captureOnCommitCallbacks(execute=True):
            r = self.upload()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(Path(old).exists())
        self.assertEqual(Client().get(old_url).status_code, 403)
        new = Profile.objects.get(user=self.user).avatar.path
        with self.captureOnCommitCallbacks(execute=True):
            r = self.put(self.body(clear_avatar=True))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['profile']['avatar_url'], '')
        self.assertFalse(Path(new).exists())

    def test_conflict_or_invalid_text_never_leaves_avatar_file(self):
        for extra in ({'revision': 900}, {'phone': 'not-a-number'}):
            with self.subTest(extra=extra):
                r = self.upload(**extra)
                self.assertIn(r.status_code, (400, 409))
                self.assertFalse(list(Path(self.temp.name).rglob('*.jpg')))

    def test_database_failure_rolls_back_text_and_new_avatar(self):
        with patch('books.profile_views.PlatformAudit.objects.create', side_effect=RuntimeError('test-db-failure')):
            with self.assertRaises(RuntimeError):
                self.upload()
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, '原昵称')
        self.assertFalse(Profile.objects.get(user=self.user).avatar.name)
        self.assertFalse(list(Path(self.temp.name).rglob('*.jpg')))

    def test_audit_does_not_duplicate_sensitive_contact_values(self):
        self.assertEqual(self.put().status_code, 200)
        audit = PlatformAudit.objects.get(action='profile_update')
        self.assertIn('phone', audit.after['fields'])
        self.assertNotIn('13800138000', json.dumps(audit.after))
        self.client.force_login(self.root)
        response = self.client.get('/ebook/api/console/audit/')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn('13800138000', response.content.decode())

    def test_existing_quota_source_and_trial_are_preserved(self):
        when = timezone.now() - timedelta(hours=4)
        end = timezone.now() + timedelta(days=30)
        Profile.objects.filter(user=self.user).update(source=self.root, trial_started=when, tier_id='S', expires_at=end)
        self.assertEqual(self.put().status_code, 200)
        p = Profile.objects.get(user=self.user)
        self.assertEqual((p.source_id, p.trial_started, p.tier_id, p.expires_at), (self.root.pk, when, 'S', end))

    def test_console_name_change_invalidates_stale_self_form(self):
        d = self.body()
        c = Client(); c.force_login(self.root)
        r = c.put('/ebook/api/console/users/' + str(self.user.pk) + '/', data='{"name":"管理端修改"}', content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.put(d).status_code, 409)
