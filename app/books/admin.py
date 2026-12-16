from django import forms
from django.contrib import admin
from django.contrib.auth.models import User, Group
from .models import AdministratorAccount, PlatformAudit

# Django admin is only the protected identity-management entrance for super administrators.
for model in [User, Group]:
    if admin.site.is_registered(model):
        admin.site.unregister(model)

admin.site.site_header = 'E·BOOK 超级管理员身份管理'
admin.site.site_title = '超级管理员账号'
admin.site.index_title = '超级管理员账号管理'
admin.site.site_url = '/ebook/'


class AccountChoice(forms.ModelChoiceField):
    def label_from_instance(self, user):
        return f'用户 #{user.pk} · {user.first_name or user.username}'


class AdministratorForm(forms.ModelForm):
    account = AccountChoice(
        queryset=User.objects.none(),
        label='选择已登录过的用户',
        required=False,
        help_text='选择后将该用户提升为平台超级管理员。超级管理员不进入个人电子书空间。',
    )

    class Meta:
        model = AdministratorAccount
        fields = ['is_active']
        labels = {'is_active': '账号可用'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['account'].queryset = User.objects.filter(is_superuser=False, is_active=True).order_by('id')
        if self.instance.pk:
            self.fields.pop('account')
        else:
            self.fields['account'].required = True

    def clean(self):
        d = super().clean()
        if self.instance.pk and self.instance.is_superuser and not d.get('is_active'):
            # Do not permit the final super administrator to be disabled.
            others = User.objects.filter(is_superuser=True, is_active=True).exclude(pk=self.instance.pk).exists()
            if not others:
                raise forms.ValidationError('至少需要保留一个可用的超级管理员账号。')
        return d

    def save(self, commit=True):
        obj = super().save(commit=False)
        if not obj.pk:
            user = self.cleaned_data['account']
            obj = AdministratorAccount.objects.get(pk=user.pk)
            obj.is_staff = True
            obj.is_superuser = True
            obj.is_active = self.cleaned_data['is_active']
            self.instance = obj
        else:
            obj.is_staff = True
            obj.is_superuser = True
        if commit:
            obj.save()
        return obj


@admin.register(AdministratorAccount)
class AdministratorAdmin(admin.ModelAdmin):
    form = AdministratorForm
    list_display = ['id', 'username', 'first_name', 'is_active']
    search_fields = ['username', 'first_name', '=id']
    readonly_fields = ['username', 'first_name']

    def get_queryset(self, request):
        return super().get_queryset(request).filter(is_superuser=True)

    def get_fields(self, request, obj=None):
        return ['username', 'first_name', 'is_active'] if obj else ['account', 'is_active']

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        old = User.objects.get(pk=obj.pk)
        before = {'is_superuser': old.is_superuser, 'is_staff': old.is_staff, 'is_active': old.is_active}
        super().save_model(request, obj, form, change)
        PlatformAudit.objects.create(
            actor=request.user,
            action='super_admin_role',
            target=str(obj.pk),
            before=before,
            after={'is_superuser': obj.is_superuser, 'is_staff': obj.is_staff, 'is_active': obj.is_active},
        )


admin.site.has_permission = lambda request: request.user.is_active and request.user.is_superuser
