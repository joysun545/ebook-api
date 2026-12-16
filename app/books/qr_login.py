import base64,hashlib,secrets
from datetime import timedelta
import requests
from django.conf import settings
from django.contrib.auth import login
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from .models import LoginChallenge,WechatCredential
from .views import api,data,limit
from .domain import RuleError
from . import pldp_bridge

def token():
    if not settings.WX_APPID or not settings.WX_SECRET:
        raise RuleError('微信登录尚未配置，请联系平台超级管理员',503)
    cached=WechatCredential.objects.filter(appid=settings.WX_APPID,expires_at__gt=timezone.now()).first()
    if cached:return cached.token
    # Serialize refresh across gunicorn threads. Credentials never leave the server.
    with transaction.atomic():
        cached=WechatCredential.objects.filter(appid=settings.WX_APPID,expires_at__gt=timezone.now()).first()
        if cached:return cached.token
        try:
            r=requests.get('https://api.weixin.qq.com/cgi-bin/token',params={'grant_type':'client_credential','appid':settings.WX_APPID,'secret':settings.WX_SECRET},timeout=10)
            r.raise_for_status();j=r.json()
        except (requests.RequestException,ValueError):raise RuleError('微信服务暂时不可用，请稍后重试',502)
        if not j.get('access_token'):raise RuleError(f"微信接口配置异常（代码 {j.get('errcode','unknown')}），请超级管理员检查AppID、AppSecret与接口IP白名单",503)
        WechatCredential.objects.update_or_create(appid=settings.WX_APPID,defaults={'token':j['access_token'],'expires_at':timezone.now()+timedelta(seconds=max(60,int(j.get('expires_in',7200))-300))})
        return j['access_token']

def make_code(scene):
    env=settings.CFG.get('WX_ENV_VERSION','release')
    if env not in ['release','trial','develop']:raise RuleError('小程序版本配置无效',503)
    for attempt in range(2):
        try:
            r=requests.post('https://api.weixin.qq.com/wxa/getwxacodeunlimit',params={'access_token':token()},json={'scene':scene,'page':'pages/confirm/index','check_path':False,'env_version':env,'width':430},timeout=15)
            r.raise_for_status()
        except requests.RequestException:raise RuleError('登录二维码生成失败，请稍后重试',502)
        if r.content.startswith(b'\x89PNG\r\n\x1a\n') or r.content.startswith(b'\xff\xd8'):
            mime='image/png' if r.content.startswith(b'\x89PNG') else 'image/jpeg'
            return 'data:'+mime+';base64,'+base64.b64encode(r.content).decode()
        try:err=r.json().get('errcode','unknown')
        except ValueError:err='unknown'
        if attempt==0 and err in [40001,40014,42001]:
            WechatCredential.objects.filter(appid=settings.WX_APPID).delete();continue
        raise RuleError(f'微信二维码暂不可用（代码 {err}），请超级管理员检查小程序配置与版本',503)

def browser_owner(request):
    nonce=request.session.get('qr_browser')
    if not nonce:raise RuleError('登录窗口已失效，请重新打开',403)
    return hashlib.sha256(nonce.encode()).hexdigest()
def own_challenge(request,pk):
    return get_object_or_404(LoginChallenge,pk=pk,browser_hash=browser_owner(request))
def status(c):return 'expired' if c.expires_at<=timezone.now() else c.state

def destination(user):return '/ebook/console/' if user.is_superuser else '/ebook/studio/'

@api(('POST',),public=True)
def start(request):
    limit(request,'qr-start',20)
    if request.headers.get('Authorization'):raise RuleError('请在电脑浏览器打开登录窗口',400)
    scene = secrets.token_hex(16)
    bridge = None
    if pldp_bridge.enabled():
        mobile = request.GET.get("mode") == "mobile"
        bridge = pldp_bridge.call("start", {"mobile": mobile})
        display = pldp_bridge.display_fields(bridge, mobile)
        request.session[pldp_bridge.SESSION_KEY] = {"id": scene, "handle": bridge["handle"]}
    else:
        display = {"image": make_code(scene)}
    nonce=request.session.get('qr_browser') or secrets.token_urlsafe(32)
    request.session['qr_browser']=nonce
    LoginChallenge.objects.filter(expires_at__lt=timezone.now()-timedelta(days=1)).delete()
    c=LoginChallenge.objects.create(state="bridge" if bridge else "pending", id=scene,browser_hash=hashlib.sha256(nonce.encode()).hexdigest(),expires_at=timezone.now()+timedelta(minutes=3))
    response=JsonResponse({'id':c.id,**display,'expires_at':c.expires_at.isoformat(),'code':scene[:4].upper()})
    response['Cache-Control']='no-store';return response
@api(public=True)
def poll(request,pk):
    c=own_challenge(request,pk)
    state = status(c)
    bridge = request.session.get(pldp_bridge.SESSION_KEY, {})
    if bridge.get("id") == pk and state == "bridge":
        state = pldp_bridge.call("redeem", {"handle": bridge["handle"], "peek": True})["state"]
    r=JsonResponse({'state':state});r['Cache-Control']='no-store';return r
@api(('POST',),public=True)
def consume(request,pk):
    with transaction.atomic():
        c=own_challenge(request,pk)
        bridge = request.session.get(pldp_bridge.SESSION_KEY, {})
        if bridge.get("id") == pk and status(c) == "bridge":
            identity = pldp_bridge.call("redeem", {"handle": bridge["handle"]})
            if identity["state"] != "approved":
                raise RuleError("登录未确认或已失效", 409)
            openid = pldp_bridge.verified_openid(identity)
            user = pldp_bridge.account_for(openid)
            request.session.pop(pldp_bridge.SESSION_KEY, None)
        elif status(c) == "approved" and c.user and c.user.is_active:
            user = c.user
        else:
            raise RuleError("登录未确认或已失效", 409)
        c.state = "consumed"
        c.save(update_fields=["state"])
        login(request,user,backend='django.contrib.auth.backends.ModelBackend')
        return JsonResponse({'redirect':destination(user)})
@api(('POST',),public=True)
def cancel(request,pk):
    with transaction.atomic():
        c=own_challenge(request,pk)
        if c.state!='consumed':c.state='cancelled';c.save(update_fields=['state'])
    return JsonResponse({'ok':True})
@api()
def inspect(request,pk):
    c=get_object_or_404(LoginChallenge,pk=pk)
    if status(c)!='pending':raise RuleError('该二维码已失效，请在电脑重新获取',409)
    return JsonResponse({'code':c.id[:4].upper(),'created_at':c.created_at.isoformat(),'account':request.user.first_name or f'用户 #{request.user.id}'})
@api(('POST',))
def confirm(request,pk):
    if not request.headers.get('Authorization') or not hasattr(request.user,'profile') or not request.user.profile.openid:
        raise RuleError('请在微信小程序中确认登录',403)
    with transaction.atomic():
        c=get_object_or_404(LoginChallenge,pk=pk)
        if status(c)!='pending':raise RuleError('该二维码已失效，请在电脑重新获取',409)
        action=data(request).get('action')
        if action not in ['approve','deny']:raise RuleError('操作无效')
        c.state='approved' if action=='approve' else 'cancelled';c.user=request.user;c.save(update_fields=['state','user'])
    return JsonResponse({'ok':True})
