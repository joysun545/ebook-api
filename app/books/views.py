from tempfile import TemporaryDirectory
from pathlib import Path
from . import page_import, moderation, wechat_security
import hashlib, io, json, secrets, uuid, warnings
from datetime import timedelta
from copy import deepcopy
from functools import wraps
from PIL import Image, ImageOps, UnidentifiedImageError
import requests
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.core import signing
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import F
from django.http import JsonResponse, FileResponse, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.middleware.csrf import CsrfViewMiddleware, get_token
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET
from .models import Profile, Book, Asset, Page, Tier, MembershipAudit, Ticket, Rate, ReadingEntry
from .domain import RuleError, profile, capacity, usage, editable, check_quota, available, units

from .profile_data import account_payload, private_response
from . import design_rules, media_codec, book_structure

Image.MAX_IMAGE_PIXELS=24_000_000

def data(request):
    try:
        value=json.loads(request.body or b'{}')
        if not isinstance(value,dict): raise ValueError()
        return value
    except (ValueError,UnicodeError): raise RuleError('请求数据格式不正确')
def limit(request,action,count=30):
    # Nginx overwrites X-Real-IP; direct backend bound to loopback only.
    ip=request.META.get('HTTP_X_REAL_IP',request.META.get('REMOTE_ADDR','local'))
    key=hashlib.sha256((action+ip).encode()).hexdigest()
    with transaction.atomic():
        r,_=Rate.objects.get_or_create(key=key,defaults={'start':timezone.now()})
        if r.start<timezone.now()-timedelta(minutes=5): r.start=timezone.now();r.hits=0
        if r.hits>=count: raise RuleError('操作频繁，请5分钟后再试',429)
        r.hits+=1;r.save()
def api(methods=('GET',),public=False):
    def decorate(fn):
        @csrf_exempt
        @wraps(fn)
        def wrap(request,*a,**kw):
            try:
                if request.method not in methods: return JsonResponse({'error':'请求方法不支持'},status=405)
                auth=request.headers.get('Authorization','')
                if auth:
                    try:
                        payload=signing.loads(auth.removeprefix('Bearer '),salt='ebook-api',max_age=7*86400)
                        request.user=User.objects.get(pk=payload['uid'],is_active=True)
                        if payload['stamp']!=request.user.get_session_auth_hash(): raise ValueError()
                    except (signing.BadSignature,User.DoesNotExist,ValueError,KeyError,TypeError):
                        raise RuleError('登录已失效，请重新登录',401)
                elif request.method not in ('GET','HEAD','OPTIONS'):
                    failure=CsrfViewMiddleware(lambda r:None).process_view(request,lambda r:None,(),{})
                    if failure: raise RuleError('安全校验失败，请刷新页面再试',403)
                if not public and not request.user.is_authenticated: raise RuleError('请先登录',401)
                return fn(request,*a,**kw)
            except RuleError as e: return JsonResponse({'error':e.message},status=e.status)
        return wrap
    return decorate

def staff(request):
    if not request.user.is_superuser: raise RuleError('仅超级管理员可操作',403)

def user_only(request):
    if request.user.is_superuser: raise RuleError('超级管理员不进入个人电子书空间',403)

PROFILE_NOTICE_VERSION='2026-09-18-v1'
def owned(request,pk, *, lock=False):
    try:pk=uuid.UUID(str(pk))
    except (ValueError,TypeError):raise RuleError('电子书标识无效')
    return get_object_or_404(Book.objects.select_for_update() if lock else Book,pk=pk,owner=request.user)
def revision(book,d):
    if d.get('revision')!=book.revision: raise RuleError('另一端已修改此书，请刷新后再编辑，以免覆盖内容',409)
def touch(book):
    book.revision += 1
    book.save(update_fields=['revision', 'title', 'settings', 'updated_at'])
    moderation.cancel(book)

def page_dict(p):
    return dict(id=str(p.id),asset=str(p.asset_id),title=p.title,spread=p.spread,fit=p.fit,focal_x=p.focal_x,focal_y=p.focal_y)
def snapshot(b):
    """Detach every JSON container from the live draft when taking a snapshot.

    JSONField values are mutable dictionaries/lists. Reusing b.settings here
    aliases the draft and published values on the same model instance; a later
    in-place edit followed by save() could otherwise rewrite both versions.
    Copy data only (not the model, querysets, or image files).
    """
    from .backgrounds import pin
    return deepcopy(dict(
        title=b.title,
        settings=b.settings,
        pages=[page_dict(p) for p in b.pages.all()],
        background_pin=pin(b),
    ))
def book_dict(b):
    s=snapshot(b);s.update(id=str(b.id),revision=b.revision,published=bool(b.published),share=str(b.share_key) if b.published else None,updated_at=b.updated_at.isoformat())
    from .backgrounds import resolve
    s['background_render']=resolve(b,s)
    s.update(moderation.owner_fields(b))
    s['editor_build']=design_rules.BUILD
    s['structure_build']=book_structure.BUILD
    return s

def digest(t): return hashlib.sha256(t.encode()).hexdigest()
def ticket(user,purpose,target='/ebook/',seconds=60):
    raw=secrets.token_urlsafe(32) if purpose=='bridge' else secrets.token_hex(4).upper()
    Ticket.objects.filter(expires_at__lt=timezone.now()).delete()
    Ticket.objects.create(digest=digest(raw),user=user,purpose=purpose,target=target,expires_at=timezone.now()+timedelta(seconds=seconds))
    return raw

def redeem(raw,purpose):
    with transaction.atomic():
        t=Ticket.objects.filter(digest=digest(raw),purpose=purpose,expires_at__gt=timezone.now(),user__is_active=True).select_related('user').first()
        if not t: raise RuleError('登录码无效或已过期',400)
        user,target=t.user,t.target;t.delete();return user,target

@ensure_csrf_cookie
def shell(request,key=None): return render(request,'app.html')
def miniapp_workbench(request):
    return (
        request.GET.get('miniapp') == '1'
        or request.session.get('ebook_miniapp_workbench', False)
        or 'miniprogram' in request.headers.get('User-Agent', '').lower()
    )


def miniapp_return(request, *, retry_entry=False):
    target = ''
    if retry_entry and request.GET.get('retry') != '1':
        target = '/pages/web/index?retry=1'
        book = request.GET.get('book') or request.GET.get('edit')
        if book:
            try:
                target += '&book=' + str(uuid.UUID(book))
            except ValueError:
                pass
    response = render(request, 'miniapp_return.html', {'workbench_retry': target})
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'no-referrer'
    return response


@never_cache
@ensure_csrf_cookie
def landing(request):
    from .website_wechat import WEBSITE_ORIGIN, enabled, mobile, phone_browser, start
    if miniapp_workbench(request):
        if request.user.is_authenticated and request.GET.get('login') != '1':
            return redirect('/ebook/studio/?miniapp=1')
        return miniapp_return(request)
    destination='/ebook/console/' if request.user.is_authenticated and request.user.is_superuser else '/ebook/studio/'
    if mobile(request) and request.GET.get('login') != 'miniapp':
        if request.user.is_authenticated:
            return redirect(destination)
        if request.session.get('signed_out') and request.GET.get('login') == '1':
            return redirect('/ebook/')
        if not request.session.get('signed_out'):
            return start(request)
    return render(request, 'landing.html', {
        'destination': destination, 'website_wechat_enabled': enabled(),
        'phone_browser': phone_browser(request), 'website_origin': WEBSITE_ORIGIN,
    })
@ensure_csrf_cookie
def studio(request):
    embedded = miniapp_workbench(request)
    if not request.user.is_authenticated:
        return (miniapp_return(request, retry_entry=request.GET.get('miniapp') == '1')
                if embedded else redirect('/ebook/?login=1'))
    if request.user.is_superuser:return redirect('/ebook/console/')
    return render(request, 'app.html', {'miniapp_workbench': embedded, 'can_share': True})
@ensure_csrf_cookie
def console_page(request):
    if not request.user.is_authenticated:return redirect('/ebook/?login=1')
    if not request.user.is_superuser:return redirect('/ebook/studio/')
    return render(request,'console.html')
def login_page(request): return redirect('/ebook/?login=1')
@api(('POST',))
def signout(request):
    logout(request)
    request.session['signed_out'] = True
    return JsonResponse({'ok':True})
@csrf_exempt
def wechat_login(request):
    if request.method!='POST':return JsonResponse({'error':'method'},status=405)
    try:
        limit(request,'wechat',40)
        d=data(request)
        import os
        appid, secret = settings.WX_APPID, settings.WX_SECRET
        client_appid = d.get('appid')
        dedicated_appid = os.environ.get('EBOOK_MINIAPP_APPID')
        dedicated = bool(dedicated_appid and client_appid == dedicated_appid and dedicated_appid != appid)
        if dedicated:
            appid, secret = dedicated_appid, os.environ.get('EBOOK_MINIAPP_SECRET')
        elif client_appid is not None and client_appid != appid:
            raise RuleError('小程序 AppID 与 E·BOOK 服务器配置不一致', 503)
        if not appid or not secret:
            raise RuleError('管理员尚未配置小程序 AppID 和 AppSecret', 503)
        code=d.get('code')
        if not isinstance(code,str) or not code or len(code)>200:raise RuleError('缺少微信登录code')
        try:
            r=requests.get('https://api.weixin.qq.com/sns/jscode2session',params={'appid':appid,'secret':secret,'js_code':code,'grant_type':'authorization_code'},timeout=10)
            r.raise_for_status();result=r.json()
        except (requests.RequestException,ValueError):raise RuleError('微信登录服务暂不可用',502)
        openid = result.get('openid') if isinstance(result, dict) else None
        if not isinstance(openid, str) or not openid:
            errcode = result.get('errcode') if isinstance(result, dict) else None
            if type(errcode) is int and errcode in (40013, 40125):
                raise RuleError(f'微信小程序凭据配置错误（微信错误码 {errcode}），请联系管理员', 503)
            if type(errcode) is int and errcode in (40029, 40163):
                raise RuleError(f'微信临时登录凭证无效或已使用（微信错误码 {errcode}），请重新登录', 401)
            if type(errcode) is int and errcode == 45011:
                raise RuleError('微信登录请求过于频繁，请稍后再试', 429)
            raise RuleError('微信暂未返回可用的登录身份，请稍后再试', 502)
        raw_openid = openid
        from .phone_login import APP
        if dedicated:
            openid = 'miniapp:' + hashlib.sha256(f'{appid}:{openid}'.encode()).hexdigest()
        if 'phone_ticket' in d:
            from .phone_login import approve
            response = approve(appid,openid,result.get('unionid'),d['phone_ticket'],d.get('action'))
            if appid == APP and d.get('action') == 'approve':
                moderation.remember(raw_openid, result.get('unionid'))
            return response
        with transaction.atomic():
            p=Profile.objects.filter(openid=openid).select_related('user').first()
            if not p:
                user=User.objects.create(username='wx_'+uuid.uuid4().hex[:24],first_name='微信用户');user.set_unusable_password();user.save()
                source=None
                if str(d.get('source','')).isdigit(): source=User.objects.filter(pk=d['source'],is_superuser=True,is_active=True).first()
                p=Profile.objects.create(user=user,openid=openid,source=source,can_create_books=False)
            if not p.user.is_active:raise RuleError('账号已停用',403)
            user = p.user
            if dedicated:
                from .models import MiniappAdminBinding
                binding = MiniappAdminBinding.objects.select_related('administrator').filter(identity=p).first()
                if binding:
                    user = binding.administrator
                    if not user.is_active or not user.is_superuser:
                        raise RuleError('绑定的超级管理员权限已停用', 403)
        if appid == APP and not user.is_superuser:
            moderation.remember(raw_openid, result.get('unionid'))
        tok=signing.dumps({'uid':user.pk,'stamp':user.get_session_auth_hash()},salt='ebook-api')
        return JsonResponse({'token':tok})
    except RuleError as e:return JsonResponse({'error':e.message},status=e.status)
@api()
def me(request):
    return private_response(JsonResponse(account_payload(request.user)))

@api(('POST',))
def profile_consent(request):
    d=data(request)
    if d.get('acknowledged') is not True:raise RuleError('请先确认账户信息说明')
    nickname=d.get('nickname','')
    avatar=d.get('avatar_url','')
    if nickname is None:nickname=''
    if avatar is None:avatar=''
    if not isinstance(nickname,str) or len(nickname)>60:raise RuleError('昵称格式无效')
    if not isinstance(avatar,str) or len(avatar)>500:raise RuleError('头像地址无效')
    nickname=nickname.strip()
    avatar=avatar.strip()
    if avatar and not avatar.startswith(('https://','http://')):avatar=''
    with transaction.atomic():
        p=profile(request.user)
        changed=False
        if nickname and (not request.user.first_name or request.user.first_name == '微信用户'):
            if request.user.first_name != nickname:
                request.user.first_name=nickname;request.user.save(update_fields=['first_name']);changed=True
        if avatar and not p.avatar.name and not p.avatar_url:
            p.avatar_url=avatar;changed=True
        if changed:p.revision+=1;p.updated_at=timezone.now()
        p.profile_confirmed_at=timezone.now();p.profile_notice_version=PROFILE_NOTICE_VERSION
        p.save(update_fields=['avatar_url','profile_confirmed_at','profile_notice_version','revision','updated_at'])
    return JsonResponse({'ok':True,'name':request.user.first_name or '微信用户','avatar_url':p.avatar_url})
@api(('POST',))
def bridge_create(request):
    d=data(request);target='/ebook/console/' if request.user.is_superuser else '/ebook/studio/'
    if d.get('book'):
        user_only(request);b=owned(request,d['book']);editable(request.user);target='/ebook/studio/?edit='+str(b.id)
    if d.get('client') == 'miniapp' and request.headers.get('Authorization', '').startswith('Bearer '):
        miniapp_sections = {'backgrounds': '/ebook/backgrounds/', 'profile': '/ebook/profile/'}
        if not d.get('book') and isinstance(d.get('section'), str):
            target = miniapp_sections.get(d['section'], target)
        target += ('&' if '?' in target else '?') + 'miniapp=1'
    return JsonResponse({'url':settings.PUBLIC_ORIGIN+'/ebook/bridge/?ticket='+ticket(request.user,'bridge',target)})
def bridge_redirect(target):
    response = redirect(target)
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'no-referrer'
    return response


@require_GET
def bridge(request):
    raw = request.GET.get('ticket', '')
    try:
        user, target = redeem(raw, 'bridge')
    except RuleError:
        receipt = request.session.get('ebook_miniapp_receipt', {})
        if (request.user.is_authenticated and receipt.get('uid') == request.user.pk
                and receipt.get('expires', 0) > timezone.now().timestamp()
                and secrets.compare_digest(receipt.get('digest', ''), digest(raw))):
            return bridge_redirect(receipt['target'])
        if miniapp_workbench(request):
            return miniapp_return(request, retry_entry=request.GET.get('miniapp') == '1')
        return HttpResponse('入口已过期，请返回小程序重新打开。', status=403)

    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    if target.endswith(('?miniapp=1', '&miniapp=1')):
        if request.GET.get('retry') == '1':
            target += '&retry=1'
        request.session['ebook_miniapp_workbench'] = True
        request.session['ebook_miniapp_receipt'] = {
            'uid': user.pk, 'digest': digest(raw), 'target': target,
            'expires': (timezone.now() + timedelta(seconds=60)).timestamp(),
        }
    else:
        request.session.pop('ebook_miniapp_workbench', None)
        request.session.pop('ebook_miniapp_receipt', None)
    return bridge_redirect(target)


@api(('POST',))
def desktop_code(request):
    limit(request,'desktop-code',20)
    return JsonResponse({'code':ticket(request.user,'desktop',seconds=180),'expires_seconds':180})
@api(('GET','POST'))
def books(request):
    user_only(request)
    if request.method=='GET':
        result=[]
        for b in Book.objects.filter(owner=request.user).prefetch_related('pages').order_by('-updated_at'):
            row=book_dict(b)
            row['owned'] = True
            if row['pages']:
                aid=row['pages'][0]['asset'];sig=signing.dumps({'asset':aid,'uid':request.user.id},salt='ebook-cover')
                row['cover']=settings.PUBLIC_ORIGIN+f'/ebook/image/{aid}/?thumb=1&cover={sig}'
            result.append(row)
        entries = (
            ReadingEntry.objects.filter(
                reader=request.user, book__published__isnull=False, share_key=F('book__share_key'),
            ).exclude(book__owner=request.user)
            .select_related('book__owner').order_by('-last_read_at')
        )
        for entry in entries:
            book = entry.book
            if not available(book.owner):
                continue
            published = book.published
            pages = published['pages']
            cover = f"/ebook/image/{pages[0]['asset']}/?thumb=1&share={entry.share_key}" if pages else ''
            result.append({
                'id': str(book.pk), 'owned': False, 'title': published['title'],
                'pages': [{'spread': page['spread']} for page in pages],
                'published': True, 'share': str(entry.share_key), 'cover': cover,
                'updated_at': entry.last_read_at.isoformat(), **moderation.public_fields(book),
            })
        result.sort(key=lambda row: row['updated_at'], reverse=True)
        return private_response(JsonResponse({'books':result}))
    d=data(request)
    with transaction.atomic():
        editable(request.user);p=profile(request.user)
        if not p.trial_started:p.trial_started=timezone.now();p.save(update_fields=['trial_started'])
        title=str(d.get('title','未命名电子书')).strip()[:100] or '未命名电子书'
        b=Book.objects.create(owner=request.user,title=title,settings=design_rules.settings({'theme':'ivory','effect':'slide','ratio':'3:4'}))
        check_quota(request.user)
    return JsonResponse(book_dict(b),status=201)
@api(('GET','PUT','DELETE'))
def book_detail(request,pk):
    user_only(request)
    if request.method=='GET':return JsonResponse(book_dict(owned(request,pk)))
    with transaction.atomic():
        b=owned(request,pk,lock=True);d=data(request);revision(b,d)
        if request.method=='DELETE':
            # Frozen accounts may delete to reduce quota, but trial is never reset.
            b.delete();return JsonResponse({'ok':True})
        editable(request.user)
        title=d.get('title',b.title)
        if not isinstance(title,str) or not title.strip() or len(title)>100:raise RuleError('书名需要1—100个字符')
        s=d.get('settings',b.settings)
        if isinstance(s,dict) and 'description' not in s and 'description' in b.settings:
            s = dict(s, description=b.settings['description'])
        try:s=design_rules.settings(s)
        except ValueError as exc:raise RuleError(str(exc))
        from .backgrounds import validate
        validate(request.user,s['background'],(b.settings or {}).get('background'))
        b.title=title;b.settings=s
        rows=d.get('pages',[]);old={str(p.id):p for p in b.pages.all()}
        if not isinstance(rows,list) or len(rows)!=len(old) or {r.get('id') for r in rows if isinstance(r,dict) and isinstance(r.get('id'),str)}!=set(old):raise RuleError('页面清单已变化，请刷新')
        for index,row in enumerate(rows):
            pg=old[row['id']]
            if type(row.get('spread')) is not bool or row.get('fit') not in ['cover','contain']:raise RuleError('页面设置无效')
            pg.title=str(row.get('title',''))[:100];pg.position=index;pg.spread=row['spread'];pg.fit=row['fit']
            for field in ['focal_x','focal_y']:
                value=row.get(field,50)
                if type(value) is not int or not 0<=value<=100:raise RuleError('裁切位置必须为0—100')
                setattr(pg,field,value)
            pg.save()
        check_quota(request.user);touch(b)
    return JsonResponse(book_dict(b))
@api(('POST',))
def upload(request,pk):
    user_only(request)
    initial=owned(request,pk);editable(request.user)
    try:initial_revision=int(request.POST.get('revision','0'))
    except (TypeError,ValueError):raise RuleError('版本无效')
    revision(initial,{'revision':initial_revision})
    limit(request,'book-upload',200)
    f=request.FILES.get('file')
    if not f:
        raise RuleError('请选择图片、PDF、PPT、PPTX 或 ZIP')
    # Published pages already charged against quota may exceed the current draft.
    draft = sum(2 if page.spread else 1 for page in initial.pages.all())
    remaining = capacity(request.user)['pages'] - usage(request.user)['pages'] + units(initial) - draft
    filename = request.POST.get('filename') or f.name
    files = []
    with TemporaryDirectory(prefix='ebook-import-') as tmp:
        prepared, ratio = page_import.prepare(f, filename, Path(tmp), remaining)
        try:
            with transaction.atomic():
                User.objects.select_for_update().get(pk=request.user.pk)
                editable(request.user)
                b = get_object_or_404(Book.objects.select_for_update(), pk=pk, owner=request.user)
                revision(b, {'revision': initial_revision})
                position = max(b.pages.values_list('position', flat=True), default=-1) + 1
                if ratio and not position and b.revision == 1:
                    b.settings['ratio'] = design_rules.ratio(ratio)
                for offset, images in enumerate(prepared):
                    asset = Asset(book=b, size=sum(path.stat().st_size for path in images.values()))
                    for field, path in images.items():
                        stored = getattr(asset, field)
                        stored.save(f'{asset.id}.webp', ContentFile(path.read_bytes()), save=False)
                        files.append(stored)
                    # Legacy readers of original resolve to the same compressed object.
                    asset.original = asset.image.name
                    asset.save()
                    Page.objects.create(book=b, asset=asset, position=position + offset, title='', fit='contain')
                check_quota(request.user)
                touch(b)
        except Exception:
            for stored in files:
                stored.storage.delete(stored.name)
            raise
    return JsonResponse(book_dict(b),status=201)
@api(('DELETE',))
def delete_page(request,pk,page_id):
    user_only(request)
    with transaction.atomic():
        editable(request.user);b=owned(request,pk,lock=True);revision(b,data(request))
        get_object_or_404(Page,pk=page_id,book=b).delete();touch(b)
    return JsonResponse(book_dict(b))


@api()
def review_identity(request):
    user_only(request)
    editable(request.user)
    ready = bool(moderation.identity_for(request.user))
    image = ''
    hint = '' if ready else moderation.binding_hint(request.user)
    if not hint and not ready and request.GET.get('status') != '1':
        limit(request, 'security-identity', 30)
        try:
            image = wechat_security.mini_code()
        except wechat_security.SecurityError:
            pass  # Manually opening JSEBook with the same WeChat account also works.
    return private_response(JsonResponse({'ready': ready, 'image': image, 'binding_hint': hint}))


@api(('POST','DELETE'))
def publish(request,pk):
    from .models import HeldPublication
    user_only(request)
    d = data(request)
    if request.method == 'POST':
        initial = owned(request, pk)
        revision(initial, d)
        editable(request.user)
        if 'wx_code' in d:
            limit(request, 'publication-code', 60)
            moderation.verify_code(request.user, d['wx_code'])
    with transaction.atomic():
        b = owned(request, pk, lock=True)
        revision(b, d)
        if request.method == 'DELETE':
            b.published = None
            b.share_key = uuid.uuid4()
            b.save(update_fields=['published', 'share_key'])
            HeldPublication.objects.filter(book=b).delete()
            touch(b)
        else:
            editable(request.user)
            check_quota(request.user)
            if b.reviews.filter(revision=b.revision, status='pending').exists():
                return JsonResponse(book_dict(b))
            held = d.get('review_held') is True
            if held:
                version = HeldPublication.objects.filter(book=b).first()
                if not version:
                    raise RuleError('没有需要补审的原发布版。', 409)
                payload = version.snapshot
            else:
                if not b.pages.exists():
                    raise RuleError('请先上传至少一张图片')
                try:
                    book_structure.validate_publish(b.settings, b.pages.count(), d.get('formation_confirmed'))
                except ValueError as exc:
                    raise RuleError(str(exc))
                payload = snapshot(b)
            raw = moderation.identity_for(request.user)
            if not raw:
                return JsonResponse({'error': '请用同一微信进入 JSEBook 小程序，登录后重新提交。',
                                     'code': 'wechat_review_login'}, status=409)
            touch(b)
            moderation.enqueue(b, payload, raw, held)
    return JsonResponse(book_dict(b))


def published_book(key):
    book = Book.objects.filter(share_key=key, published__isnull=False).select_related('owner').first()
    if book is None:
        raise RuleError('该画册已撤销分享或取消发布', 404)
    if not available(book.owner):
        raise RuleError('该电子书暂不可访问，请联系作者', 403)
    return book

@api(public=True)
def read_book(request,key):
    book = published_book(key)
    if request.user.is_authenticated and not request.user.is_superuser and request.user.pk != book.owner_id:
        ReadingEntry.objects.update_or_create(
            reader=request.user, book=book, defaults={'share_key': key},
        )
    from .backgrounds import resolve
    out = dict(book.published, can_share=request.user.is_authenticated)
    out['background_render'] = resolve(book, book.published, 'shared')
    response = JsonResponse(out)
    response['Cache-Control'] = 'private, no-store'
    return response

@api(('POST',))
def forward_book(request, key):
    book = published_book(key)
    response = JsonResponse({'url': f'/ebook/read/{book.share_key}/'})
    response['Cache-Control'] = 'private, no-store'
    return response

@require_GET
def image_file(request,pk):
    a=get_object_or_404(Asset,pk=pk);b=a.book;thumb=request.GET.get('thumb')=='1';allowed=False
    if request.user.is_authenticated and request.user.id==b.owner_id:allowed=thumb or available(b.owner)
    if thumb and request.GET.get('cover'):
        try:
            d=signing.loads(request.GET['cover'],salt='ebook-cover',max_age=600)
            allowed=allowed or (d.get('asset')==str(a.id) and d.get('uid')==b.owner_id)
        except signing.BadSignature:pass
    if request.GET.get('share')==str(b.share_key) and b.published and available(b.owner):
        allowed=allowed or any(p['asset']==str(a.id) for p in b.published['pages'])
    if not allowed:return HttpResponse('无权访问或已冻结',status=403)
    field=a.thumb if thumb else a.image
    res=media_response(request,field)
    res['Cache-Control']='private, no-store';return res
def media_response(request,field):
    if request.GET.get('compat')=='1':
        # Compatibility derivative is generated in memory, never an original stored on disk.
        with field.open('rb') as f:
            im=Image.open(f);im.load();out=io.BytesIO()
            if 'A' in im.getbands():im.save(out,'PNG');mime='image/png'
            else:im.convert('RGB').save(out,'JPEG',quality=90);mime='image/jpeg'
        out.seek(0);return FileResponse(out,content_type=mime)
    return FileResponse(field.open('rb'),content_type=media_codec.mime(field))

@api()
def tiers(request):
    staff(request);return JsonResponse({'tiers':list(Tier.objects.values('code','name','max_books','max_pages','storage_mb'))})
@api()
def users(request):
    staff(request);q=request.GET.get('q','')[:100]
    qs=User.objects.filter(is_superuser=False).order_by('-id')
    if q:
        from django.db.models import Q
        qs=qs.filter(Q(username__icontains=q)|Q(first_name__icontains=q)|(Q(id=int(q)) if q.isdigit() else Q(pk__isnull=True)))
    return JsonResponse({'users':[{'id':u.id,'name':u.first_name or u.username,'capacity':capacity(u),'usage':usage(u)} for u in qs[:100]]})
@api(('PUT',))
def membership(request,uid):
    staff(request);d=data(request);code=d.get('tier');days=d.get('days')
    if code not in ['B','S','P','E','U'] or type(days) is not int or not 1<=days<=3650:raise RuleError('请选择五级权限之一，有效期1—3650天')
    with transaction.atomic():
        u=get_object_or_404(User,pk=uid,is_superuser=False);p=profile(u);before=capacity(u)
        p.tier=get_object_or_404(Tier,pk=code);p.expires_at=timezone.now()+timedelta(days=days);p.save()
        after=capacity(u);MembershipAudit.objects.create(actor=request.user,target=u,before=before,after=after)
    return JsonResponse({'ok':True,'capacity':after})
@require_GET
def health(request): return JsonResponse({'service':'EBookPlatform','version':'0.5.0','editor_build':design_rules.BUILD,'structure_build':book_structure.BUILD,'ok':True})
