from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from .views import api, data, staff
from .domain import capacity, usage, profile, RuleError
from .models import Book, Tier, PlatformAudit, MembershipAudit, Profile


from .profile_data import details_dict, private_response


def platform_users():
    # Platform roles are deliberately binary: super administrators and users.
    return User.objects.filter(is_superuser=False)


@api()
def overview(request):
    staff(request)
    now = timezone.now()
    users = platform_users()
    return JsonResponse({
        'users': users.count(),
        'members': Profile.objects.filter(user__is_superuser=False, tier__isnull=False, expires_at__gt=now).count(),
        'books': Book.objects.filter(owner__is_superuser=False).count(),
        'published': Book.objects.filter(owner__is_superuser=False, published__isnull=False).count(),
        'disabled': users.filter(is_active=False).count(),
    })


@api()
def users(request):
    staff(request)
    q = request.GET.get('q', '').strip()[:100]
    try:
        page = max(1, int(request.GET.get('page', '1')))
    except ValueError:
        raise RuleError('页码无效')
    qs = platform_users().order_by('-id')
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(first_name__icontains=q) | Q(profile__real_name__icontains=q) | Q(profile__company_name__icontains=q) | Q(profile__phone__icontains=q) | (Q(pk=int(q)) if q.isdigit() else Q(pk__isnull=True)))
    state = request.GET.get('state', 'all')
    if state == 'disabled':
        qs = qs.filter(is_active=False)
    elif state == 'member':
        qs = qs.filter(profile__tier__isnull=False, profile__expires_at__gt=timezone.now())
    elif state == 'trial':
        qs = qs.filter(profile__tier__isnull=True)
    count = qs.count()
    rows = []
    for u in qs[(page - 1) * 20:page * 20]:
        p = profile(u)
        details = details_dict(u, p, request.user)
        rows.append({
            'id': u.id,
            'name': u.first_name or ('微信用户' if p.openid else u.username),
            'active': u.is_active,
            'wechat': bool(p.openid),
            'avatar_url': details['avatar_url'],
            'real_name': p.real_name, 'company_name': p.company_name, 'phone': p.phone,
            'phone_verified': False,
            'profile_confirmed': bool(p.profile_confirmed_at),
            'joined': u.date_joined.isoformat(),
            'source': p.source_id,
            'capacity': capacity(u),
            'usage': usage(u),
        })
    return private_response(JsonResponse({'users': rows, 'total': count, 'page': page, 'pages': max(1, (count + 19) // 20)}))


@api(('PUT',))
def update_user(request, uid):
    staff(request)
    d = data(request)
    if set(d) - {'name', 'active', 'revoke_membership'}:
        raise RuleError('只能编辑名称、账号状态和权限状态')
    with transaction.atomic():
        u = get_object_or_404(User, pk=uid, is_superuser=False)
        p = profile(u)
        before = {'name': u.first_name, 'active': u.is_active, 'membership': capacity(u)}
        if 'name' in d:
            if not isinstance(d['name'], str) or len(d['name']) > 60:
                raise RuleError('用户名称最多60字')
            u.first_name = d['name'].strip()
            p.revision += 1
            p.updated_at = timezone.now()
            p.save(update_fields=['revision', 'updated_at'])
        if 'active' in d:
            if type(d['active']) is not bool:
                raise RuleError('账号状态无效')
            u.is_active = d['active']
        if d.get('revoke_membership') is True:
            p.tier = None
            p.expires_at = None
            p.save(update_fields=['tier', 'expires_at'])
        u.save(update_fields=['first_name', 'is_active'])
        PlatformAudit.objects.create(
            actor=request.user,
            action='user_update',
            target=str(uid),
            before=before,
            after={'name': u.first_name, 'active': u.is_active, 'membership': capacity(u)},
        )
    return JsonResponse({'ok': True})


@api(('GET', 'PUT'))
def tiers(request):
    staff(request)
    if request.method == 'PUT':
        d = data(request)
        with transaction.atomic():
            t = get_object_or_404(Tier, pk=d.get('code'))
            before = {k: getattr(t, k) for k in ['name', 'max_books', 'max_pages', 'storage_mb']}
            if not isinstance(d.get('name'), str) or not 1 <= len(d['name']) <= 40:
                raise RuleError('等级名称需要1—40字')
            for key, maximum in [('max_books', 100000), ('max_pages', 1000000), ('storage_mb', 10000000)]:
                if type(d.get(key)) is not int or not 1 <= d[key] <= maximum:
                    raise RuleError('容量必须为有效的正整数')
                setattr(t, key, d[key])
            t.name = d['name']
            t.save()
            PlatformAudit.objects.create(actor=request.user, action='tier_update', target=t.code, before=before, after={k: getattr(t, k) for k in before})
    return JsonResponse({'tiers': list(Tier.objects.values('code', 'name', 'max_books', 'max_pages', 'storage_mb'))})


@api()
def audit(request):
    staff(request)
    rows = []
    for a in PlatformAudit.objects.select_related('actor').order_by('-id')[:50]:
        rows.append({'actor': a.actor.first_name or f'用户 #{a.actor_id}', 'action': a.action, 'target': a.target, 'at': a.created_at.isoformat(), 'before': a.before, 'after': a.after})
    for a in MembershipAudit.objects.select_related('actor').order_by('-id')[:50]:
        rows.append({'actor': a.actor.first_name or f'用户 #{a.actor_id}', 'action': 'membership', 'target': str(a.target_id), 'at': a.created_at.isoformat(), 'before': a.before, 'after': a.after})
    rows.sort(key=lambda x: x['at'], reverse=True)
    return JsonResponse({'events': rows[:80]})
