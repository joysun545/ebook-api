"""Procedural starter art: 12 styles × 3 compositions × 5 colourways.
These are bundled algorithmic textures, not a claim of hand-painted commissioned art.
Admins may upload new images or replace choices without mutating published references.
"""
import io
import math
import random
import uuid
from PIL import Image, ImageDraw, ImageFilter, ImageColor
from .design_rules import STYLES, PALETTES
from .media_codec import webp

NAMESPACE=uuid.UUID('ee57caac-7518-4b5a-856a-e56d06d2f002')


def texture(style,variant,size=(1200,900)):
    w,h=size;r=random.Random(f'ebook-er1-{style}-{variant}');im=Image.new('RGBA',size,(0,0,0,0));d=ImageDraw.Draw(im)
    def p():return r.uniform(-.1,1.1)*w,r.uniform(-.1,1.1)*h
    def ink(a=35):return (0,0,0,a) if r.random()<.58 else (255,255,255,a)
    if style=='paper':
        for _ in range(int(w*h/90)):
            x,y=p();d.line((x,y,x+r.uniform(1,7),y+r.uniform(-1,3)),fill=ink(r.randrange(8,45)),width=1)
        for _ in range(32):
            x,y=p();d.ellipse((x,y,x+35,y+7),fill=ink(8))
    elif style=='ink':
        for j in range(10):
            yy=h*(.40+j*.068);pts=[(0,h)]
            for x in range(0,w+1,8):pts.append((x,yy+math.sin(x/w*(4+j)+variant)*h*.065+math.sin(x/w*17+j)*h*.018))
            pts.append((w,h));d.polygon(pts,fill=(0,0,0,9+j*4))
        im=im.filter(ImageFilter.GaussianBlur(1.4))
    elif style=='watercolor':
        for _ in range(17):
            x,y=p();rw=r.uniform(.1,.38)*w;rh=r.uniform(.07,.3)*h
            d.ellipse((x-rw,y-rh,x+rw,y+rh),fill=ink(r.randrange(15,65)))
        im=im.filter(ImageFilter.GaussianBlur(max(3,w/45)))
    elif style=='oil':
        for _ in range(1700):
            x,y=p();length=r.uniform(8,w/12);angle=r.uniform(-.9,.1)
            d.line((x,y,x+math.cos(angle)*length,y+math.sin(angle)*length),fill=ink(r.randrange(7,45)),width=r.randrange(2,10))
    elif style=='etching':
        for j in range(70):
            pts=[(x,h*(j/64)+math.sin(x/w*8+j*.10+variant)*h*.1) for x in range(0,w+1,10)]
            d.line(pts,fill=ink(35),width=1)
        for j in range(15):
            x=w*j/14;d.line((x,0,x-w/4,h),fill=(0,0,0,10),width=1)
    elif style=='botanical':
        for _ in range(12):
            x,y=p();length=r.uniform(h*.25,h*.75);ang=r.uniform(-1.2,1.2)
            end=(x+math.sin(ang)*length,y-math.cos(ang)*length)
            d.line((x,y,*end),fill=ink(40),width=2)
            for j in range(1,8):
                t=j/8;px=x+(end[0]-x)*t;py=y+(end[1]-y)*t;side=-1 if j%2 else 1
                leaf=[(px,py),(px+side*w*.045,py-h*.06),(px+side*w*.075,py-h*.055),(px+side*w*.065,py-h*.015),(px,py)]
                d.line(leaf,fill=(0,0,0,35),width=2)
    elif style=='marble':
        for j in range(22):
            pts=[]
            for x in range(-50,w+60,5):
                y=(x*.24+j*h/18)+math.sin(x/w*9+j*.4)*h*.14+math.sin(x/w*25+variant)*h*.035
                pts.append((x,y))
            d.line(pts,fill=ink(r.randrange(20,55)),width=r.randrange(1,8))
        im=im.filter(ImageFilter.GaussianBlur(.9))
    elif style=='silk':
        for j in range(70):
            pts=[(x,j*h/55+math.sin(x/w*4+variant)*h*.20+math.sin(x/w*10+j*.03)*h*.07) for x in range(0,w+1,6)]
            d.line(pts,fill=(255,255,255,int(20+16*math.sin(j*.3))),width=max(2,h//80))
        im=im.filter(ImageFilter.GaussianBlur(w/160))
    elif style=='geometric':
        for _ in range(16):
            x,y=p();ww=r.uniform(w*.08,w*.38);hh=r.uniform(h*.08,h*.4)
            if r.random()<.5:d.rectangle((x,y,x+ww,y+hh),fill=ink(22),outline=ink(45),width=2)
            else:d.polygon([(x,y+hh),(x+ww/2,y),(x+ww,y+hh)],fill=ink(24),outline=ink(40))
    elif style=='deco':
        step=max(30,w//8)
        for yy in range(-step,h+step,step):
            y=yy+(variant-1)*step*.18
            for xx in range(-step,w+step,step):
                x=xx+(variant-1)*step*.27
                for k in range(3):
                    t=step*(.45+k*.12);d.arc((x-t,y-t,x+t,y+t),185,355,fill=(255,255,255,75-k*12),width=2)
        d.rectangle((w*.05,h*.06,w*.95,h*.94),outline=(0,0,0,25),width=2)
    elif style=='fluid':
        for j in range(40):
            pts=[]
            for x in range(-40,w+50,8):
                y=h*.5+math.sin(x/w*5+variant*.7+j*.018)*h*.27+(j-20)*h/65
                pts.append((x,y))
            d.line(pts,fill=ink(28),width=r.randrange(2,11))
        im=im.filter(ImageFilter.GaussianBlur(2))
    elif style=='cosmos':
        glow=Image.new('RGBA',size);gd=ImageDraw.Draw(glow)
        for _ in range(11):
            x,y=p();s=r.uniform(40,w*.3);gd.ellipse((x-s,y-s*.5,x+s,y+s*.5),fill=(255,255,255,r.randrange(8,35)))
        im=glow.filter(ImageFilter.GaussianBlur(w/35));d=ImageDraw.Draw(im)
        for _ in range(450):
            x,y=p();s=r.choice([.7,.7,1,1.4,2]);d.ellipse((x-s,y-s,x+s,y+s),fill=(255,255,255,r.randrange(40,150)))
    else:raise ValueError('Unknown style')
    return im


def compose(tex,color):
    im=Image.new('RGBA',tex.size,ImageColor.getrgb(color)+(255,));im.alpha_composite(tex);return im.convert('RGB')


def seed_assets(out=print,size=(1200,900)):
    from django.db import transaction
    from django.core.files.base import ContentFile
    from .models import BackgroundAsset
    created=0
    for style,name in STYLES:
        for variant in range(1,4):
            tex=None;rawtex=None
            for palette,label,color in PALETTES:
                ident=uuid.uuid5(NAMESPACE,f'{style}/{variant}/{palette}/1')
                if BackgroundAsset.objects.filter(pk=ident).exists():continue
                if tex is None:tex=texture(style,variant,size);rawtex=webp(tex,lossless=True)
                im=compose(tex,color);raw=webp(im,quality=88);im.thumbnail((300,225));small=webp(im,quality=82)
                paths=[]
                try:
                    with transaction.atomic():
                        a=BackgroundAsset(id=ident,name=f'{name}·{variant:02d} / {label}',style=style,palette=palette,
                            family=f'{style}-{variant:02d}-v1',color=color,size=len(raw)+len(small)+len(rawtex))
                        for field,data in [('image',raw),('thumb',small),('texture',rawtex)]:
                            f=getattr(a,field);f.save(str(ident)+'.webp',ContentFile(data),save=False);paths.append(f)
                        a.save(force_insert=True);created+=1
                except Exception:
                    for f in paths:f.storage.delete(f.name)
                    raise
        out(f'Background preset: {name}')
    return created
