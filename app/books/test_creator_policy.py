"""Creator permissions are independent from billing and legacy trial flags."""
from datetime import timedelta
from urllib.parse import urlsplit

from django.contrib.auth.models import AnonymousUser, User
from django.core import signing
from django.test import Client, TestCase
from django.utils import timezone

from .backgrounds import url
from .creator_review import review_application, save_application
from .domain import RuleError, can_create, editable, usage
from .models import (
    BackgroundAsset, Book, CreatorApplication, HeldPublication, Profile,
    PublicationReview, Tier, WebsiteWechatIdentity,
)
from .profile_data import account_payload


class CreatorPolicyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('applicant')
        self.admin = User.objects.create_superuser('reviewer', password=None)
        self.profile = Profile.objects.create(user=self.user, openid='wx-user', can_create_books=True)
        self.values = dict(company_name='Studio', contact_name='Contact', phone='12345678', license_image=b'jpeg')
        self.client.force_login(self.user)

    def submit(self):
        save_application(self.user, self.values)
        return CreatorApplication.objects.get(user=self.user)

    def approve(self):
        app = self.submit()
        review_application(self.admin, app.pk, {'decision': 'approved'})
        return app

    def test_no_authority_from_legacy_flag_or_paid_membership(self):
        self.assertFalse(can_create(AnonymousUser()))
        tier = Tier.objects.create(code='Z', name='Plan', rank=99, max_books=100, max_pages=500)
        self.profile.tier = tier
        self.profile.expires_at = timezone.now() + timedelta(days=30)
        self.profile.save()
        self.assertFalse(can_create(self.user))
        self.assertEqual(account_payload(self.user)['role'], 'reader')
        response = self.client.post('/ebook/api/books/', {}, content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.trial_started)
        self.assertFalse(Book.objects.exists())

    def test_stale_flag_does_not_block_new_application_or_reapplication(self):
        self.assertContains(self.client.get('/ebook/studio/creator-application/'), '提交申请')
        app = self.submit()
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.can_create_books)
        self.assertFalse(can_create(self.user))
        with self.assertRaises(RuleError):
            self.submit()
        review_application(self.admin, app.pk, {'decision': 'rejected', 'reason': 'Incomplete'})
        self.assertFalse(can_create(self.user))
        self.approve()
        self.assertTrue(can_create(self.user))
        self.assertEqual(account_payload(self.user)['role'], 'creator')
        with self.assertRaises(RuleError):
            self.submit()
        with self.assertRaises(RuleError):
            review_application(self.admin, app.pk, {'decision': 'rejected', 'reason': 'Too late'})

    def test_miniapp_status_is_based_on_effective_permission(self):
        token = signing.dumps({'uid': self.user.pk, 'stamp': self.user.get_session_auth_hash()}, salt='ebook-api')
        def status():
            response = self.client.get('/ebook/api/miniapp/creator-application/', HTTP_AUTHORIZATION='Bearer ' + token)
            self.assertEqual(response.status_code, 200)
            return response.json()['can_create_books']
        self.assertFalse(status())
        self.approve()
        self.assertTrue(status())

    def test_website_identity_alone_can_apply_and_be_approved(self):
        self.profile.delete()
        binding = WebsiteWechatIdentity.objects.create(user=self.user, appid='web', openid='website')
        self.assertContains(self.client.get('/ebook/studio/creator-application/'), '提交申请')
        self.approve()
        editable(self.user)
        self.assertTrue(account_payload(self.user)['profile']['wechat_bound'])
        binding.delete()
        self.assertFalse(can_create(self.user))
        with self.assertRaises(RuleError):
            editable(self.user)

    def test_no_approval_without_current_binding(self):
        app = self.submit()
        Profile.objects.filter(user=self.user).update(openid='')
        self.assertEqual(self.client.get('/ebook/studio/creator-application/').status_code, 403)
        self.assertEqual(self.client.post('/ebook/api/creator-license-ocr/').status_code, 403)
        with self.assertRaises(RuleError):
            review_application(self.admin, app.pk, {'decision': 'approved'})
        app.refresh_from_db()
        self.assertEqual(app.status, 'pending')
        self.assertIsNone(app.reviewed_by_id)

    def test_active_admin_review_is_required_at_service_boundary(self):
        app = self.submit()
        with self.assertRaises(RuleError):
            review_application(self.user, app.pk, {'decision': 'approved'})
        User.objects.filter(pk=self.admin.pk).update(is_active=False)
        with self.assertRaises(RuleError):
            review_application(self.admin, app.pk, {'decision': 'approved'})
        self.assertFalse(can_create(self.user))

    def test_incomplete_review_does_not_confer_permission(self):
        app = self.approve()
        CreatorApplication.objects.filter(pk=app.pk).update(reviewed_at=None)
        self.assertFalse(can_create(self.user))
        CreatorApplication.objects.filter(pk=app.pk).update(reviewed_at=timezone.now(), reviewed_by=None)
        self.assertFalse(can_create(self.user))
        self.assertEqual(self.submit().status, 'pending')

    def test_revocation_inactivity_and_elevation_override_approval(self):
        self.approve()
        Profile.objects.filter(user=self.user).update(can_create_books=False)
        self.assertFalse(can_create(self.user))
        Profile.objects.filter(user=self.user).update(can_create_books=True)
        User.objects.filter(pk=self.user.pk).update(is_superuser=True)
        self.assertFalse(can_create(self.user))
        User.objects.filter(pk=self.user.pk).update(is_superuser=False, is_active=False)
        self.assertFalse(can_create(self.user))

    def test_expired_approved_user_cannot_edit(self):
        self.approve()
        Profile.objects.filter(user=self.user).update(trial_started=timezone.now() - timedelta(days=2))
        self.assertTrue(can_create(self.user))
        with self.assertRaises(RuleError):
            editable(self.user)

    def test_unapproved_user_cannot_manage_private_backgrounds(self):
        asset = BackgroundAsset.objects.create(owner=self.user, name='Hidden', active=False)
        BackgroundAsset.objects.create(name='Public')
        path = '/ebook/api/backgrounds/'
        self.assertEqual(self.client.get(path, {'archived': '1'}).json()['total'], 1)
        self.assertEqual(self.client.post(path, {'scope': 'personal'}).status_code, 403)
        detail = path + str(asset.pk) + '/'
        self.assertEqual(self.client.put(detail, {'name': 'X'}, content_type='application/json').status_code, 403)
        self.assertEqual(self.client.delete(detail, {'purge': True}, content_type='application/json').status_code, 403)
        self.approve()
        grant = urlsplit(url(asset, user=self.user))
        Profile.objects.filter(user=self.user).update(can_create_books=False)
        self.assertEqual(Client().get(grant.path + '?' + grant.query).status_code, 403)

    def test_held_pages_count_toward_quota_and_prevent_background_purge(self):
        self.approve()
        asset = BackgroundAsset.objects.create(owner=self.user, name='Archived', active=False)
        book = Book.objects.create(owner=self.user, published={'pages': [{'spread': False}]})
        snapshot = {'settings': {'background': {'asset': str(asset.pk)}}, 'pages': [{'spread': True}]}
        HeldPublication.objects.create(book=book, snapshot=snapshot)
        self.assertEqual(usage(self.user)['pages'], 2)
        path = f'/ebook/api/backgrounds/{asset.pk}/'
        self.assertEqual(self.client.delete(path, {'purge': True}, content_type='application/json').status_code, 409)
        HeldPublication.objects.filter(book=book).delete()
        PublicationReview.objects.create(book=book, revision=1, snapshot=snapshot, actor='user', image_count=1,
                                         next_run=timezone.now(), deadline=timezone.now() + timedelta(minutes=30))
        self.assertEqual(self.client.delete(path, {'purge': True}, content_type='application/json').status_code, 409)
        self.assertTrue(BackgroundAsset.objects.filter(pk=asset.pk).exists())
