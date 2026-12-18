#!/bin/bash
set -euo pipefail
cd /root/ebook-api
unit=ebookplatform.service
conf=/etc/nginx/ebook.location.conf
static=/var/www/ebook-static/ebook
pid=$(systemctl show "$unit" -p MainPID --value)
test "$(readlink -f /proc/$pid/cwd)" = "$PWD/app"
test -f "$conf"
test -d "$static"
nginx -t
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends libreoffice-impress poppler-utils fonts-noto-cjk fonts-liberation fontconfig curl
python3 web/creator-review/manage_live.py "$pid" check
python3 web/creator-review/manage_live.py "$pid" shell -c 'import shutil; from PIL import features,ImageCms; assert features.check("webp") and all(shutil.which(x) for x in ("libreoffice","pdfinfo","pdftocairo")), "Check Pillow WebP and service PATH"'
backup=$(mktemp -d /root/ebook-release.XXXXXXXX)
echo "Backup: $backup"
cp -aL "$conf" "$backup/nginx.conf"
files=(app.js book-reader.js page-turn.mp3)
for f in "${files[@]}"; do
  if test -f "$static/$f"; then cp -p "$static/$f" "$backup/"; fi
done
restore() {
  cp "$backup/nginx.conf" "$conf"
  for f in "${files[@]}"; do
    if test -f "$backup/$f"; then cp -p "$backup/$f" "$static/"; fi
  done
  nginx -t && systemctl reload nginx
  echo "Restored nginx and existing static files. Check code and service." >&2
}
trap restore ERR
python3 - "$conf" <<'PY'
import re,sys,pathlib
p=pathlib.Path(sys.argv[1])
s=p.read_text()
m=list(re.finditer(r'(?m)^\s*location\s+\^~\s+/ebook/\s*\{([^{}]*)\}',s))
if len(m)!=1: raise SystemExit('Unexpected nginx location layout')
a,b=m[0].span(1)
block=s[a:b]
for key,val in [('client_max_body_size','55m'),('proxy_read_timeout','320s')]:
    pat=r'(?m)^([ \t]*)'+key+r'\s+[^;]+;'
    if re.search(pat,block):
        block=re.sub(pat,lambda x:x[1]+key+' '+val+';',block)
    else:
        block='\n    '+key+' '+val+';'+block
p.write_text(s[:a]+block+s[b:])
PY
nginx -t
for f in "${files[@]}"; do install -m 0644 "app/static/ebook/$f" "$static/"; done
systemctl reload nginx
systemctl restart "$unit"
trap - ERR
host=ebook.joysundigitech.com
for path in '' static/ebook/page-turn.mp3 static/ebook/app.js static/ebook/book-reader.js; do
  curl -fsS --retry 6 --retry-connrefused --retry-delay 2 --max-time 15 --resolve "$host:443:127.0.0.1" "https://$host/ebook/$path" -o "$backup/check"
  if test -n "$path"; then cmp "$backup/check" "app/$path"; fi
done
systemctl is-active "$unit"
echo 'E-BOOK release checks passed'
