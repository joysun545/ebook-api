"""ER1 book appearance contract. Pure functions shared by API and regression tests."""
import math
import re
from fractions import Fraction

BUILD = 'ER1-20260919'
STYLES = [
 ('paper', '手工纸艺'), ('ink', '水墨留白'), ('watercolor', '水彩晕染'),
 ('oil', '油画肌理'), ('etching', '版画刻纹'), ('botanical', '植物线描'),
 ('marble', '大理石纹'), ('silk', '丝绸流光'), ('geometric', '几何抽象'),
 ('deco', '装饰艺术'), ('fluid', '流体艺术'), ('cosmos', '数字星云'),
]
PALETTES = [
 ('ivory', '暖白米金', '#e8dfca'), ('sage', '雾青松绿', '#91b0a2'),
 ('blue', '深海靛蓝', '#416389'), ('rose', '玫瑰烟紫', '#b18b9f'),
 ('graphite', '玄黑鎏金', '#343a44'),
]
THEMES = ('ivory', 'night', 'sage', 'rose', 'ocean', 'gold')
EFFECTS = ('slide', 'fade', 'none', 'book', 'lift')
HEX = re.compile(r'^#[0-9a-fA-F]{6}$')
UUID = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
NUMBER = re.compile(r'^\d{1,11}(?:\.\d{1,4})?$')


def ratio(value):
    if not isinstance(value, str) or len(value) > 35:
        raise ValueError('页面比例请使用宽:高，例如16:9或210:297')
    parts = value.replace('：', ':').replace(' ', '').split(':')
    if len(parts) != 2 or any(not NUMBER.fullmatch(x) for x in parts):
        raise ValueError('宽、高须为正数；请使用同一单位，不填写规格名称')
    w, h = map(Fraction, parts)
    if w <= 0 or h <= 0 or not Fraction(1,20) <= w/h <= 20:
        raise ValueError('页面宽高比须在1:20至20:1之间')
    f = w/h
    if f.numerator>99999999999 or f.denominator>99999999999:raise ValueError('比例精度过高，请减少小数位')
    return f'{f.numerator}:{f.denominator}'


def finite(value, low, high, message):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(message)
    return value


def background(value):
    if value is None: return {'mode':'none'}
    if not isinstance(value, dict): raise ValueError('背景设置无效')
    mode = value.get('mode', 'none')
    if mode == 'none': return {'mode':'none'}
    if mode not in ('fixed', 'gradient'): raise ValueError('背景模式不支持')
    asset = value.get('asset')
    if not isinstance(asset, str) or not UUID.fullmatch(asset): raise ValueError('请选择背景图片')
    scope = value.get('scope', 'scene')
    if scope not in ('scene','page','both'): raise ValueError('背景位置无效')
    tint = finite(value.get('tint', .18), 0, .65, '背景调色强度须为0至0.65')
    padding = finite(value.get('padding', 0), 0, 15, '书页留白须为0至15%')
    result = {'mode':mode,'asset':asset.lower(),'scope':scope,'tint':round(tint,4),'padding':round(padding,2)}
    if mode == 'gradient':
        stops = value.get('stops')
        if not isinstance(stops,list) or not 2<=len(stops)<=5: raise ValueError('渐变需要2至5个颜色节点')
        clean = []
        for stop in stops:
            if not isinstance(stop,dict): raise ValueError('渐变节点无效')
            at = finite(stop.get('at'),0,1,'渐变节点位置须为0至1')
            color = stop.get('color')
            if not isinstance(color,str) or not HEX.fullmatch(color): raise ValueError('颜色须为#RRGGBB')
            clean.append({'at':round(at,6),'color':color.lower()})
        if clean[0]['at']!=0 or clean[-1]['at']!=1 or any(b['at']<=a['at'] for a,b in zip(clean,clean[1:])):
            raise ValueError('渐变节点必须从0递增至1，中间不能重复')
        result['stops'] = clean
    return result


def settings(value):
    if not isinstance(value,dict): raise ValueError('整书设置无效')
    theme=value.get('theme','ivory'); effect=value.get('effect','slide')
    if theme not in THEMES or effect not in EFFECTS: raise ValueError('风格或翻页效果不支持')
    out = {'schema_version':2, 'theme':theme, 'effect':effect,
           'ratio':ratio(value.get('ratio','3:4')), 'background':background(value.get('background'))}
    if 'description' in value:
        desc = value['description']
        if not isinstance(desc, str) or len(desc) > 120:
            raise ValueError('分享简介最多120个字符')
        out['description'] = desc.strip()
    if 'binding' in value:
        from .book_structure import binding
        out['binding'] = binding(value['binding'])
    return out


def _linear(x): return x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4

def _cube(x): return math.copysign(abs(x)**(1/3),x)

def _oklab(value):
    r,g,b = [_linear(int(value[i:i+2],16)/255) for i in (1,3,5)]
    l=_cube(.4122214708*r+.5363325363*g+.0514459929*b)
    m=_cube(.2119034982*r+.6806995451*g+.1073969566*b)
    s=_cube(.0883024619*r+.2817188376*g+.6299787005*b)
    return (.2104542553*l+.793617785*m-.0040720468*s,
            1.9779984951*l-2.428592205*m+.4505937099*s,
            .0259040371*l+.7827717662*m-.808675766*s)

def _hex(lab):
    L,a,b=lab
    l=(L+.3963377774*a+.2158037573*b)**3
    m=(L-.1055613458*a-.0638541728*b)**3
    s=(L-.0894841775*a-1.291485548*b)**3
    rgb=(4.0767416621*l-3.3077115913*m+.2309699292*s,
         -1.2684380046*l+2.6097574011*m-.3413193965*s,
         -.0041960863*l-.7034186147*m+1.707614701*s)
    def channel(x):
        x=12.92*x if x<=.0031308 else 1.055*x**(1/2.4)-.055
        return max(0,min(255,int(x*255+.5)))
    return '#'+''.join(f'{channel(x):02x}' for x in rgb)


def color_at(stops,t):
    if t<=0:return stops[0]['color']
    if t>=1:return stops[-1]['color']
    for lo,hi in zip(stops,stops[1:]):
        if lo['at']<=t<=hi['at']:
            u=(t-lo['at'])/(hi['at']-lo['at']);u=u*u*(3-2*u)
            a,b=_oklab(lo['color']),_oklab(hi['color'])
            return _hex(tuple(x+(y-x)*u for x,y in zip(a,b)))
    return stops[-1]['color']


def page_colors(recipe,pages,base):
    """Physical-page indices, NOT device-dependent spread groups. A spread has two anchors."""
    count=sum(2 if p.get('spread') else 1 for p in pages)
    pos=0; out=[]
    for page in pages:
        n=2 if page.get('spread') else 1
        if recipe.get('mode')=='gradient':
            colors=[color_at(recipe['stops'],(pos+k)/max(1,count-1)) for k in range(n)]
        else:colors=[base]*n
        out.append(colors);pos+=n
    return out
