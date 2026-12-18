"""Stage and install the sharing, reading-account, and enterprise-review files."""
import argparse
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('app', type=Path)
parser.add_argument('static_root', type=Path)
parser.add_argument('--apply', action='store_true')
args = parser.parse_args()
app = args.app.resolve(strict=True)
static = args.static_root.resolve(strict=True)
web = Path(__file__).resolve().parents[1]
review = web / 'creator-review'
reading = web / 'reading-accounts'
bridge = web / 'pldp-bridge'


def patch(root, path, patch_file, *, reverse=False):
    direction = '--reverse' if reverse else '--forward'
    command = ['patch', '--batch', direction, '--fuzz=0', str(root / path)]
    with patch_file.open('rb') as source:
        subprocess.run([*command, '--dry-run'], stdin=source, check=True)
        source.seek(0)
        subprocess.run(command, stdin=source, check=True)


def update_workbench(source):
    """Transform just the supported browser calls; deployed handlers may have other edits."""
    if "EBookDialogs.text('创建画册'" not in source:
        create = r"""(bind\(\s*['"]create['"]\s*,\s*async\s*\([^)]*\)\s*=>\s*\{[^\n]*?)prompt\(\s*['"][^'"]*['"]\s*,\s*['"][^'"]*['"]\s*\)"""
        source, count = re.subn(
            create,
            lambda match: match[1] + "await window.EBookDialogs.text('创建画册','我的画册','画册名称','创建')",
            source,
        )
        if count != 1:
            raise ValueError('无法识别唯一的创建画册弹窗。')
    source = re.sub(r'!\s*confirm\s*\(', '!await window.EBookDialogs.confirm(', source)
    copy = r"""await\s+navigator\.clipboard\.writeText\(\$\(['"]shareUrl['"]\)\.value\);\s*toast\(['"][^'"]*['"]\);"""
    source = re.sub(
        copy,
        "const copied=await window.EBookDialogs.copy($('shareUrl'));toast(copied?'链接已复制':'请长按选中的链接复制');",
        source,
    )
    if 'function studioLoginEntry(' not in source:
        pattern = r"""location\.href\s*=\s*['"]/ebook/\?login=1['"]"""
        source, count = re.subn(pattern, 'location.href=studioLoginEntry()', source)
        if not count:
            raise ValueError('未定位到工作台登录跳转。')
        helper = """function studioLoginEntry() {
  const embedded = document.querySelector('meta[name="ebook-miniapp-workbench"]')
    || new URLSearchParams(location.search).get('miniapp') === '1';
  return embedded ? '/ebook/?miniapp=1&login=1' : '/ebook/?login=1';
}
"""
        source = source.rstrip() + "\n\n" + helper
    if 'shareInMiniapp(b,' not in source:
        share_dialog = r"""\$\(['"]shareUrl['"]\)\.value\s*=\s*location\.origin\s*\+\s*['"]/ebook/read/['"]\s*\+\s*b\.share\s*\+\s*['"]/['"];\s*\$\(['"]shareDialog['"]\)\.showModal\(\);"""
        source, count = re.subn(
            share_dialog, lambda match: 'shareInMiniapp(b,()=>{' + match[0] + '});', source,
        )
        if count != 1:
            raise ValueError('未定位到唯一的画册分享弹窗。')
    return source


with tempfile.TemporaryDirectory(prefix='ebook-sharing-check-') as folder:
    stage = Path(folder)
    existing = (
        'books/models.py', 'books/domain.py', 'books/profile_data.py',
        'books/views.py', 'books/qr_login.py', 'config/urls.py',
        'templates/app.html', 'templates/landing.html', 'templates/console.html',
    )
    targets = {name: app / name for name in existing}
    targets['app.js'] = static / 'ebook/app.js'
    source_asset = app / 'static/ebook/app.js'
    if source_asset.is_file() and source_asset.resolve() != targets['app.js'].resolve():
        targets['static/ebook/app.js'] = source_asset
    for name, target in tuple(targets.items()):
        if name.endswith('app.js'):
            companion = target.with_name('background-library.js')
            if companion.is_file():
                targets[name.removesuffix('app.js') + companion.name] = companion
    if (app / 'templates/backgrounds.html').is_file():
        targets['templates/backgrounds.html'] = app / 'templates/backgrounds.html'
    for name, target in targets.items():
        staged = stage / name
        staged.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, staged)

    installed = 'class CreatorApplication(models.Model):' in (stage / 'books/models.py').read_text()
    if installed:
        required = (
            ('books/views.py', 'ReadingEntry.objects.update_or_create'),
            ('books/qr_login.py', 'def consume(request,pk):'),
            ('config/urls.py', "name='ebook-creator-review'"),
        )
        if any(marker not in (stage / name).read_text() for name, marker in required):
            parser.error('检测到部分后端补丁，请先核对上次部署的备份。')
    else:
        for name in ('views', 'urls'):
            location = 'books' if name == 'views' else 'config'
            patch(stage, f'{location}/{name}.py', web / 'sharing' / f'{name}.patch')
        for name in ('models', 'domain', 'profile_data', 'views', 'qr_login'):
            patch(stage, f'books/{name}.py', reading / f'{name}.py.patch')
        with (stage / 'books/models.py').open('a', encoding='utf-8') as models:
            models.write((review / 'models.fragment').read_text(encoding='utf-8'))
        patch(stage, 'config/urls.py', review / 'urls.patch')

    miniapp = web / 'miniapp'
    if 'client_appid = ' not in (stage / 'books/views.py').read_text(encoding='utf-8'):
        patch(stage, 'books/views.py', miniapp / 'wechat-login-diagnostics.patch')
    if 'EBOOK_MINIAPP_APPID' not in (stage / 'books/views.py').read_text(encoding='utf-8'):
        patch(stage, 'books/views.py', miniapp / 'dedicated-app.patch')
    models = stage / 'books/models.py'
    if 'class MiniappAdminBinding(' not in models.read_text(encoding='utf-8'):
        with models.open('a', encoding='utf-8') as output:
            output.write((miniapp / 'admin-binding-model.fragment').read_text(encoding='utf-8'))
    if 'MiniappAdminBinding' not in (stage / 'books/views.py').read_text(encoding='utf-8'):
        patch(stage, 'books/views.py', miniapp / 'admin-binding-login.patch')
    qr = stage / 'books/qr_login.py'
    if 'def local_login(' in qr.read_text(encoding='utf-8'):
        patch(stage, 'books/qr_login.py', miniapp / 'legacy-local-login.patch', reverse=True)
        views = stage / 'books/views.py'
        old_shell = (
            "def shell(request, key=None):\n"
            "    from .pldp_bridge import local_only\n"
            "    return render(request, 'app.html', {'local_login_only': local_only()})"
        )
        views.write_text(views.read_text(encoding='utf-8').replace(
            old_shell, "def shell(request,key=None): return render(request,'app.html')",
        ), encoding='utf-8')
    urls = stage / 'config/urls.py'
    routes = urls.read_text(encoding='utf-8')
    if 'wx_web.start' in routes:
        parser.error('请先恢复网站应用版之前的 E·BOOK 部署备份。')
    routes = ''.join(line for line in routes.splitlines(keepends=True)
                     if "name='ebook-local-login'" not in line)
    if 'miniapp-pc/start/' not in routes:
        new_routes = (miniapp / 'urls.fragment').read_text(encoding='utf-8').rstrip()
        anchor = 'urlpatterns=['
        if routes.count(anchor) != 1:
            parser.error('未找到唯一的 E·BOOK 路由表。')
        routes = routes.replace(anchor, new_routes, 1)
        urls.write_text(routes, encoding='utf-8')

    routes = urls.read_text(encoding='utf-8')
    if 'miniapp-admin/applications/' not in routes:
        admin_routes = (miniapp / 'admin-urls.fragment').read_text(encoding='utf-8').rstrip()
        urls.write_text(routes.replace('urlpatterns=[', admin_routes, 1), encoding='utf-8')

    routes = urls.read_text(encoding='utf-8')
    if 'miniapp/creator-application/' not in routes:
        route = " path('ebook/api/miniapp/creator-application/', miniapp_admin.creator_application),"
        urls.write_text(routes.replace('urlpatterns=[', 'urlpatterns=[\n' + route, 1), encoding='utf-8')

    routes = urls.read_text(encoding='utf-8')
    if 'creator-license-ocr/' not in routes:
        route = " path('ebook/api/creator-license-ocr/', miniapp_admin.creator_license_ocr),"
        urls.write_text(routes.replace('urlpatterns=[', 'urlpatterns=[\n' + route, 1), encoding='utf-8')

    if 'def miniapp_workbench(' not in (stage / 'books/views.py').read_text(encoding='utf-8'):
        patch(stage, 'books/views.py', miniapp / 'workbench-entry.patch')

    if 'ebook_miniapp_receipt' not in (stage / 'books/views.py').read_text(encoding='utf-8'):
        patch(stage, 'books/views.py', miniapp / 'workbench-direct.patch')

    views = stage / 'books/views.py'
    source = views.read_text(encoding='utf-8')
    marker = "        miniapp_sections = {'backgrounds': '/ebook/backgrounds/', 'profile': '/ebook/profile/'}"
    if marker not in source:
        anchor = "        target += ('&' if '?' in target else '?') + 'miniapp=1'"
        if source.count(anchor) != 1:
            raise SystemExit('无法定位小程序工作台登录入口')
        source = source.replace(anchor, marker + "\n"
                                "        if not d.get('book') and isinstance(d.get('section'), str):\n"
                                "            target = miniapp_sections.get(d['section'], target)\n"
                                + anchor, 1)
        views.write_text(source, encoding='utf-8')

    for name in ('app.js', 'static/ebook/app.js'):
        if name in targets and "location.hash.match(/^#page=" not in (stage / name).read_text():
            patch(stage, name, reading / 'app.js.patch')

    studio = web / 'studio'
    for name in targets:
        staged = stage / name
        if name.endswith('app.js'):
            current = staged.read_text(encoding='utf-8')
            try:
                updated = update_workbench(current)
            except ValueError as error:
                parser.error(f'{targets[name]} {error}')
            if updated != current:
                staged.write_text(updated, encoding='utf-8')
        if name.endswith('background-library.js'):
            if "EBookDialogs.text('背景名称'" not in staged.read_text(encoding='utf-8'):
                patch(stage, name, studio / 'webview-background.patch')
                dialogs = (studio / 'browser-dialogs.js').read_text(encoding='utf-8')
                staged.write_text(dialogs + '\n' + staged.read_text(encoding='utf-8'), encoding='utf-8')
        if name == 'templates/backgrounds.html':
            source = staged.read_text(encoding='utf-8')
            pattern = r"""(ebook/background-library\.js(?:['"]\s*%\})?)(\?[^"']*)?(?=["'])"""
            source = re.sub(pattern, lambda match: match[1] + '?studio=webview1', source)
            if '</head>' in source:
                css = (studio / 'background-scroll.css').read_text(encoding='utf-8')
                source = re.sub(r'<style id="ebook-background-scroll">.*?</style>\n?', '', source, flags=re.S)
                source = source.replace('</head>', f'<style id="ebook-background-scroll">{css}</style>\n</head>', 1)
            staged.write_text(source, encoding='utf-8')

    routes = urls.read_text(encoding='utf-8')
    if 'share_preview.reader' not in routes:
        routes, count = re.subn(
            r"""(?P<quote>['"])ebook/read/<uuid:key>/(?P=quote),\s*v\.shell""",
            "'ebook/read/<uuid:key>/', share_preview.reader",
            routes,
        )
        anchor = 'urlpatterns=['
        if count != 1 or routes.count(anchor) != 1:
            parser.error('未找到唯一的 E·BOOK 公开阅读路由。')
        routes = 'from books import share_preview\n' + routes.replace(
            anchor,
            "urlpatterns=[\n path('ebook/read/<uuid:key>/cover/<uuid:asset_id>/', share_preview.cover),",
            1,
        )
    if 'cover/<uuid:asset_id>.jpg' not in routes:
        routes = routes.replace(
            'urlpatterns=[',
            "urlpatterns=[\n path('ebook/read/<uuid:key>/cover/<uuid:asset_id>.jpg', share_preview.cover),",
            1,
        )
    urls.write_text(routes, encoding='utf-8')

    additions = {
        'books/share_preview.py': web / 'sharing/share_preview.py',
        'books/migrations/0008_miniapp_admin_binding.py': miniapp / '0008_miniapp_admin_binding.py',
        'books/management/commands/bind_miniapp_admin.py': miniapp / 'bind_miniapp_admin.py',
        'books/miniapp_login.py': miniapp / 'miniapp_login.py',
        'books/pldp_bridge.py': bridge / 'pldp_bridge.py',
        'books/license_ocr.py': review / 'license_ocr.py',
        'books/creator_review.py': review / 'creator_review.py',
        'books/migrations/0006_reading_accounts.py': reading / '0006_reading_accounts.py',
        'books/migrations/0007_creator_application.py': review / '0007_creator_application.py',
    }
    additions.update({f'templates/{path.name}': path for path in review.glob('*.html')})
    for name, source in additions.items():
        destination = app / name
        if '/migrations/' in name and destination.exists() and destination.read_bytes() != source.read_bytes():
            parser.error(f'服务器已有不同的数据库迁移 {destination}')
        targets[name] = destination
        (stage / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, stage / name)

    for script, name, flags in (
        (bridge / 'landing_patch.py', 'landing.html', []),
        (web / 'homepage/header/deploy.py', 'landing.html', ['--apply']),
        (web / 'studio/deploy.py', 'app.html', ['--apply']),
        (review / 'console_patch.py', 'console.html', ['--apply']),
    ):
        subprocess.run([sys.executable, str(script), str(stage / 'templates' / name), *flags], check=True)

    for name in targets:
        if name.endswith('.py'):
            compile((stage / name).read_bytes(), name, 'exec')
    changes = {name: target for name, target in targets.items()
               if not target.exists() or target.read_bytes() != (stage / name).read_bytes()}
    if not args.apply or not changes:
        print('部署检查通过' if changes else '文件已是当前版本')
    else:
        backup = Path(tempfile.mkdtemp(prefix='ebook-sharing-backup-', dir=app.parent))
        reference = (app / 'manage.py').stat()
        for name, target in changes.items():
            if target.exists():
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, saved)
            else:
                with (backup / 'new-files.txt').open('a', encoding='utf-8') as manifest:
                    manifest.write(str(target) + '\n')
        print(f'代码备份目录 {backup}', flush=True)
        for name, target in changes.items():
            target = target.resolve()
            info = target.stat() if target.exists() else reference
            fd, temporary = tempfile.mkstemp(prefix='.ebook-sharing-', dir=target.parent)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write((stage / name).read_bytes())
                os.chmod(temporary, (info.st_mode & 0o777) if target.exists() else 0o644)
                if os.geteuid() == 0:
                    os.chown(temporary, info.st_uid, info.st_gid)
                os.replace(temporary, target)
            finally:
                Path(temporary).unlink(missing_ok=True)
        print('已安装部署文件')
