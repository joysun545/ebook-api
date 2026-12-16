from django.core.management.base import BaseCommand
from books.models import Tier
class Command(BaseCommand):
    def handle(self,*args,**kwargs):
        for rank,(code,name,books,pages,storage) in enumerate([('B','基础',5,300,1024),('S','标准',10,1000,3072),('P','专业',20,2000,6144),('E','企业',100,10000,20480),('U','旗舰',300,30000,51200)],1):
            Tier.objects.get_or_create(code=code,defaults=dict(name=name,rank=rank,max_books=books,max_pages=pages,storage_mb=storage))
        self.stdout.write('B → S → P → E → U ready')
