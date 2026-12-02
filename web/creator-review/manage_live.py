"""Run Django management commands with the running E·BOOK service configuration."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('pid', type=int)
parser.add_argument('command', nargs=argparse.REMAINDER)
args = parser.parse_args()
if args.pid < 1 or not args.command:
    parser.error('需要 E·BOOK 运行进程 ID 和 Django 管理命令。')
proc = Path('/proc') / str(args.pid)
app = (proc / 'cwd').resolve(strict=True)
env = dict(part.split(b'=', 1) for part in (proc / 'environ').read_bytes().split(b'\0') if b'=' in part)
unit = subprocess.check_output(
    ['systemctl', 'show', 'ebookplatform.service', '-p', 'ExecStart', '--value'], text=True,
)
launcher = re.search(r'\bpath=([^ ;}]+)', unit)
candidates = []
if launcher:
    path = Path(launcher[1])
    candidates.extend([path] if path.name.startswith('python') else [path.with_name('python3'), path.with_name('python')])
if env.get(b'VIRTUAL_ENV'):
    candidates.append(Path(os.fsdecode(env[b'VIRTUAL_ENV'])) / 'bin/python')
candidates.extend([app / '.venv/bin/python', app / 'venv/bin/python'])
python = next((str(path) for path in candidates if path.is_file() and os.access(path, os.X_OK)), None)
if not python:
    python = shutil.which('python3', path=os.fsdecode(env.get(b'PATH', os.fsencode(os.defpath))))
if not python or not (app / 'manage.py').is_file():
    parser.error('无法定位 E·BOOK 管理命令或服务的 Python。')
identity = {}
if os.geteuid() == 0:
    status = (proc / 'status').read_text()
    identity = {
        'user': int(re.search(r'^Uid:\s+\d+\s+(\d+)', status, re.M)[1]),
        'group': int(re.search(r'^Gid:\s+\d+\s+(\d+)', status, re.M)[1]),
        'extra_groups': [int(group) for group in re.search(r'^Groups:[ \t]*([^\n]*)', status, re.M)[1].split()],
    }
subprocess.run([python, 'manage.py', *args.command], cwd=app, env=env, check=True, **identity)
