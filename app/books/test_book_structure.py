"""BF1 contract tests; synthetic users/files in an isolated Django test database."""
import io,json,tempfile
from copy import deepcopy
from PIL import Image
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase,SimpleTestCase,Client,override_settings
from django.utils import timezone
from . import book_structure as F,design_rules as D
from .models import Book,Page,Asset,Profile
from .domain import usage
from .views import book_dict,snapshot
from ._review_test import approve_creator, reviewed_publish

class BindingRulesTests(SimpleTestCase):
    def test_default(self):self.assertEqual(F.binding({}),{'version':1,'blank_front':False,'blank_back':False})
    def test_both_whites(self):self.assertEqual(F.binding({'blank_front':True,'blank_back':True})['blank_back'],True)
    def test_not_accept_string_flags(self):
        for value in ('true','false','0','',0,1,None):
            with self.subTest(value=value),self.assertRaises(ValueError):F.binding({'blank_front':value})
    def test_unknown_keys_rejected(self):
        with self.assertRaises(ValueError):F.binding({'generated_pages':[{}]})
    def test_nonobject_rejected(self):
        for v in (None,[],True,''):
            with self.subTest(v=v),self.assertRaises(ValueError):F.binding(v)
    def test_version_not_boolean_or_future(self):
        for v in (True,0,2,'1'):
            with self.subTest(v=v),self.assertRaises(ValueError):F.binding({'version':v})
    def test_legacy_settings_remain_legacy(self):self.assertNotIn('binding',D.settings({}))
    def test_normalization_keeps_binding(self):self.assertTrue(D.settings({'binding':{'blank_front':True}})['binding']['blank_front'])
    def test_no_mutation(self):
        s={'binding':{'blank_front':True}};old=deepcopy(s);D.settings(s);self.assertEqual(s,old)
    def test_legacy_publish_unchanged(self):F.validate_publish({},1,None)
    def test_minimum_two_not_even(self):
        for n in (2,3,5,7,8):F.validate_publish({'binding':{}},n,True)
        with self.assertRaises(ValueError):F.validate_publish({'binding':{}},1,True)
    def test_confirm_must_be_true(self):
        for v in (None,'true',1,False):
            with self.subTest(v=v),self.assertRaises(ValueError):F.validate_publish({'binding':{}},4,v)

@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],PUBLIC_ORIGIN='https://example.test',ALLOWED_HOSTS=['testserver','example.test'],DEBUG=True,SESSION_COOKIE_SECURE=False,CSRF_COOKIE_SECURE=False)
class BookStructureTests(TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);o=override_settings(MEDIA_ROOT=t.name);o.enable();self.addCleanup(o.disable)
        self.u=User.objects.create_user('bf-owner',password='test-only');self.v=User.objects.create_user('bf-other',password='test-only');self.admin=User.objects.create_superuser('bf-admin',password='test-only')
        Profile.objects.create(user=self.u, trial_started=timezone.now())
        approve_creator(self.u)
        self.c=Client();self.c.force_login(self.u)
        self.b=Book.objects.create(owner=self.u,title='Book BF1',settings=D.settings({}))
        for i in range(5):
            out=io.BytesIO();Image.new('RGB',(32,48),'white' if i==2 else 'blue').save(out,'WEBP')
            a=Asset(book=self.b,size=len(out.getvalue())*3)
            for key in ('original','image','thumb'):getattr(a,key).save(str(a.pk)+'.webp',ContentFile(out.getvalue()),save=False)
            a.save();Page.objects.create(book=self.b,asset=a,position=i,fit='contain')
    def request(self,method,path,d=None,c=None):return getattr(c or self.c,method)('/ebook/api/'+path,data=json.dumps(d or {}),content_type='application/json')
    def save_rules(self,front=True,back=True):
        self.b.refresh_from_db();d=book_dict(self.b);d['settings']['binding']={'version':1,'blank_front':front,'blank_back':back}
        r=self.request('put',f'books/{self.b.pk}/',d);self.assertEqual(r.status_code,200,r.content);self.b.refresh_from_db();return r.json()
    def publish(self,confirmed=True):
        self.b.refresh_from_db()
        return reviewed_publish(self.c, self.b.pk, self.b.revision, formation_confirmed=confirmed)
    def test_book_feature_marker(self):self.assertEqual(self.c.get(f'/ebook/api/books/{self.b.pk}/').json()['structure_build'],F.BUILD)
    def test_health_keeps_er1_and_adds_structure(self):
        d=Client().get('/ebook/api/health/').json();self.assertEqual(d['editor_build'],D.BUILD);self.assertEqual(d['structure_build'],F.BUILD)
    def test_odd_upload_count_is_publishable(self):self.save_rules();r=self.publish();self.assertEqual(r.status_code,200,r.content);self.assertEqual(len(r.json()['pages']),5)
    def test_empty_options_persist(self):self.save_rules(False,False);self.assertFalse(self.b.settings['binding']['blank_back'])
    def test_system_whites_create_no_page_or_asset(self):
        counts=(Page.objects.count(),Asset.objects.count());self.save_rules();self.assertEqual((Page.objects.count(),Asset.objects.count()),counts)
    def test_system_whites_do_not_increase_quota(self):
        before=usage(self.u);self.save_rules();self.assertEqual(usage(self.u),before);self.publish();self.assertEqual(usage(self.u),before)
    def test_source_order_and_ids_unchanged(self):
        before=list(self.b.pages.values_list('id','asset_id','position','spread'));self.save_rules();self.assertEqual(list(self.b.pages.values_list('id','asset_id','position','spread')),before)
    def test_uploaded_white_file_not_removed_or_changed(self):
        page=self.b.pages.all()[2];files={}
        for k in ('original','image','thumb'):
            with getattr(page.asset,k).open('rb') as f:files[k]=f.read()
        self.save_rules();self.publish()
        for k,expected in files.items():
            with getattr(page.asset,k).open('rb') as f:self.assertEqual(f.read(),expected)
        self.assertTrue(Page.objects.filter(pk=page.pk).exists())
    def test_unconfirmed_publish_rejected(self):self.save_rules();self.assertEqual(self.publish(False).status_code,400);self.b.refresh_from_db();self.assertIsNone(self.b.published)
    def test_string_confirmation_rejected(self):self.save_rules();self.assertEqual(self.publish('true').status_code,400)
    def test_published_snapshot_unchanged_by_draft_binding(self):
        self.save_rules();self.assertEqual(self.publish().status_code,200);self.b.refresh_from_db();key=self.b.share_key;self.save_rules(False,False)
        r=Client().get(f'/ebook/api/read/{key}/');self.assertEqual(r.status_code,200);self.assertTrue(r.json()['settings']['binding']['blank_front']);self.assertEqual(len(r.json()['pages']),5)
    def test_republish_updates_rule_snapshot(self):
        self.save_rules();self.publish();self.save_rules(False,False);self.publish();self.b.refresh_from_db();self.assertFalse(self.b.published['settings']['binding']['blank_front'])
    def test_inplace_draft_mutation_stays_isolated(self):
        self.save_rules();self.b.published=snapshot(self.b);self.b.settings['binding']['blank_front']=False;self.b.save();self.b.refresh_from_db();self.assertTrue(self.b.published['settings']['binding']['blank_front'])
    def test_native_owner_transmits_source_only(self):
        self.save_rules();d=self.c.get(f'/ebook/api/native/books/{self.b.pk}/').json();self.assertEqual(len(d['pages']),5);self.assertEqual(d['page_units'],5);self.assertTrue(d['settings']['binding']['blank_front']);self.assertNotIn('generated',d['pages'][0])
    def test_native_share_uses_saved_rule_snapshot(self):
        self.save_rules();self.publish();self.b.refresh_from_db();d=Client().get(f'/ebook/api/native/read/{self.b.share_key}/').json();self.assertTrue(d['settings']['binding']['blank_back']);self.assertEqual(len(d['pages']),5)
    def test_other_user_cannot_save_rules(self):
        d=book_dict(self.b);d['settings']['binding']={'blank_front':True};c=Client();c.force_login(self.v);self.assertEqual(self.request('put',f'books/{self.b.pk}/',d,c).status_code,404)
    def test_anonymous_cannot_save_rules(self):
        self.assertEqual(self.request('put',f'books/{self.b.pk}/',{'revision':self.b.revision},Client()).status_code,401)
    def test_admin_cannot_publish_owner_book(self):
        c=Client();c.force_login(self.admin);self.assertEqual(self.request('post',f'books/{self.b.pk}/publish/',{'revision':self.b.revision},c).status_code,403)
    def test_revision_conflict_not_overwritten(self):
        d=book_dict(self.b);self.save_rules();d['settings']['binding']={'blank_front':False};self.assertEqual(self.request('put',f'books/{self.b.pk}/',d).status_code,409)
    def test_bad_rule_rolls_back_whole_put(self):
        d=book_dict(self.b);d['title']='bad change';d['settings']['binding']={'blank_front':'false'};r=self.request('put',f'books/{self.b.pk}/',d);self.assertEqual(r.status_code,400);self.b.refresh_from_db();self.assertEqual(self.b.title,'Book BF1')
    def test_synthetic_page_ids_not_accepted_into_pages(self):
        d=book_dict(self.b);d['pages'].append({'id':'system:blank','asset':'blank'});self.assertEqual(self.request('put',f'books/{self.b.pk}/',d).status_code,400)
    def test_new_one_image_formation_requires_back_cover(self):
        self.b.pages.exclude(pk=self.b.pages.first().pk).delete();self.save_rules();self.assertEqual(self.publish().status_code,400)
    def test_legacy_one_image_publication_still_works(self):
        self.b.pages.exclude(pk=self.b.pages.first().pk).delete();self.assertEqual(self.publish().status_code,200)
    def test_unpublish_still_revokes(self):
        self.save_rules();self.publish();self.b.refresh_from_db();key=self.b.share_key;r=self.request('delete',f'books/{self.b.pk}/publish/',{'revision':self.b.revision});self.assertEqual(r.status_code,200);self.assertEqual(Client().get(f'/ebook/api/read/{key}/').status_code,404)
