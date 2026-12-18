"""Convert one upload into ordered pages in a private, request-scoped directory."""
import os
import re
import shutil
import subprocess
import zipfile
import zlib
from pathlib import Path

from . import media_codec
from .domain import RuleError

MAX_UPLOAD = 50 * 1024**2
MAX_EXPANDED = 250 * 1024**2
IMAGES = {'.jpg', '.jpeg', '.png', '.webp'}


def check_count(count, remaining):
    if not count:
        raise RuleError('文件中没有可导入的页面')
    if count > remaining:
        raise RuleError(f'当前画册还可添加 {max(0, remaining)} 页', 403)
    if count > 100:
        raise RuleError('单次最多导入100页，请拆分文件')


def natural_key(entry):
    return [int(part) if part.isdecimal() else part
            for part in re.split(r'(\d+)', entry.filename.casefold())]


def check_archive(archive):
    entries = archive.infolist()
    if len(entries) > 2000 or sum(e.file_size for e in entries) > MAX_EXPANDED:
        raise RuleError('压缩包内容过大，请拆分文件')
    if any(e.flag_bits & 1 for e in entries):
        raise RuleError('请先解除压缩包密码')
    return entries


def zip_pages(source, remaining):
    with zipfile.ZipFile(source) as archive:
        images = [e for e in check_archive(archive)
                  if not e.is_dir() and Path(e.filename).suffix.lower() in IMAGES
                  and not any(p.startswith('.') or p == '__MACOSX' for p in Path(e.filename).parts)]
        check_count(len(images), remaining)
        for entry in sorted(images, key=natural_key):
            if entry.file_size > media_codec.MAX_BYTES:
                raise RuleError('压缩包中单张图片不能超过15MB')
            # Never extract user-supplied paths.
            yield archive.read(entry)


def run_tool(command, work, timeout=30):
    try:
        result = subprocess.run(command, cwd=work, timeout=timeout, check=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,
                                env={'PATH': os.environ['PATH'], 'HOME': str(work),
                                     'TMPDIR': str(work), 'LC_ALL': 'C.UTF-8'})
        return result.stdout
    except FileNotFoundError as exc:
        raise RuleError('服务器缺少文档转换组件，请联系管理员', 503) from exc
    except subprocess.TimeoutExpired as exc:
        raise RuleError('转换超时，请拆分文档后重试') from exc
    except subprocess.CalledProcessError as exc:
        raise RuleError('文档转换失败，请检查文件格式及密码') from exc


def document_pages(source, suffix, work, remaining):
    path = work / ('source' + suffix)
    with path.open('wb') as output:
        shutil.copyfileobj(source, output)
    pdf = work / 'source.pdf'
    if suffix != '.pdf':
        if suffix == '.pptx':
            with zipfile.ZipFile(path) as archive:
                check_archive(archive)
                if 'ppt/presentation.xml' not in archive.namelist():
                    raise RuleError('无效的 PPTX 文件')
        else:
            with path.open('rb') as stream:
                if stream.read(8) != bytes.fromhex('d0cf11e0a1b11ae1'):
                    raise RuleError('无效的 PPT 文件')
        office = shutil.which('libreoffice') or 'soffice'
        run_tool([office, '-env:UserInstallation=' + (work / 'profile').as_uri(),
                  '--headless', '--norestore', '--convert-to', 'pdf:impress_pdf_Export',
                  '--outdir', str(work), str(path)], work, 60)
        path.unlink()
        if not pdf.exists() or pdf.stat().st_size > MAX_EXPANDED:
            raise RuleError('演示文稿转换失败或文件过大')
    info = run_tool(['pdfinfo', str(pdf)], work)
    match = re.search(rb'^Pages:\s+(\d+)', info, re.M)
    if not match:
        raise RuleError('无法读取 PDF 页数')
    count = int(match[1])
    check_count(count, remaining)
    for number in range(1, count + 1):
        run_tool(['pdftocairo', '-png', '-singlefile', '-scale-to', '2200',
                  '-f', str(number), '-l', str(number), str(pdf), 'page'], work)
        image = work / 'page.png'
        yield image.read_bytes()
        image.unlink()


def prepare(upload, filename, work, remaining):
    suffix = Path(filename).suffix.lower()
    if upload.size > MAX_UPLOAD:
        raise RuleError('单个文档或压缩包不能超过50MB')
    if suffix == '.zip':
        pages = zip_pages(upload, remaining)
    elif suffix in {'.pdf', '.ppt', '.pptx'}:
        pages = document_pages(upload, suffix, work, remaining)
    else:
        check_count(1, remaining)
        if upload.size > media_codec.MAX_BYTES:
            raise RuleError('单张图片不能超过15MB')
        pages = [upload.read()]
    prepared = []
    ratio = None
    try:
        for index, raw in enumerate(pages):
            encoded = media_codec.encode(raw, page=True)
            if not index and suffix in {'.pdf', '.ppt', '.pptx', '.zip'}:
                width, height = encoded['width'], encoded['height']
                if .05 <= width / height <= 20:
                    ratio = f'{width}:{height}'
            files = {}
            for field in ('image', 'thumb'):
                output = work / f'{index}-{field}.webp'
                output.write_bytes(encoded[field])
                files[field] = output
            prepared.append(files)
    except (ValueError, zipfile.BadZipFile, NotImplementedError, zlib.error, EOFError) as exc:
        raise RuleError(str(exc) if isinstance(exc, ValueError) else '压缩包损坏或格式不支持') from exc
    finally:
        upload.close()
    return prepared, ratio
