"""Explicit, resumable legacy migration. Asset IDs/snapshots stay unchanged."""
from pathlib import Path
import io
import json
import time
from django.core.management.base import BaseCommand, CommandError
from django.core.files.base import ContentFile
from django.db import transaction
from django.conf import settings
from PIL import Image
from books.models import Asset
from books.domain import check_quota, RuleError
from books import media_codec


class Command(BaseCommand):
    help='Preview legacy image conversion. --apply --delete-originals required to alter storage.'
    def add_arguments(self,p):
        p.add_argument('--apply',action='store_true')
        p.add_argument('--delete-originals',action='store_true')
        p.add_argument('--limit',type=int,default=0)
    def handle(self,*args,**options):
        if options['apply'] and not options['delete_originals']:raise CommandError('执行需同时指定 --apply --delete-originals；请先完整备份data/media')
        rows=Asset.objects.select_related('book__owner').order_by('pk')
        if options['limit']>0:rows=rows[:options['limit']]
        result={'converted':0,'skipped':0,'failed':0,'old_bytes':0,'new_bytes':0,'failures':[]}
        for asset in rows:
            fields=[asset.original,asset.image,asset.thumb]
            if all(f.name and f.name.endswith('.webp') for f in fields):result['skipped']+=1;continue
            result['old_bytes']+=asset.size
            if not options['apply']:
                self.stdout.write(f'WOULD_CONVERT asset={asset.pk} bytes={asset.size}')
                continue
            saved=[];old=[(f.storage,f.name) for f in fields if f.name]
            try:
                with asset.original.open('rb') as f:master=media_codec.encode(f.read())['master']
                # Keep the already-visible rendition's geometry/alpha; do not silently re-layout published books.
                converted={'original':master}
                for name in ('image','thumb'):
                    with getattr(asset,name).open('rb') as f:
                        im=Image.open(f);im.load();im=im.convert('RGBA') if 'A' in im.getbands() else im.convert('RGB')
                        candidate=media_codec.webp(im,quality=90 if name=='image' else 84)
                        lossless=media_codec.webp(im,lossless=True)
                        converted[name]=min((candidate,lossless),key=len)
                with transaction.atomic():
                    current=Asset.objects.select_for_update().get(pk=asset.pk)
                    if [getattr(current,k).name for k in ('original','image','thumb')]!=[f.name for f in fields]:raise ValueError('素材在转换期间发生变化')
                    for name,raw in converted.items():
                        field=getattr(current,name)
                        field.save(f'{asset.id}-er1.webp',ContentFile(raw),save=False);saved.append((field.storage,field.name))
                    current.size=sum(map(len,converted.values()));current.save(update_fields=['original','image','thumb','size'])
                    check_quota(current.book.owner)
                    def cleanup(old=old,new=saved.copy()):
                        for storage,name in old:
                            if name and (storage,name) not in new:storage.delete(name)
                    transaction.on_commit(cleanup)
                result['converted']+=1;result['new_bytes']+=current.size
            except Exception as e:
                # After a successful commit, never delete files referenced by the database.
                fresh=Asset.objects.filter(pk=asset.pk).first()
                live={getattr(fresh,k).name for k in ('original','image','thumb')} if fresh else set()
                for storage,name in saved:
                    if name not in live:storage.delete(name)
                result['failed']+=1;result['failures'].append({'asset':str(asset.pk),'error':str(e)[:250]})
                self.stderr.write(f'FAILED asset={asset.pk}: {e}')
        target=Path(settings.MEDIA_ROOT).parent/('webp_migration_'+time.strftime('%Y%m%d_%H%M%S')+'.json')
        if options['apply']:target.write_text(json.dumps(result,ensure_ascii=False,indent=2))
        self.stdout.write(json.dumps(result,ensure_ascii=False))
        if options['apply']:self.stdout.write('REPORT '+str(target))
        if result['failed']:raise CommandError('存在未转换素材，见报告；不要手工批量删除originals目录')
