import zipfile
"""ER1 tests run in an isolated Django test database; never use production credentials."""
import io, json, tempfile
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit
from PIL import Image
from django.test import TestCase, Client, override_settings
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from .models import BackgroundAsset, Book, Profile, Asset, Page
from . import design_rules as D
from . import media_codec
from .domain import usage
from .views import snapshot, book_dict
from .backgrounds import url
from ._review_test import approve_creator, reviewed_publish


def picture(mode='RGBA'):
    out=io.BytesIO();im=Image.new(mode,(64,96),(60,120,160,0) if mode=='RGBA' else 'blue');im.putpixel((32,32),(12,44,120,255) if mode=='RGBA' else (12,44,120));im.save(out,'PNG');return out.getvalue()

@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],PUBLIC_ORIGIN='https://example.test',DEBUG=True,SESSION_COOKIE_SECURE=False,CSRF_COOKIE_SECURE=False)
class Editor2Tests(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        ctx=override_settings(MEDIA_ROOT=tmp.name);ctx.enable();self.addCleanup(ctx.disable)
        self.u=User.objects.create_user('er1-user',password='test-password-only')
        self.v=User.objects.create_user('er1-other',password='test-password-only')
        self.admin=User.objects.create_superuser('er1-admin',password='test-password-only')
        Profile.objects.create(user=self.u, trial_started=timezone.now())
        approve_creator(self.u)
        self.c=Client();self.c.force_login(self.u)
        self.b=Book.objects.create(owner=self.u,title='Book',settings={'ratio':'3:4','theme':'ivory','effect':'slide'})
    def req(self,path,body=None,method='post',client=None):
        return getattr(client or self.c,method)('/ebook/api/'+path,data=json.dumps(body or {}),content_type='application/json')
    def file(self):return SimpleUploadedFile('art.png',picture(),content_type='image/png')
    def upload_page(self):
        self.b.refresh_from_db();r=self.c.post(f'/ebook/api/books/{self.b.pk}/upload/',{'revision':self.b.revision,'file':self.file()});self.assertEqual(r.status_code,201,r.content);self.b.refresh_from_db();return r.json()
    def bg(self,owner=None):
        a=BackgroundAsset.objects.create(owner=owner,name='Texture',style='paper',palette='ivory',size=123)
        for k in ('image','thumb','texture'):getattr(a,k).save(str(a.id)+'.webp',ContentFile(media_codec.encode(picture())['image']),save=False)
        a.save();return a
    def recipe(self,a,mode='fixed'):
        return {'mode':mode,'asset':str(a.id),'scope':'both','padding':8,'tint':.18,'stops':[{'at':0,'color':'#e8dfca'},{'at':1,'color':'#416389'}]}
    def put(self,s):
        b=book_dict(self.b);b['settings']=s;return self.req(f'books/{self.b.pk}/',b,'put')
    @staticmethod
    def local(value):
        p=urlsplit(value);return urlunsplit(('', '',p.path,p.query,''))
    def test_custom_ratio_reduced(self):
        r=self.put({'ratio':'210:297','theme':'ivory','effect':'book'});self.assertEqual(r.status_code,200,r.content);self.assertEqual(r.json()['settings']['ratio'],'70:99')
    def test_invalid_ratio_rejected_without_write(self):
        r=self.put({'ratio':'0:297','effect':'slide'});self.assertEqual(r.status_code,400);self.b.refresh_from_db();self.assertEqual(self.b.revision,1)
    def test_both_real_animation_modes_persist(self):
        for effect in ('book','lift'):
            self.b.refresh_from_db();r=self.put({'ratio':'16:9','effect':effect});self.assertEqual(r.status_code,200,r.content);self.assertEqual(r.json()['settings']['effect'],effect)
    def test_webp_upload_only_webp_and_transparency(self):
        self.upload_page();a=Asset.objects.get(book=self.b)
        for k in ('original','image','thumb'):
            f=getattr(a,k);self.assertTrue(f.name.endswith('.webp'))
            with f.open('rb') as src:
                im=Image.open(src);im.load();self.assertEqual(im.format,'WEBP');self.assertIn('A',im.getbands());self.assertEqual(im.getpixel((0,0))[-1],0)
    def test_webp_asset_stores_only_two_files(self):
        self.upload_page();a=Asset.objects.get(book=self.b);self.assertEqual(a.original.name,a.image.name);self.assertEqual(a.size,a.image.size+a.thumb.size)
    def test_archive_order_and_atomic_failure(self):
        def upload_zip(broken):
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w') as archive:
                archive.writestr('pages/10.png', picture())
                archive.writestr('pages/2.png', picture('RGB'))
                if broken:
                    archive.writestr('pages/11.jpg', b'corrupt')
            return self.c.post(f'/ebook/api/books/{self.b.pk}/upload/', {
                'revision': self.b.revision,
                'file': SimpleUploadedFile('wx-temp', data.getvalue()),
                'filename': 'test.ZIP',
            })

        self.assertEqual(upload_zip(True).status_code, 400)
        self.assertFalse(Asset.objects.exists())
        self.assertEqual(upload_zip(False).status_code, 201)
        first, last = self.b.pages.order_by('position')
        with first.asset.image.open('rb') as image:
            self.assertEqual(Image.open(image).mode, 'RGB')
        with last.asset.image.open('rb') as image:
            self.assertEqual(Image.open(image).mode, 'RGBA')
        self.b.refresh_from_db()
        self.assertEqual(self.b.settings['ratio'], '2:3')

    def test_webp_correct_mime_and_compat(self):
        self.upload_page();a=Asset.objects.get(book=self.b);r=self.c.get(f'/ebook/image/{a.pk}/');self.assertEqual(r['Content-Type'],'image/webp');r.close()
        r=self.c.get(f'/ebook/image/{a.pk}/?compat=1');self.assertEqual(r['Content-Type'],'image/png');r.close()
    def test_webp_native_correct_mime(self):
        self.upload_page();r=self.c.get(f'/ebook/api/native/books/{self.b.pk}/');d=r.json();self.assertEqual(d['editor_build'],D.BUILD)
        rr=Client().get(self.local(d['pages'][0]['image_url']));self.assertEqual(rr['Content-Type'],'image/webp');rr.close()
    def test_invalid_upload_no_assets_created(self):
        r=self.c.post(f'/ebook/api/books/{self.b.pk}/upload/',{'revision':self.b.revision,'file':SimpleUploadedFile('bad.png',b'notimage')});self.assertEqual(r.status_code,400);self.assertFalse(Asset.objects.exists())
    def test_bad_revision_upload_rolls_back_files(self):
        r=self.c.post(f'/ebook/api/books/{self.b.pk}/upload/',{'revision':0,'file':self.file()});self.assertEqual(r.status_code,409);self.assertFalse(Asset.objects.exists())
    def test_library_requires_login(self):
        self.assertEqual(Client().get('/ebook/api/backgrounds/').status_code,401)
    def test_library_separates_private_backgrounds(self):
        public=self.bg();own=self.bg(self.u);other=self.bg(self.v)
        ids={a['id'] for a in self.c.get('/ebook/api/backgrounds/').json()['items']};self.assertEqual(ids,{str(public.pk),str(own.pk)})
    def test_user_cannot_upload_system_background(self):
        r=self.c.post('/ebook/api/backgrounds/',{'scope':'system','file':self.file()});self.assertEqual(r.status_code,403)
    def test_admin_can_upload_system_background(self):
        self.c.force_login(self.admin);r=self.c.post('/ebook/api/backgrounds/',{'scope':'system','file':self.file()});self.assertEqual(r.status_code,201,r.content);self.assertIsNone(BackgroundAsset.objects.get(pk=r.json()['id']).owner_id)
    def test_user_can_upload_private_background(self):
        r=self.c.post('/ebook/api/backgrounds/',{'scope':'personal','file':self.file()});self.assertEqual(r.status_code,201,r.content);self.assertEqual(BackgroundAsset.objects.get(pk=r.json()['id']).owner_id,self.u.pk)
    def test_private_background_counts_toward_storage(self):
        self.bg(self.u);self.assertEqual(usage(self.u)['bytes'],123)
    def test_cannot_select_other_users_background(self):
        a=self.bg(self.v);r=self.put({'background':self.recipe(a)});self.assertEqual(r.status_code,403)
    def test_select_library_asset_and_render(self):
        a=self.bg();r=self.put({'background':self.recipe(a)});self.assertEqual(r.status_code,200,r.content);self.assertEqual(r.json()['background_render']['asset'],str(a.id))
    def test_cannot_select_new_archived_asset(self):
        a=self.bg();a.active=False;a.save();self.assertEqual(self.put({'background':self.recipe(a)}).status_code,409)
    def test_existing_book_keeps_archived_background(self):
        a=self.bg();self.assertEqual(self.put({'background':self.recipe(a)}).status_code,200);self.b.refresh_from_db();a.active=False;a.save();self.assertEqual(self.put(self.b.settings).status_code,200)
    def test_replacing_creates_version_and_archives_old(self):
        a=self.bg();self.c.force_login(self.admin);r=self.c.post('/ebook/api/backgrounds/',{'scope':'system','file':self.file(),'replace':str(a.pk)});self.assertEqual(r.status_code,201,r.content);a.refresh_from_db();self.assertFalse(a.active);self.assertNotEqual(r.json()['id'],str(a.pk));self.assertTrue(a.image.storage.exists(a.image.name))
    def test_cannot_replace_others_private_asset(self):
        a=self.bg(self.v);r=self.c.post('/ebook/api/backgrounds/',{'file':self.file(),'replace':str(a.pk)});self.assertEqual(r.status_code,403);self.assertEqual(BackgroundAsset.objects.count(),1)
    def test_retire_does_not_delete_referenced_file(self):
        a=self.bg(self.u);r=self.req(f'backgrounds/{a.pk}/',{},'delete');self.assertEqual(r.status_code,200);a.refresh_from_db();self.assertFalse(a.active);self.assertTrue(a.image.storage.exists(a.image.name))
    def test_cannot_mutate_background_file_in_place(self):
        a=self.bg(self.u);r=self.req(f'backgrounds/{a.pk}/',{'color':'#ffffff'},'put');self.assertEqual(r.status_code,400)
    def test_private_file_anonymous_denied(self):
        a=self.bg(self.u);self.assertEqual(Client().get(f'/ebook/background/{a.pk}/').status_code,403)
    def test_private_grant_and_invalid_grant(self):
        a=self.bg(self.u);r=Client().get(self.local(url(a,user=self.u)));self.assertEqual(r.status_code,200);r.close()
        self.assertEqual(Client().get(f'/ebook/background/{a.pk}/?grant=bad').status_code,403)
    def test_published_private_bg_keeps_snapshot(self):
        self.upload_page();a=self.bg(self.u);self.put({'background':self.recipe(a,'gradient')});self.b.refresh_from_db();self.b.published=snapshot(self.b);self.b.save()
        a.active=False;a.save();r=Client().get(f'/ebook/api/read/{self.b.share_key}/');self.assertEqual(r.status_code,200);render=r.json()['background_render'];self.assertEqual(render['mode'],'gradient')
        image=Client().get(self.local(render['texture_url']));self.assertEqual(image.status_code,200);image.close()
        self.b.settings['background']={'mode':'none'};self.b.save();r=Client().get(f'/ebook/api/read/{self.b.share_key}/');self.assertEqual(r.json()['background_render']['asset'],str(a.pk))
    def test_unpublish_revokes_private_background_share(self):
        a=self.bg(self.u);self.b.settings=D.settings({'background':self.recipe(a)});self.b.published=snapshot(self.b);self.b.save();path=self.local(url(a,share=self.b.share_key));self.b.published=None;self.b.save();self.assertEqual(Client().get(path).status_code,403)
    def test_bad_background_uuid_query_does_not_500(self):
        a=self.bg(self.u);self.assertEqual(Client().get(f'/ebook/background/{a.pk}/?share=not-uuid').status_code,403)
    def test_gradient_counts_spread_as_two(self):
        a=self.bg();p=[{'spread':False},{'spread':True},{'spread':False}];r=D.page_colors(self.recipe(a,'gradient'),p,a.color);self.assertEqual([len(x) for x in r],[1,2,1]);self.assertEqual(r[0][0],'#e8dfca');self.assertEqual(r[-1][-1],'#416389')
    def test_gradient_invalid_nodes_rejected(self):
        a=self.bg();s=self.recipe(a,'gradient');s['stops'][1]['at']=0;self.assertEqual(self.put({'background':s}).status_code,400)
    def test_background_privacy_not_in_public_payload(self):
        a=self.bg(self.u);self.b.settings=D.settings({'background':self.recipe(a)});self.b.published=snapshot(self.b);self.b.save();r=Client().get(f'/ebook/api/read/{self.b.share_key}/');self.assertNotIn('grant=',r.content.decode());self.assertNotIn('openid',r.content.decode())
    def test_health_reports_editor_build(self):
        d=Client().get('/ebook/api/health/').json();self.assertEqual(d['editor_build'],D.BUILD);self.assertEqual(d['version'],'0.5.0')
    def test_gallery_has_csrf_cookie(self):
        c=Client(enforce_csrf_checks=True);c.force_login(self.u);self.assertEqual(c.get('/ebook/backgrounds/').status_code,200);self.assertIn('ebook_csrf',c.cookies)
    def test_legacy_conversion_dry_run_and_commit(self):
        a=Asset(book=self.b,size=123)
        for k in ('image','thumb','original'):getattr(a,k).save(str(a.pk)+'.png',ContentFile(picture()),save=False)
        a.save();old=[f.name for f in (a.image,a.thumb,a.original)]
        self.b.published={'title':'old','settings':self.b.settings,'pages':[{'asset':str(a.pk),'spread':False}]};self.b.save()
        call_command('convert_assets_webp',stdout=io.StringIO());a.refresh_from_db();self.assertEqual([f.name for f in (a.image,a.thumb,a.original)],old)
        with self.captureOnCommitCallbacks(execute=True):call_command('convert_assets_webp',apply=True,delete_originals=True,stdout=io.StringIO())
        a.refresh_from_db();self.assertTrue(all(f.name.endswith('.webp') for f in (a.image,a.thumb,a.original)));self.assertTrue(all(not a.image.storage.exists(x) for x in old));self.b.refresh_from_db();self.assertEqual(self.b.published['pages'][0]['asset'],str(a.pk))
    def test_conversion_requires_explicit_deletion_flag(self):
        with self.assertRaises(CommandError):call_command('convert_assets_webp',apply=True,stdout=io.StringIO())
    def test_storage_failure_preserves_legacy_files(self):
        a=Asset(book=self.b,size=123)
        for k in ('image','thumb','original'):getattr(a,k).save(str(a.pk)+'.png',ContentFile(picture()),save=False)
        a.save();old=[f.name for f in (a.image,a.thumb,a.original)]
        with patch('books.management.commands.convert_assets_webp.media_codec.webp',side_effect=ValueError('test encoding failed')):
            with self.assertRaises(CommandError):call_command('convert_assets_webp',apply=True,delete_originals=True,stdout=io.StringIO(),stderr=io.StringIO())
        a.refresh_from_db();self.assertEqual([f.name for f in (a.image,a.thumb,a.original)],old);self.assertTrue(all(a.image.storage.exists(x) for x in old))

    def test_purge_unreferenced_background_frees_storage(self):
        a=self.bg(self.u);a.active=False;a.save();files=[f.name for f in (a.image,a.thumb,a.texture)]
        with self.captureOnCommitCallbacks(execute=True):r=self.req(f'backgrounds/{a.pk}/',{'purge':True},'delete')
        self.assertEqual(r.status_code,200);self.assertFalse(BackgroundAsset.objects.filter(pk=a.pk).exists());self.assertEqual(usage(self.u)['bytes'],0)
    def test_purge_referenced_background_rejected(self):
        a=self.bg(self.u);self.put({'background':self.recipe(a)});a.active=False;a.save()
        r=self.req(f'backgrounds/{a.pk}/',{'purge':True},'delete');self.assertEqual(r.status_code,409);self.assertTrue(BackgroundAsset.objects.filter(pk=a.pk).exists())
    def test_admin_has_no_personal_background_upload(self):
        self.c.force_login(self.admin);r=self.c.post('/ebook/api/backgrounds/',{'scope':'personal','file':self.file()});self.assertEqual(r.status_code,403)

    def test_replace_malformed_uuid_has_clear_error(self):
        r=self.c.post('/ebook/api/backgrounds/',{'scope':'personal','replace':'bad-uuid','file':self.file()})
        self.assertEqual(r.status_code,400,r.content);self.assertFalse(BackgroundAsset.objects.exists())


    # ER1-FIX1: published JSON must not share mutable containers with a draft.
    def test_snapshot_detaches_nested_background_settings(self):
        a = self.bg(self.u)
        self.b.settings = D.settings({'background': self.recipe(a, 'gradient')})
        frozen = snapshot(self.b)
        self.assertEqual(frozen['settings'], self.b.settings)
        self.assertIsNot(frozen['settings'], self.b.settings)
        self.assertIsNot(frozen['settings']['background'], self.b.settings['background'])
        self.assertIsNot(frozen['settings']['background']['stops'], self.b.settings['background']['stops'])
        self.assertIsNot(frozen['settings']['background']['stops'][0], self.b.settings['background']['stops'][0])

    def test_snapshot_draft_settings_edits_leave_published_json_unchanged(self):
        a = self.bg(self.u)
        self.b.settings = D.settings({'background': self.recipe(a, 'gradient')})
        self.b.published = snapshot(self.b)
        before = json.loads(json.dumps(self.b.published))
        self.b.save()
        self.b.settings['ratio'] = '16:9'
        self.b.settings['effect'] = 'book'
        self.b.settings['background']['padding'] = 12
        self.b.settings['background']['stops'][0]['color'] = '#ffffff'
        self.b.save()
        self.b.refresh_from_db()
        self.assertEqual(self.b.published, before)
        self.assertEqual(self.b.settings['ratio'], '16:9')
        self.assertEqual(self.b.settings['background']['stops'][0]['color'], '#ffffff')

    def test_snapshot_mutation_cannot_change_draft(self):
        a = self.bg(self.u)
        self.b.settings = D.settings({'background': self.recipe(a, 'gradient')})
        before = json.loads(json.dumps(self.b.settings))
        frozen = snapshot(self.b)
        frozen['settings']['background']['stops'][0]['color'] = '#000000'
        frozen['settings']['background']['padding'] = 0
        frozen['settings']['ratio'] = '1:1'
        self.assertEqual(self.b.settings, before)

    def test_book_dict_is_detached_from_live_model_settings(self):
        a = self.bg(self.u)
        self.b.settings = D.settings({'background': self.recipe(a, 'gradient')})
        before = json.loads(json.dumps(self.b.settings))
        result = book_dict(self.b)
        result['settings']['background']['stops'][0]['color'] = '#abcdef'
        result['settings']['background'] = {'mode': 'none'}
        self.assertEqual(self.b.settings, before)

    def test_native_share_keeps_private_background_after_inplace_draft_clear(self):
        self.upload_page()
        a = self.bg(self.u)
        self.b.settings = D.settings({'background': self.recipe(a, 'gradient')})
        self.b.published = snapshot(self.b)
        self.b.save()
        self.b.settings['background'] = {'mode': 'none'}
        self.b.save()
        shared = Client().get(f'/ebook/api/native/read/{self.b.share_key}/')
        self.assertEqual(shared.status_code, 200, shared.content)
        rendered = shared.json()['background_render']
        self.assertEqual(rendered['asset'], str(a.pk))
        self.assertEqual(rendered['mode'], 'gradient')
        image = Client().get(self.local(rendered['texture_url']))
        try:
            self.assertEqual(image.status_code, 200)
        finally:
            image.close()
        draft = self.c.get(f'/ebook/api/native/books/{self.b.pk}/')
        self.assertEqual(draft.status_code, 200, draft.content)
        self.assertEqual(draft.json()['background_render']['mode'], 'none')

    def test_publish_api_changes_background_only_when_republished(self):
        self.upload_page()
        a, new = self.bg(self.u), self.bg(self.u)
        saved = self.put({'background': self.recipe(a, 'gradient')})
        self.assertEqual(saved.status_code, 200, saved.content)
        self.b.refresh_from_db()
        published = reviewed_publish(self.c, self.b.pk, self.b.revision)
        self.assertEqual(published.status_code, 200, published.content)
        self.b.refresh_from_db()
        old_file = self.local(url(a, share=self.b.share_key))
        edited = self.put({'background': self.recipe(new)})
        self.assertEqual(edited.status_code, 200, edited.content)
        for path in (f'read/{self.b.share_key}/', f'native/read/{self.b.share_key}/'):
            with self.subTest(path=path):
                shared = Client().get('/ebook/api/' + path)
                self.assertEqual(shared.status_code, 200, shared.content)
                self.assertEqual(shared.json()['background_render']['asset'], str(a.pk))
        image = Client().get(old_file)
        try:
            self.assertEqual(image.status_code, 200)
        finally:
            image.close()
        self.b.refresh_from_db()
        updated = reviewed_publish(self.c, self.b.pk, self.b.revision)
        self.assertEqual(updated.status_code, 200, updated.content)
        for path in (f'read/{self.b.share_key}/', f'native/read/{self.b.share_key}/'):
            shared = Client().get('/ebook/api/' + path)
            self.assertEqual(shared.status_code, 200, shared.content)
            self.assertEqual(shared.json()['background_render']['asset'], str(new.pk))
        self.assertEqual(Client().get(old_file).status_code, 403)

    def test_nested_gradient_edits_do_not_leak_to_web_or_native_share(self):
        self.upload_page()
        a = self.bg(self.u)
        self.b.settings = D.settings({'background': self.recipe(a, 'gradient')})
        self.b.published = snapshot(self.b)
        expected = json.loads(json.dumps(self.b.published['settings']['background']))
        self.b.save()
        self.b.settings['background']['stops'][0]['color'] = '#000000'
        self.b.settings['background']['stops'][1]['color'] = '#ffffff'
        self.b.save()
        for path in (f'read/{self.b.share_key}/', f'native/read/{self.b.share_key}/'):
            with self.subTest(path=path):
                shared = Client().get('/ebook/api/' + path)
                self.assertEqual(shared.status_code, 200, shared.content)
                self.assertEqual(shared.json()['settings']['background'], expected)

    def test_republish_without_background_revokes_old_private_share_file(self):
        self.upload_page()
        a = self.bg(self.u)
        saved = self.put({'background': self.recipe(a)})
        self.assertEqual(saved.status_code, 200, saved.content)
        self.b.refresh_from_db()
        published = reviewed_publish(self.c, self.b.pk, self.b.revision)
        self.assertEqual(published.status_code, 200, published.content)
        self.b.refresh_from_db()
        old_file = self.local(url(a, share=self.b.share_key))
        saved = self.put({'background': {'mode': 'none'}})
        self.assertEqual(saved.status_code, 200, saved.content)
        image = Client().get(old_file)
        try:
            self.assertEqual(image.status_code, 200)
        finally:
            image.close()
        self.b.refresh_from_db()
        published = reviewed_publish(self.c, self.b.pk, self.b.revision)
        self.assertEqual(published.status_code, 200, published.content)
        for path in (f'read/{self.b.share_key}/', f'native/read/{self.b.share_key}/'):
            shared = Client().get('/ebook/api/' + path)
            self.assertEqual(shared.status_code, 200, shared.content)
            self.assertEqual(shared.json()['background_render']['mode'], 'none')
        self.assertEqual(Client().get(old_file).status_code, 403)
