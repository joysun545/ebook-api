"""Exercise publication through the queue, stubbing only the WeChat boundary."""
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone

from .models import CreatorApplication, Profile, PublicationReview
from .phone_login import APP


def approve_creator(user, openid='mock-openid'):
    """Give a fixture user the same review state as a verified creator."""
    reviewer = User.objects.filter(is_superuser=True, is_active=True).first()
    if not reviewer:
        reviewer = User.objects.create_superuser('reviewer-' + uuid4().hex, password=None)
    if openid == 'mock-openid' and Profile.objects.filter(openid=openid).exclude(user=user).exists():
        openid = f'mock-openid-{user.pk}'
    profile, _ = Profile.objects.update_or_create(
        user=user, defaults={'openid': openid, 'can_create_books': True})
    CreatorApplication.objects.update_or_create(user=user, defaults={
        'company_name': 'Test Studio', 'contact_name': 'Test Author', 'phone': '13800000000',
        'license_image': b'x', 'status': 'approved', 'reviewed_at': timezone.now(),
        'reviewed_by': reviewer,
    })
    return profile


@override_settings(WX_APPID=APP, WX_SECRET='test-mini-secret')
def reviewed_publish(client, pk, revision, **options):
    from . import moderation, wechat_security

    path = f'/ebook/api/books/{pk}/'
    openid = Profile.objects.get(user_id=client.session['_auth_user_id']).openid
    with patch.object(wechat_security, 'exchange', return_value=(openid, '')):
        response = client.post(path + 'publish/', {
            'revision': revision, 'wx_code': 'mock-login-code', **options,
        }, content_type='application/json')
    if response.status_code != 200:
        return response
    review = PublicationReview.objects.get(book_id=pk, status='pending')
    with patch.object(wechat_security, 'check_text', return_value='pass'), \
            patch.object(wechat_security, 'submit_image', side_effect=lambda *a, **kw: uuid4().hex):
        for _ in range(2 * review.images.count() + 5):
            PublicationReview.objects.filter(pk=review.pk, status='pending').update(next_run=timezone.now())
            moderation.process_next()
            for trace in list(review.images.filter(status='submitted').values_list('trace_id', flat=True)):
                moderation.on_result(trace, 'pass')
            review.refresh_from_db()
            if review.status == 'approved':
                return client.get(path)
            if review.status != 'pending':
                break
    raise AssertionError(f'All-pass moderation did not approve the book ({review.status})')
