from io import BytesIO
import re

from PIL import Image, ImageOps, UnidentifiedImageError
from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Case, Value, When
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_GET, require_POST

from .domain import RuleError, can_apply, can_create, profile
from .models import CreatorApplication, Profile

login_url = '/ebook/?login=1'
max_bytes = 5 * 1024 * 1024


class ApplicationForm(forms.Form):
    license_ocr_proof = forms.CharField(widget=forms.HiddenInput, max_length=1500)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        from .license_ocr import verified_name

        values = super().clean()
        if 'license_image' in values and 'license_ocr_proof' in values:
            try:
                values['company_name'] = verified_name(
                    values['license_ocr_proof'], values['license_image'], self.user.pk,
                )
            except RuleError as error:
                self.add_error('license_image', error.message)
        return values
    contact_name = forms.CharField(label='联系人', max_length=80)
    phone = forms.CharField(label='联系电话', max_length=32,
                            widget=forms.TextInput(attrs={'type': 'tel'}))
    license_image = forms.FileField(label='营业执照',
                                    help_text='上传清晰的 JPG 或 PNG，最大 5 MB。',
                                    widget=forms.ClearableFileInput(attrs={'accept': 'image/jpeg,image/png'}))

    def clean_phone(self):
        phone = self.cleaned_data['phone']
        if not re.fullmatch(r'[+0-9() -]+', phone) or len(re.sub(r'\D', '', phone)) < 7:
            raise forms.ValidationError('请输入有效的联系电话。')
        return phone

    def clean_license_image(self):
        return normalize_license(self.cleaned_data['license_image'])


def normalize_license(upload):
    if upload.size > max_bytes:
        raise forms.ValidationError('营业执照文件须小于或等于 5 MB。')
    try:
        with Image.open(upload, formats=('JPEG', 'PNG')) as image:
            if image.width * image.height > 16_000_000:
                raise forms.ValidationError('图片尺寸过大，请缩小后上传。')
            image = ImageOps.exif_transpose(image).convert('RGB')
            buffer = BytesIO()
            image.save(buffer, 'JPEG', quality=92, optimize=True)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise forms.ValidationError('请上传有效的 JPG 或 PNG 图片。') from exc
    if buffer.tell() > max_bytes:
        raise forms.ValidationError('处理后的图片超过 5 MB，请缩小后上传。')
    return buffer.getvalue()


class DecisionForm(forms.Form):
    decision = forms.ChoiceField(choices=[('approved', '通过'), ('rejected', '退回')])
    reason = forms.CharField(label='退回原因', max_length=300, required=False)

    def clean(self):
        values = super().clean()
        if values.get('decision') == 'rejected' and not values.get('reason'):
            self.add_error('reason', '请填写退回原因。')
        return values


def superadmin(view):
    @login_required(login_url=login_url)
    def protected(request, *args, **kwargs):
        if not request.user.is_active or not request.user.is_superuser:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return protected


@never_cache
@login_required(login_url=login_url)
@require_http_methods(['GET', 'POST'])
@csrf_protect
def apply(request):
    if not can_apply(request.user):
        return HttpResponse('请使用已绑定微信的普通账号申请创作权限。', status=403)
    account = profile(request.user)
    approved = can_create(request.user)
    current = CreatorApplication.objects.defer('license_image').filter(user=request.user).first()
    if request.method == 'POST':
        if approved or (current and current.status == 'pending'):
            return HttpResponse('当前状态无法再次申请。', status=409)
        form = ApplicationForm(request.POST, request.FILES, user=request.user)
        if form.is_valid():
            try:
                save_application(request.user, form.cleaned_data)
            except RuleError as error:
                return HttpResponse(error.message, status=error.status)
            return redirect('ebook-creator-apply')
    else:
        form = ApplicationForm(user=request.user, initial={
            'company_name': current.company_name if current else account.company_name,
            'contact_name': current.contact_name if current else account.real_name,
            'phone': current.phone if current else account.phone,
        })
    return render(request, 'creator_application.html', {
        'application': current, 'form': form, 'can_create_books': approved,
    })


def save_application(user, values):
    with transaction.atomic():
        if not can_apply(user):
            raise RuleError('请使用已绑定微信的普通账号申请创作权限。', 403)
        account = Profile.objects.select_for_update().get(pk=profile(user).pk)
        current = CreatorApplication.objects.filter(user=user, status='pending').exists()
        if can_create(user) or current:
            raise RuleError('当前状态无法再次申请。', 409)
        if account.can_create_books:
            account.can_create_books = False
            account.save(update_fields=['can_create_books'])
        CreatorApplication.objects.update_or_create(
            user=user, defaults={**{key: values[key] for key in ('company_name', 'contact_name', 'phone', 'license_image')}, 'status': 'pending', 'reason': '',
                                 'reviewed_at': None, 'reviewed_by': None},
        )


@never_cache
@superadmin
@require_GET
def queue(request):
    priority = Case(When(status='pending', then=Value(0)), default=Value(1))
    applications = CreatorApplication.objects.defer('license_image').order_by(priority, '-submitted_at')
    return render(request, 'creator_review.html', {'applications': applications})


@never_cache
@superadmin
@require_GET
def license_file(request, pk):
    application = get_object_or_404(CreatorApplication, pk=pk)
    response = HttpResponse(bytes(application.license_image), content_type='image/jpeg')
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@never_cache
@superadmin
@require_POST
@csrf_protect
def decide(request, pk):
    form = DecisionForm(request.POST)
    if not form.is_valid():
        return render(request, 'creator_review.html', {'form_errors': form.errors}, status=400)
    try:
        review_application(request.user, pk, form.cleaned_data)
    except RuleError as error:
        return HttpResponse(error.message, status=error.status)
    return redirect('ebook-creator-review')


def review_application(reviewer, pk, values):
    decision = values['decision']
    if decision not in ('approved', 'rejected'):
        raise RuleError('请选择通过或退回。')
    with transaction.atomic():
        if not User.objects.filter(pk=reviewer.pk, is_active=True, is_superuser=True).exists():
            raise RuleError('仅超级管理员可审核企业申请。', 403)
        initial = get_object_or_404(CreatorApplication.objects.only('user_id'), pk=pk)
        account = profile(initial.user)
        account = Profile.objects.select_for_update().get(pk=account.pk)
        application = get_object_or_404(
            CreatorApplication.objects.select_for_update().defer('license_image'), pk=pk,
        )
        if application.status != 'pending':
            raise RuleError('该申请已经处理。', 409)
        if decision == 'approved' and not can_apply(initial.user):
            raise RuleError('申请账号已停用、未绑定微信或为管理员，无法通过。', 409)
        application.status = decision
        application.reason = values['reason'] if decision == 'rejected' else ''
        application.reviewed_at = timezone.now()
        application.reviewed_by = reviewer
        application.save(update_fields=['status', 'reason', 'reviewed_at', 'reviewed_by'])
        if decision == 'approved':
            account.can_create_books = True
            account.company_name = application.company_name
            account.save(update_fields=['can_create_books', 'company_name'])
        elif account.can_create_books:
            account.can_create_books = False
            account.save(update_fields=['can_create_books'])
