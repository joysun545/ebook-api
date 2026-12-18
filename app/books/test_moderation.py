"""Test both clients and the real encrypted callback against a temporary DB."""
from datetime import timedelta
import importlib
from io import BytesIO, StringIO
import os
import tempfile
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit

from django.apps import apps
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from PIL import Image

from . import moderation as service, wechat_security as api
from ._review_test import approve_creator
from .models import (Asset, BackgroundAsset, Book, CreatorApplication, HeldPublication,
                     Page, Profile, PublicationReview, ReviewIdentity, WebsiteWechatIdentity)
from .phone_login import APP
from .test_wechat_security import PUSH, encrypt, event, query, response
from .views import snapshot
from .website_wechat import key


@override_settings(WX_APPID=APP, WX_SECRET='fixture')
class PublicationTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = override_settings(MEDIA_ROOT=temp.name)
        config.enable()
        self.addCleanup(config.disable)
        self.user = User.objects.create_user('author')
        self.profile = approve_creator(self.user)
        self.client.force_login(self.user)
        self.book = Book.objects.create(owner=self.user, title='原书名', settings={'description': '原简介'})
        self.path = f'/ebook/api/books/{self.book.pk}/'
        self.read = f'/ebook/api/read/{self.book.share_key}/'
        self.native = f'/ebook/api/native/read/{self.book.share_key}/'
        self.page = self.new_page(0)
        service.remember('mock-openid', '')
        self.traces = []
        self.urls = []
        def submit(raw, url):
            self.assertEqual(raw, 'mock-openid')
            self.urls.append(urlsplit(url).path)
            self.traces.append('trace-' + str(len(self.urls)))
            return self.traces[-1]
        self.images = self.enterContext(patch.object(api, 'submit_image', side_effect=submit))
        self.text = self.enterContext(patch.object(api, 'check_text', return_value='pass'))

    @staticmethod
    def picture():
        image = BytesIO()
        Image.new('RGBA', (240, 320), 'red').save(image, 'WEBP')
        return ContentFile(image.getvalue(), 'page.webp')

    def new_page(self, pos):
        asset = Asset.objects.create(book=self.book, image=self.picture(), thumb=self.picture())
        return Page.objects.create(book=self.book, asset=asset, position=pos, title='页眉' + str(pos))

    def post(self, **fields):
        self.book.refresh_from_db()
        return self.client.post(self.path + 'publish/', {'revision': self.book.revision, **fields},
                                content_type='application/json')

    def submit(self, **fields):
        result = self.post(**fields)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.json()['review_status'], 'pending')
        self.book.refresh_from_db()
        return self.book.reviews.get(status='pending')

    def step(self, count=1):
        for _ in range(count):
            self.assertTrue(service.process_next())
        self.book.refresh_from_db()

    def complete(self):
        for trace in self.traces:
            self.assertTrue(service.on_result(trace, 'pass'))
        self.step()

    def test_full_review_including_background_and_callback(self):
        self.new_page(1)
        bg = BackgroundAsset.objects.create(owner=self.user, name='布纹', image=self.picture(), texture=self.picture())
        self.book.settings['background'] = {'mode': 'fixed', 'asset': str(bg.pk)}
        self.book.save()
        job = self.submit()
        self.assertFalse(self.post().json()['published'])
        self.assertEqual(self.book.reviews.count(), 1)
        bg.name = '新草稿名称'
        bg.save()
        self.step(5)
        self.text.assert_called_once_with('mock-openid', '原书名\n原简介\n布纹\n页眉0\n页眉1')
        self.assertEqual(self.images.call_count, 4)
        self.assertIsNone(self.book.published)
        for url in self.urls:
            data = Client().get(url)
            self.assertEqual(data['Content-Type'], 'image/jpeg')
            self.assertEqual(Image.open(BytesIO(data.content)).format, 'JPEG')
            self.assertIn('no-store', data['Cache-Control'])
            self.assertEqual(Client().get(url[:-4] + 'x.jpg').status_code, 404)
        for trace in self.traces[:-1]:
            with patch.dict(os.environ, PUSH):
                encrypted = encrypt(event(trace_id=trace))
                endpoint = '/ebook/security/callback/?' + urlencode(query(encrypted))
                result = Client(enforce_csrf_checks=True).post(endpoint, {'Encrypt': encrypted},
                                                               content_type='application/json')
                self.assertEqual(result.content, b'success')
            self.assertTrue(service.on_result(trace, 'pass'))
        self.assertEqual(Client().get(self.read).status_code, 404)
        self.assertEqual(Client().get(self.native).status_code, 404)
        self.assertEqual(Client().get(self.urls[0]).status_code, 404)
        self.assertFalse(service.on_result('unknown-trace', 'pass'))
        self.complete()
        self.assertEqual(self.book.revision, job.revision)
        job.refresh_from_db()
        self.assertEqual(job.status, 'approved')
        self.assertIsNone(job.snapshot)
        guest = Client()
        self.assertFalse(guest.get(self.read).json()['can_share'])
        self.assertTrue(self.client.get(self.read).json()['can_share'])
        self.assertEqual(guest.post(self.read + 'share/').status_code, 401)
        self.assertEqual(self.client.post(self.read + 'share/').status_code, 200)
        self.assertEqual(guest.get(self.native).json()['background_render']['name'], '布纹')
        self.assertEqual(guest.get(self.urls[-1]).status_code, 404)
        self.assertNotIn('trace-', guest.get(self.read).content.decode())

    def test_rejected_text_never_queues_media_or_exposes_result(self):
        self.text.return_value = 'review'
        self.submit()
        self.step()
        self.images.assert_not_called()
        data = self.client.get(self.path).json()
        self.assertFalse(data['published'])
        self.assertEqual(data['review_status'], 'rejected')
        self.assertEqual(data['review_message'], service.MESSAGES['rejected'])
        self.assertNotIn('reason', data)

    def test_unapproved_changes_never_replace_good_snapshot(self):
        self.submit()
        self.step(2)
        self.complete()
        old = self.book.published
        self.book.title = '草稿'
        self.book.save()
        self.submit()
        self.step(2)
        service.on_result(self.traces[-1], 'risky')
        service.on_result(self.traces[-1], 'pass')
        self.step()
        self.assertEqual(self.book.published, old)
        data = self.client.get(self.path).json()
        self.assertEqual((data['review_status'], data['share_title']), ('rejected', '原书名'))
        self.assertEqual(Client().get(self.read).json()['title'], '原书名')

    def test_late_callback_after_unpublish_does_not_resurrect(self):
        job = self.submit()
        self.step(2)
        old = self.book.share_key
        r = self.client.delete(self.path + 'publish/', {'revision': job.revision}, content_type='application/json')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(service.on_result(self.traces[0], 'pass'))
        self.assertFalse(service.process_next())
        self.book.refresh_from_db()
        self.assertNotEqual(self.book.share_key, old)
        self.assertIsNone(self.book.published)

    def test_edit_cancels_pending(self):
        job = self.submit()
        self.step(2)
        row = self.client.get(self.path).json()
        r = self.client.put(self.path, dict(row, title='新书'), content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        service.on_result(self.traces[0], 'pass')
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')
        self.assertIsNone(job.snapshot)
        self.assertFalse(service.process_next())

    def test_error_timeout_and_permission_withdrawal(self):
        self.text.side_effect = api.SecurityError('wx_40164')
        job = self.submit()
        self.step()
        job.refresh_from_db()
        self.assertEqual((job.status, job.reason), ('error', 'wx_40164'))
        self.assertNotIn('40164', self.client.get(self.path).content.decode())
        self.text.side_effect = None
        job = self.submit()
        self.step(2)
        PublicationReview.objects.filter(pk=job.pk).update(deadline=timezone.now()-timedelta(seconds=2))
        self.complete()
        self.assertIsNone(self.book.published)
        job = self.submit()
        self.step(2)
        CreatorApplication.objects.filter(user=self.user).update(status='rejected')
        self.complete()
        job.refresh_from_db()
        self.assertEqual(job.reason, 'permission')
        self.assertIsNone(self.book.published)

    def test_historical_hold_rechecks_old_snapshot_without_republishing_draft(self):
        original = snapshot(self.book)
        share = self.book.share_key
        self.book.published = original
        self.book.title = '从未发布过的私人草稿'
        self.book.save()
        self.page.delete()
        self.new_page(2)
        module = importlib.import_module('books.migrations.0012_hold_legacy')
        module.hold_unchecked_publications(apps, connection.schema_editor())
        self.assertEqual(Client().get(self.native).status_code, 404)
        self.assertTrue(self.client.get(self.path).json()['held_publication'])
        call_command('cleanup_assets', apply=True, stdout=StringIO())
        self.assertTrue(self.book.assets.filter(pk=original['pages'][0]['asset']).exists())
        self.submit(review_held=True)
        self.step(2)
        self.assertNotIn('草稿', self.text.call_args.args[1])
        self.complete()
        self.assertEqual(self.book.share_key, share)
        self.assertEqual(self.book.published, original)
        self.assertFalse(HeldPublication.objects.exists())
        self.assertEqual(Client().get(self.native).json()['title'], '原书名')
        self.assertEqual(self.book.title, '从未发布过的私人草稿')
        self.assertEqual(self.post(review_held=True).status_code, 409)

    def test_no_client_provided_openid_or_expired_cached_session(self):
        cipher = ReviewIdentity.objects.get()
        self.assertNotIn(b'mock-openid', bytes(cipher.encrypted))
        ReviewIdentity.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.post(openid='mock-openid').json()['code'], 'wechat_review_login')
        with patch.object(api, 'exchange', return_value=('different', '')):
            self.assertEqual(self.post(wx_code='fixture').status_code, 403)
        self.assertFalse(PublicationReview.objects.exists())
        with patch.object(api, 'exchange', return_value=('mock-openid', '')):
            self.submit(wx_code='fixture')

    @patch.dict(os.environ, EBOOK_MINIAPP_APPID=APP, EBOOK_MINIAPP_SECRET='fixture', EBOOK_WECHAT_WEB_APPID='web')
    @override_settings(WX_APPID='other-app')
    def test_website_union_verification_and_dedicated_login(self):
        ReviewIdentity.objects.all().delete()
        Profile.objects.filter(user=self.user).update(openid=None)
        website = WebsiteWechatIdentity.objects.create(user=self.user, appid='web', openid='site-id',
                                                        union_key=key('web', 'same'))
        endpoint = '/ebook/api/security/identity/'
        self.assertFalse(self.client.get(endpoint + '?status=1').json()['ready'])
        with patch('books.views.requests.get', return_value=response({'openid': 'raw-mini', 'unionid': 'same'})):
            login = Client().post('/ebook/api/wechat-login/', {'code': 'from-wechat', 'appid': APP},
                                  content_type='application/json')
        self.assertIn('token', login.json())
        self.assertTrue(self.client.get(endpoint).json()['ready'])
        mini = Profile.objects.get(openid='miniapp:' + key(APP, 'raw-mini')).user
        self.assertNotEqual(self.user, mini)
        self.assertEqual(service.identity_for(mini), 'raw-mini')
        self.assertEqual(service.identity_for(self.user), 'raw-mini')
        website.union_key = key('web', 'different')
        website.save()
        self.assertIsNone(service.identity_for(self.user))

    def test_deletion_while_wechat_is_processing(self):
        self.submit()
        self.step()
        def delete_while_awaiting_response(*args):
            Book.objects.filter(pk=self.book.pk).delete()
            return 'late-id'
        self.images.side_effect = delete_while_awaiting_response
        self.assertTrue(service.process_next())
        self.assertFalse(PublicationReview.objects.exists())

    def test_explicit_violation_code_is_not_a_network_error(self):
        self.text.side_effect = api.SecurityError('wx_87014')
        self.submit()
        self.step()
        self.assertEqual(self.client.get(self.path).json()['review_status'], 'rejected')
        self.assertIsNone(self.book.published)

    def test_unbound_legacy_creator_needs_binding_before_verifying(self):
        with override_settings(WX_APPID='legacy-app'):
            info = self.client.get('/ebook/api/security/identity/').json()
        self.assertIn('绑定网站微信', info['binding_hint'])
        self.assertFalse(info['ready'])

    def test_all_titles_in_text_batches(self):
        pages = [{'title': str(i) + '文' * 94} for i in range(106)]
        payload = dict(title='目录', pages=pages)
        batches = list(service.text_batches(payload))
        self.assertGreater(len(batches), 1)
        self.assertLessEqual(max(map(len, batches)), 2000)
        self.assertEqual('\n'.join(batches).splitlines(), ['目录']+[p['title'] for p in pages])
