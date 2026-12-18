"""Check the deployed mini-program path and link capabilities without starting login."""
import secrets

from django.core.management.base import BaseCommand, CommandError

from books import phone_login as phone
from books.domain import RuleError


class Command(BaseCommand):
    help = '实测 JSEBook 正式版确认页与三种微信唤起方式。只显示状态，不打印令牌或登录链接。'

    def handle(self, *args, **options):
        write = self.stdout.write
        write(f'JSEBook {phone.APP} · release · {phone.CONFIRM_PAGE}')
        try:
            token = phone.access_token(probe=True)
        except RuleError as exc:
            raise CommandError(exc.message) from None
        write('PASS 小程序 stable_token')
        # A synthetic ticket has no corresponding session or approval record.
        ticket = secrets.token_hex(16)
        path_ok = False
        try:
            result = phone.wechat(phone.PROBE, {
                'page': phone.CONFIRM_PAGE, 'scene': ticket, 'check_path': True,
                'env_version': 'release', 'width': 280,
            }, token)
            path_ok = not phone.errcode(result) and isinstance(result.get('image'), bytes) and bool(result['image'])
            write('PASS 正式版确认页路径' if path_ok else 'WARN 确认页检查 · ' + phone.diagnostic(phone.errcode(result)))
        except RuleError as exc:
            write('WARN 确认页检查 · ' + exc.message)

        # Show all three results even when the first one works. Separately compute
        # what the website would actually use, respecting blocking errors.
        outcomes = []
        for endpoint, label in phone.CHANNELS:
            try:
                link, code = phone.launch_request(endpoint, ticket, token)
            except RuleError as exc:
                write(f'WARN {label} · {exc.message}')
                outcomes.append((False, None))
            else:
                write(f'PASS {label}' if link else f'WARN {label} · {phone.diagnostic(code)}')
                outcomes.append((bool(link), code))
        for (endpoint, label), (ok, code) in zip(phone.CHANNELS, outcomes):
            if endpoint == phone.PLAIN and not any(c == 85407 for _, c in outcomes[:2]):
                break
            if ok:
                write(f'网页将使用{label}。请在手机浏览器确认能打开小程序并返回原书架。')
                if not path_ok:
                    write('WARN 路径未能独立验证，请核对正式版页面。')
                return
            if code is None or code in phone.BLOCKING_ERRORS:
                break
        if outcomes[-1][1] == 85405:
            write(f'请在 JSEBook 的「明文 Scheme 拉起此小程序」中添加 {phone.CONFIRM_PAGE} 后复查。')
        raise CommandError('直接唤起条件未满足。以上结果仅检查手机入口，不影响电脑扫码。')
