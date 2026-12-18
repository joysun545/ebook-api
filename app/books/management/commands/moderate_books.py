import time

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, OperationalError
from django.utils import timezone

from books import moderation, wechat_security
from books.models import HeldPublication, PublicationReview, ReviewIdentity


class Command(BaseCommand):
    help = 'Run the E·BOOK publication review worker'

    def add_arguments(self, parser):
        modes = parser.add_mutually_exclusive_group()
        modes.add_argument('--once', action='store_true')
        modes.add_argument('--check-wechat', action='store_true')
        modes.add_argument('--status', action='store_true')

    def handle(self, **options):
        if options['check_wechat']:
            try:
                wechat_security.preflight()
            except wechat_security.SecurityError as exc:
                raise CommandError(f'微信审核配置检测失败 {exc}') from None
            self.stdout.write('PASS 小程序凭据与微信令牌检测通过，异步推送须用真实画册验证。')
            return
        if options['status']:
            self.stdout.write(f'历史版待补审 {HeldPublication.objects.count()} 本')
            for job in PublicationReview.objects.order_by('-submitted_at')[:12]:
                passed = job.images.filter(status='pass').count()
                sent = job.images.filter(trace_id__isnull=False).count()
                self.stdout.write(f'{timezone.localtime(job.submitted_at):%m-%d %H:%M} {job.status} '
                                  f'文字通过 {int(job.text_checked)} 图片送审 {sent}/{job.image_count} '
                                  f'图片通过 {passed} {job.reason}')
            return
        cleanup = 0
        while True:
            close_old_connections()
            try:
                if time.monotonic() >= cleanup:
                    ReviewIdentity.objects.filter(expires_at__lte=timezone.now()).delete()
                    cleanup = time.monotonic() + 60
                worked = moderation.process_next()
            except OperationalError:
                if options['once']:
                    raise
                self.stderr.write('审核数据库暂不可用，稍后重试。')
                worked = False
            if options['once']:
                return
            time.sleep(0.15 if worked else 1)
