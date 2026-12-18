"""ER1 private/public backgrounds, with immutable file versions and book-specific grants."""
from urllib.parse import urlencode
from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.views.decorators.csrf import ensure_csrf_cookie
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, JsonResponse, HttpResponse
from django.shortcuts import get_object_or_404, render, redirect
from .models import BackgroundAsset, Book, PlatformAudit
from .domain import RuleError, available, can_create, editable, check_quota
from .design_rules import STYLES, PALETTES, page_colors
from . import media_codec

SALT='ebook-background-er1'


def permitted(user, asset):
    return asset.owner_id is None or (asset.owner_id==user.id and can_create(user))


def validate(user, recipe, old=None):
    if recipe.get('mode')=='none':return
    asset=BackgroundAsset.objects.filter(pk=recipe['asset']).first()
    if not asset or not permitted(user,asset):raise RuleError('背景不存在或不是你的素材',403)
    if not asset.active and (old or {}).get('asset')!=str(asset.id):raise RuleError('此背景已下架，请选择其他背景',409)


def url(asset,part='image',user=None,book=None,share=None):
    query={'part':part}
    if asset.owner_id is not None:
        if share:query['share']=str(share)
        elif user:
            payload={'asset':str(asset.id),'uid':user.id,'stamp':user.get_session_auth_hash()}
            if book:payload['book']=str(book.id)
            query['grant']=signing.dumps(payload,salt=SALT,compress=True)
    return settings.PUBLIC_ORIGIN+'/ebook/background/'+str(asset.id)+'/?'+urlencode(query)


def row(asset,user):
    return {'id':str(asset.id),'name':asset.name,'style':asset.style,'palette':asset.palette,
            'family':asset.family,'color':asset.color,'tintable':bool(asset.texture),'active':asset.active,
            'scope':'system' if asset.owner_id is None else 'personal',
            'texture_url':url(asset,'texture',user=user) if asset.texture else '', 'image_url':url(asset,user=user),'thumb_url':url(asset,'thumb',user=user),
            'can_manage':(asset.owner_id==user.id or (asset.owner_id is None and user.is_superuser))}


def pin(book):
    recipe=(book.settings or {}).get('background') or {'mode':'none'}
    if recipe.get('mode')=='none':return None
    asset=BackgroundAsset.objects.filter(pk=recipe.get('asset')).first()
    if not asset:return None
    return {'asset':str(asset.id),'name':asset.name,'color':asset.color,'tintable':bool(asset.texture),'family':asset.family}


def resolve(book,source,mode='owner',user=None):
    recipe=(source.get('settings') or {}).get('background') or {'mode':'none'}
    if recipe.get('mode')=='none':return {'mode':'none'}
    frozen=source.get('background_pin') or {}
    asset=BackgroundAsset.objects.filter(pk=recipe.get('asset')).first()
    if not asset:return {'mode':'none','warning':'背景文件不存在'}
    base=frozen.get('color',asset.color)
    colors=page_colors(recipe,source.get('pages',[]),base)
    args={'book':book, 'user':user or book.owner} if mode=='owner' else {'share':book.share_key}
    return {**recipe,'name':asset.name if mode=='owner' else frozen.get('name', ''),'base_color':base, 'tintable':bool(asset.texture),
            'image_url':url(asset,**args), 'texture_url':url(asset,'texture',**args) if asset.texture else '',
            'colors':colors, 'mode':recipe['mode']}


def source_uses(source,asset_id):
    return str((((source or {}).get('settings') or {}).get('background') or {}).get('asset',''))==str(asset_id)


def image(request,pk):
    if request.method!='GET':return HttpResponse(status=405)
    asset=get_object_or_404(BackgroundAsset,pk=pk)
    allowed=asset.owner_id is None
    if asset.owner_id:
        if request.user.id==asset.owner_id and can_create(request.user):allowed=True
        grant=request.GET.get('grant','')
        if grant and len(grant)<2048:
            try:
                d=signing.loads(grant,salt=SALT,max_age=600)
                u=asset.owner
                if isinstance(d,dict) and d.get('asset')==str(pk) and d.get('uid')==u.pk and u.is_active and d.get('stamp')==u.get_session_auth_hash():
                    if d.get('book'):
                        b=Book.objects.filter(pk=d['book'],owner=u).first()
                        allowed=bool(b and source_uses({'settings':b.settings},pk) and available(u))
                    else:allowed=can_create(u)  # Library preview grants expire on permission revocation.
            except (signing.BadSignature,ValidationError,ValueError,TypeError):pass
        share=request.GET.get('share','')
        if share:
            try:b=Book.objects.filter(share_key=share,published__isnull=False).select_related('owner').first()
            except (ValidationError,ValueError,TypeError):b=None
            if b and b.owner_id==asset.owner_id and available(b.owner) and source_uses(b.published,pk):allowed=True
    if not allowed:return HttpResponse('背景没有访问权限',status=403)
    part=request.GET.get('part','image')
    if part not in ('image','thumb','texture'):return HttpResponse(status=400)
    field=getattr(asset,part)
    if not field.name:return HttpResponse(status=404)
    try:res=FileResponse(field.open('rb'),content_type=media_codec.mime(field))
    except (OSError,ValueError):return HttpResponse('背景文件缺失',status=404)
    res['Cache-Control']='public, max-age=3600' if asset.owner_id is None else 'private, no-store'
    res['X-Content-Type-Options']='nosniff';res['Referrer-Policy']='no-referrer'
    return res


def _list(request):
    from .views import data,limit
    if request.method=='GET':
        access=Q(owner=None)
        if can_create(request.user):
            access |= Q(owner=request.user)
        qs=BackgroundAsset.objects.filter(access)
        if request.GET.get('archived')!='1':qs=qs.filter(active=True)
        for name,choices in [('style',dict(STYLES)),('palette',dict((k,n) for k,n,c in PALETTES))]:
            v=request.GET.get(name,'')
            if v:
                if v not in choices:raise RuleError('背景筛选条件无效')
                qs=qs.filter(**{name:v})
        scope=request.GET.get('scope')
        if scope=='personal':qs=qs.filter(owner=request.user)
        if scope=='system':qs=qs.filter(owner=None)
        try:offset=max(0,int(request.GET.get('offset','0')))
        except ValueError:raise RuleError('分页参数无效')
        total=qs.count();items=list(qs[offset:offset+60])
        return JsonResponse({'items':[row(a,request.user) for a in items], 'total':total,
            'next':offset+60 if offset+60<total else None,'styles':[{'code':k,'name':n} for k,n in STYLES],
            'palettes':[{'code':k,'name':n,'color':c} for k,n,c in PALETTES]})
    scope=request.POST.get('scope','personal')
    if scope not in ('personal','system'):raise RuleError('背景范围无效')
    if scope=='system' and not request.user.is_superuser:raise RuleError('仅超级管理员可维护公共背景',403)
    if scope=='personal' and request.user.is_superuser:raise RuleError('超级管理员请上传到公共素材库',403)
    if scope=='personal':editable(request.user)
    style=request.POST.get('style','paper');palette=request.POST.get('palette','ivory')
    if style not in dict(STYLES) or palette not in {p[0] for p in PALETTES}:raise RuleError('请选择有效风格和色系')
    name=request.POST.get('name','自定义背景').strip()
    if not name or len(name)>100:raise RuleError('素材名称须为1至100字')
    limit(request,'background-upload',120)
    f=request.FILES.get('file')
    if not f or f.size>media_codec.MAX_BYTES:raise RuleError('背景图片不得超过15MB')
    try:encoded=media_codec.encode(f.read(), page=True)
    except ValueError as e:raise RuleError(str(e))
    replacement=request.POST.get('replace')
    if replacement:
        import uuid
        try: replacement=uuid.UUID(replacement)
        except (ValueError,TypeError,AttributeError):raise RuleError('待替换的背景标识无效')
    files=[]
    try:
        with transaction.atomic():
            a=BackgroundAsset(owner=None if scope=='system' else request.user,name=name,style=style,palette=palette,
                color=next(c for k,n,c in PALETTES if k==palette),size=len(encoded['image'])+len(encoded['thumb']))
            for field,content in [('image',encoded['image']),('thumb',encoded['thumb'])]:
                ff=getattr(a,field);ff.save(str(a.id)+'.webp',ContentFile(content),save=False);files.append(ff)
            a.save()
            if scope=='personal':check_quota(request.user)
            if replacement:
                old=get_object_or_404(BackgroundAsset,pk=replacement)
                if old.owner_id!=a.owner_id:raise RuleError('不能替换其他范围的素材',403)
                if old.owner_id!=request.user.id and not request.user.is_superuser:raise RuleError('不能替换他人素材',403)
                old.active=False;old.save(update_fields=['active'])
            PlatformAudit.objects.create(actor=request.user,action='background_add',target=str(a.id),after={'scope':scope,'style':style,'palette':palette})
    except Exception:
        for ff in files:ff.storage.delete(ff.name)
        raise
    return JsonResponse(row(a,request.user),status=201)


def _detail(request,pk):
    from .views import data
    a=get_object_or_404(BackgroundAsset,pk=pk)
    if a.owner_id!=request.user.id and not(a.owner_id is None and request.user.is_superuser):raise RuleError('不能管理此背景',403)
    if a.owner_id is not None:
        editable(request.user)
    before={'active':a.active,'name':a.name}
    if request.method=='DELETE' and data(request).get('purge') is True:
        with transaction.atomic():
            a=BackgroundAsset.objects.select_for_update().get(pk=pk)
            if a.active:raise RuleError('请先下架素材，再清理不再使用的图片',409)
            if a.family:raise RuleError('预置纹理可下架或替换，保留版本记录，不作永久清理',409)
            refs=Book.objects.filter(
                Q(settings__background__asset=str(a.id)) |
                Q(published__settings__background__asset=str(a.id)) |
                Q(held__snapshot__settings__background__asset=str(a.id)) |
                Q(reviews__status='pending', reviews__snapshot__settings__background__asset=str(a.id))
            )
            if refs.exists():raise RuleError('该背景仍被草稿、审核中或发布版本使用，不能删除',409)
            files=[(ff.storage,ff.name) for ff in (a.image,a.thumb,a.texture) if ff.name]
            ident=str(a.id);a.delete()
            def remove_files():
                import logging
                for storage,name in files:
                    try:storage.delete(name)
                    except OSError:logging.getLogger(__name__).warning('Unreferenced background cleanup failed')
            transaction.on_commit(remove_files)
            PlatformAudit.objects.create(actor=request.user,action='background_purge',target=ident,before=before)
        return JsonResponse({'ok':True,'message':'未被使用的背景已清理'})
    if request.method=='DELETE':a.active=False
    else:
        d=data(request)
        if set(d)-{'name','active'}:raise RuleError('图片和色系不可原地覆盖；请使用替换生成新版本')
        if 'name' in d:
            if not isinstance(d['name'],str) or not 1<=len(d['name'].strip())<=100:raise RuleError('名称须为1至100字')
            a.name=d['name'].strip()
        if 'active' in d:
            if type(d['active']) is not bool:raise RuleError('上架状态无效')
            a.active=d['active']
    with transaction.atomic():
        a.save(update_fields=['active','name'])
        PlatformAudit.objects.create(actor=request.user,action='background_status',target=str(a.id),before=before,after={'active':a.active,'name':a.name})
    return JsonResponse({'ok':True,'item':row(a,request.user),'message':'仅改变可选状态；已使用的书籍和发布版本不受影响'})


@ensure_csrf_cookie
def library_page(request):
    if not request.user.is_authenticated:return redirect('/ebook/?login=1')
    if not request.user.is_superuser and not can_create(request.user):
        return redirect('/ebook/studio/')
    return render(request,'backgrounds.html')

# Delay imports until views is loaded; views invokes background helpers lazily.
from .views import api
library=api(('GET','POST'))(_list)
detail=api(('PUT','DELETE'))(_detail)
