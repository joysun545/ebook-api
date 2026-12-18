from django.core.management.base import BaseCommand
from django.db import transaction
from books.models import Book
class Command(BaseCommand):
    help='Remove only assets not used by either draft pages or the current publication.'
    def add_arguments(self,parser):parser.add_argument('--apply',action='store_true')
    def handle(self,*args,**options):
        count=0
        with transaction.atomic():
            for b in Book.objects.select_related("held"):
                keep={str(x) for x in b.pages.values_list('asset_id',flat=True)}
                keep.update(p['asset'] for p in (b.published or {}).get('pages',[]))
                if hasattr(b, 'held'):
                    keep.update(p['asset'] for p in b.held.snapshot.get('pages', []))
                qs=b.assets.exclude(id__in=keep);count+=qs.count()
                if options['apply']:qs.delete()
        self.stdout.write(f'{count} unused assets '+('removed' if options['apply'] else '(dry run; use --apply to delete)'))
