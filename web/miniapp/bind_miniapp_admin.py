import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from books.models import MiniappAdminBinding, Profile


class Command(BaseCommand):
    help = 'Bind a verified JSEBook identity to an existing E·BOOK super administrator.'

    def add_arguments(self, parser):
        parser.add_argument('source_user', type=int)
        parser.add_argument('admin_user', type=int)

    def handle(self, source_user, admin_user, **options):
        if source_user == admin_user:
            raise CommandError('申请人与管理员须是不同的 E·BOOK 账号。')
        expected = f'{source_user}->{admin_user}'
        if input(f'核验两端身份并取得账号本人授权后，输入 {expected} 确认绑定：').strip() != expected:
            raise CommandError('输入不匹配，已取消。')

        with transaction.atomic():
            profile = Profile.objects.select_for_update().select_related('user').filter(user_id=source_user).first()
            if (not profile or not re.fullmatch(r'miniapp:[a-f0-9]{64}', profile.openid or '')
                    or not profile.user.is_active or profile.user.is_superuser or profile.can_create_books):
                raise CommandError('源账号不是启用的 JSEBook 阅读账号。')
            user_model = Profile._meta.get_field('user').remote_field.model
            admin = user_model.objects.select_for_update().filter(pk=admin_user, is_active=True, is_superuser=True).first()
            if not admin:
                raise CommandError('目标账号不是启用的 E·BOOK 超级管理员。')
            binding, created = MiniappAdminBinding.objects.get_or_create(
                identity=profile, defaults={'administrator': admin},
            )
            if binding.administrator_id != admin_user:
                raise CommandError('该小程序身份已经绑定其他管理员。')

        self.stdout.write('绑定成功，请退出小程序并重新微信登录。' if created else '绑定已存在。')
