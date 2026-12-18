from datetime import timedelta
from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone
from .models import Profile
class RuleError(Exception):
    def __init__(self,message,status=400): self.message=message;self.status=status

def profile(user): return Profile.objects.get_or_create(user=user)[0]


def _wechat_accounts(user):
    """Read the current binding, including website-only WeChat accounts."""
    if not user.is_authenticated or not user.is_active or user.is_superuser:
        return User.objects.none()
    return User.objects.filter(
        (Q(profile__openid__isnull=False) & ~Q(profile__openid='')) | Q(websitewechatidentity__isnull=False),
        pk=user.pk, is_active=True, is_superuser=False,
    )


def can_apply(user):
    return _wechat_accounts(user).exists()


def can_create(user):
    # Historical profiles may have the flag by default. A tier or this flag
    # alone cannot stand in for the administrator's recorded decision.
    return _wechat_accounts(user).filter(
        profile__can_create_books=True, creatorapplication__status='approved',
        creatorapplication__reviewed_at__isnull=False,
        creatorapplication__reviewed_by__isnull=False,
    ).exists()


def capacity(user):
    p=profile(user)
    if p.tier_id:
        active=bool(p.expires_at and p.expires_at>timezone.now())
        return {'code':p.tier_id,'books':p.tier.max_books,'pages':p.tier.max_pages,'storage_mb':p.tier.storage_mb,'active':active,'expires_at':p.expires_at.isoformat() if p.expires_at else None}
    end=p.trial_started+timedelta(hours=24) if p.trial_started else None
    return {'code':'trial','books':1,'pages':50,'storage_mb':300,'active':not end or end>timezone.now(),'expires_at':end.isoformat() if end else None}
def units(book):
    draft=sum(2 if p.spread else 1 for p in book.pages.all())
    published=sum(2 if p['spread'] else 1 for p in (book.published or {}).get('pages',[]))
    held=getattr(book,'held',None)
    quarantined=sum(2 if p['spread'] else 1 for p in held.snapshot.get('pages',[])) if held else 0
    return max(draft,published,quarantined)
def usage(user):
    from .models import Book,Asset,BackgroundAsset
    from django.db.models import Sum
    books=list(Book.objects.filter(owner=user).select_related('held').prefetch_related('pages'))
    return {'books':len(books),'pages':sum(units(b) for b in books),'bytes':(Asset.objects.filter(book__owner=user).aggregate(s=Sum('size'))['s'] or 0)+(BackgroundAsset.objects.filter(owner=user).aggregate(s=Sum('size'))['s'] or 0)}
def available(user):
    c=capacity(user);u=usage(user)
    return user.is_active and c['active'] and u['books']<=c['books'] and u['pages']<=c['pages']
def editable(user):
    if not can_create(user):
        raise RuleError('请先申请创作权限',403)
    if not capacity(user)['active']: raise RuleError('使用期限已到，请联系超级管理员开通或续期权限',403)
def check_quota(user):
    c=capacity(user);u=usage(user)
    if u['books']>c['books'] or u['pages']>c['pages']: raise RuleError('超过当前权限等级的书籍数或总页数上限，请先删减或联系超级管理员升级',403)
    if u['bytes']>c['storage_mb']*1024*1024: raise RuleError('素材存储容量已满',403)
