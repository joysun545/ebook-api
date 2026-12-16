"""NR1 regression tests. All users, images and databases are test-only."""
import io
import tempfile
import time
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from PIL import Image
from django.contrib.auth.models import User
from django.core import signing
from django.core.files.base import ContentFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from .models import Book, Page, Asset, Profile, Ticket, Tier
from .views import snapshot
from .native_reader import BUILD, IMAGE_SALT, IMAGE_TTL


@override_settings(PUBLIC_ORIGIN='https://example.test', DEBUG=True,
                   ALLOWED_HOSTS=['testserver', 'example.test'],
                   SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False)
class NativeReaderTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(MEDIA_ROOT=tmp.name)
        override.enable(); self.addCleanup(override.disable)
        self.owner = User.objects.create_user('native-owner', password='test-only-password', first_name='Private Name')
        self.other = User.objects.create_user('native-other', password='test-only-password')
        self.admin = User.objects.create_superuser('native-admin', password='test-only-password')
        Profile.objects.create(user=self.owner, openid='private-openid', real_name='private-person', phone='13800138000')
        self.book = Book.objects.create(owner=self.owner, title='Original title', settings={'ratio':'3:4', 'theme':'ivory', 'effect':'slide'})
        self.pages = [self.make_page(i, spread=(i == 1)) for i in range(2)]
        self.book.published = snapshot(self.book); self.book.save()
        self.pages.append(self.make_page(2))
        self.book.title = 'Latest private draft'; self.book.save()
        self.token = self.api_token(self.owner)
        self.other_token = self.api_token(self.other)
        self.c = Client()

    def make_page(self, pos, spread=False):
        out = io.BytesIO(); Image.new('RGB', (48, 64), 'blue').save(out, 'JPEG')
        asset = Asset(book=self.book, size=len(out.getvalue())*3)
        for key in ('image','thumb','original'):
            getattr(asset, key).save(str(asset.pk) + '.jpg', ContentFile(out.getvalue()), save=False)
        asset.save()
        return Page.objects.create(book=self.book, asset=asset, position=pos, spread=spread, fit='cover', focal_x=25, focal_y=75)

    @staticmethod
    def api_token(u):
        return signing.dumps({'uid':u.pk,'stamp':u.get_session_auth_hash()},salt='ebook-api')

    @staticmethod
    def path(url):
        p = urlsplit(url); return urlunsplit(('', '', p.path, p.query, ''))

    def own(self, token=None):
        return self.c.get(f'/ebook/api/native/books/{self.book.pk}/', HTTP_AUTHORIZATION='Bearer '+(token or self.token))

    def shared(self):
        return Client().get(f'/ebook/api/native/read/{self.book.share_key}/')

    def owner_url(self, field='image_url'):
        r=self.own(); self.assertEqual(r.status_code,200,r.content)
        return self.path(r.json()['pages'][0][field])

    def test_owner_requires_auth(self):
        r=self.c.get(f'/ebook/api/native/books/{self.book.pk}/')
        self.assertEqual(r.status_code,401);self.assertEqual(r.json()['code'],'LOGIN_REQUIRED')
        self.assertIn('no-store',r['Cache-Control'])

    def test_bearer_owner_reads_latest_draft(self):
        r=self.own();self.assertEqual(r.status_code,200,r.content)
        d=r.json();self.assertEqual(d['native_reader'],BUILD)
        self.assertEqual(d['mode'],'owner');self.assertEqual(d['title'],'Latest private draft')
        self.assertEqual(len(d['pages']),3);self.assertEqual(d['page_units'],4)
        self.assertEqual(d['pages'][1]['spread'],True)
        self.assertEqual(d['pages'][0]['focal_x'],25)
        self.assertNotIn('bridge',r.content.decode())

    def test_browser_owner_still_works(self):
        c=Client();c.force_login(self.owner)
        self.assertEqual(c.get(f'/ebook/api/native/books/{self.book.pk}/').status_code,200)

    def test_draft_owner_does_not_need_publication(self):
        self.book.published=None;self.book.save()
        r=self.own();self.assertEqual(r.status_code,200,r.content)
        self.assertIsNone(r.json()['share']);self.assertFalse(r.json()['published'])
        self.assertEqual(self.c.get(self.owner_url()).status_code,200)

    def test_other_user_cannot_read_draft(self):
        self.assertEqual(self.own(self.other_token).status_code,404)

    def test_admin_no_personal_library(self):
        r=self.own(self.api_token(self.admin))
        self.assertEqual(r.status_code,403);self.assertEqual(r.json()['code'],'ADMIN_NO_LIBRARY')

    def test_expired_owner_blocked(self):
        Profile.objects.filter(user=self.owner).update(trial_started=timezone.now()-timedelta(hours=25))
        self.assertEqual(self.own().status_code,403);self.assertEqual(self.shared().status_code,403)

    def test_overquota_owner_blocked(self):
        tier=Tier.objects.create(code='B',name='Test',rank=1,max_books=1,max_pages=1,storage_mb=10)
        Profile.objects.filter(user=self.owner).update(tier=tier,expires_at=timezone.now()+timedelta(days=1))
        self.assertEqual(self.own().status_code,403)

    def test_image_grant_without_browser_cookie(self):
        r=Client().get(self.owner_url());self.assertEqual(r.status_code,200)
        self.assertEqual(r['Content-Type'],'image/jpeg');self.assertIn('no-store',r['Cache-Control'])
        content=b''.join(r.streaming_content);self.assertTrue(content.startswith(b'\xff\xd8'))
        r.close()

    def test_thumbnail_grant_works(self):
        r=Client().get(self.owner_url('thumb_url'));self.assertEqual(r.status_code,200);r.close()

    def test_no_image_grant_rejected(self):
        r=self.c.get(f'/ebook/native/image/{self.pages[0].asset_id}/')
        self.assertEqual(r.status_code,403)

    def test_tampered_grant_rejected(self):
        url=self.owner_url();self.assertEqual(self.c.get(url+'x').status_code,403)

    def test_asset_grant_cannot_be_reused_for_another_asset(self):
        url=self.owner_url().replace(str(self.pages[0].asset_id),str(self.pages[1].asset_id))
        self.assertEqual(self.c.get(url).status_code,403)

    def test_grant_expires(self):
        url=self.owner_url()
        with patch('django.core.signing.time.time',return_value=time.time()+IMAGE_TTL+2):
            r=self.c.get(url)
        self.assertEqual(r.status_code,403);self.assertEqual(r.json()['code'],'IMAGE_GRANT_EXPIRED')

    def test_password_change_revokes_grant(self):
        url=self.owner_url();self.owner.set_password('new-password');self.owner.save()
        self.assertEqual(self.c.get(url).status_code,403)
        self.assertEqual(self.own().status_code,401)

    def test_disabled_owner_revokes_grant_and_share(self):
        url=self.owner_url();self.owner.is_active=False;self.owner.save()
        self.assertEqual(self.c.get(url).status_code,403)
        self.assertEqual(self.shared().status_code,403)

    def test_removing_page_revokes_old_draft_grant(self):
        url=self.owner_url();self.pages[0].delete()
        self.assertEqual(self.c.get(url).status_code,404)

    def test_freezing_after_manifest_revokes_grant(self):
        url=self.owner_url()
        Profile.objects.filter(user=self.owner).update(trial_started=timezone.now()-timedelta(hours=25))
        self.assertEqual(self.c.get(url).status_code,403)

    def test_missing_file_is_controlled_error(self):
        url=self.owner_url();asset=self.pages[0].asset;asset.image.storage.delete(asset.image.name)
        r=self.c.get(url);self.assertEqual(r.status_code,404);self.assertEqual(r.json()['code'],'IMAGE_NOT_FOUND')

    def test_public_uses_published_snapshot_not_current_draft(self):
        r=self.shared();self.assertEqual(r.status_code,200,r.content)
        d=r.json();self.assertEqual(d['mode'],'shared');self.assertEqual(d['title'],'Original title')
        self.assertEqual(len(d['pages']),2);self.assertEqual(d['page_units'],3)
        self.assertNotIn(str(self.pages[2].asset_id),r.content.decode())

    def test_public_response_has_no_private_fields(self):
        r=self.shared()
        for value in ('private-openid','private-person','13800138000','stamp','avatar','company_name'):
            self.assertNotIn(value,r.content.decode())
        self.assertIn('no-store',r['Cache-Control'])

    def test_shared_image_needs_no_login(self):
        url=self.path(self.shared().json()['pages'][0]['image_url'])
        r=Client().get(url);self.assertEqual(r.status_code,200);r.close()

    def test_unpublish_revokes_shared_manifest_and_images(self):
        url=self.path(self.shared().json()['pages'][0]['image_url'])
        self.book.published=None;self.book.save()
        self.assertEqual(self.shared().status_code,404)
        self.assertEqual(self.c.get(url).status_code,403)

    def test_shared_grant_cannot_view_draft_only_image(self):
        url=f'/ebook/image/{self.pages[2].asset_id}/?share={self.book.share_key}'
        self.assertEqual(self.c.get(url).status_code,403)

    def test_reading_never_changes_revision_trial_or_tickets(self):
        before=(self.book.revision,Profile.objects.get(user=self.owner).trial_started,Ticket.objects.count())
        self.own();self.shared();self.c.get(self.owner_url()).close()
        self.book.refresh_from_db()
        after=(self.book.revision,Profile.objects.get(user=self.owner).trial_started,Ticket.objects.count())
        self.assertEqual(before,after)

    def test_empty_book_returns_empty_reader_not_auto_publish(self):
        self.book.published=None;self.book.save();Page.objects.filter(book=self.book).delete()
        r=self.own();self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(r.json()['pages'],[]);self.assertEqual(r.json()['page_units'],0)

    def test_wrong_signed_payload_rejected(self):
        pk=self.pages[0].asset_id
        for obj in ([],{'asset':str(pk),'uid':self.owner.pk,'book':str(self.book.pk),'stamp':123}):
            grant=signing.dumps(obj,salt=IMAGE_SALT)
            self.assertEqual(self.c.get(f'/ebook/native/image/{pk}/?'+urlencode({'grant':grant})).status_code,403)

    def test_native_apis_get_only(self):
        r=self.c.post(f'/ebook/api/native/books/{self.book.pk}/',HTTP_AUTHORIZATION='Bearer '+self.token)
        self.assertEqual(r.status_code,405)

    def test_original_apis_unchanged(self):
        r=self.c.get(f'/ebook/api/books/{self.book.pk}/',HTTP_AUTHORIZATION='Bearer '+self.token)
        self.assertEqual(r.status_code,200);self.assertNotIn('image_url',r.json()['pages'][0])
        self.assertEqual(self.c.get(f'/ebook/api/read/{self.book.share_key}/').json()['title'],'Original title')
