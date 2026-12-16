from django.core.management.base import BaseCommand
from books.background_seed import seed_assets
from books.models import BackgroundAsset


class Command(BaseCommand):
    help='Create 180 immutable ER1 procedural background presets; never overwrite existing versions.'
    def handle(self,*args,**options):
        count=seed_assets(self.stdout.write)
        self.stdout.write(f'EBOOK_ER1_BACKGROUNDS_OK created={count} system_total={BackgroundAsset.objects.filter(owner=None).count()}')
