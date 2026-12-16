/* ER1 shared appearance contract. Identical source shipped to Web and mini-program. */
(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory();else root.EBookDesign=factory();})(typeof window!=='undefined'?window:this,function(){
'use strict';
const BUILD='ER1-20260919';
const palettes=[{code:'ivory',name:'暖白米金',color:'#e8dfca'},{code:'sage',name:'雾青松绿',color:'#91b0a2'},{code:'blue',name:'深海靛蓝',color:'#416389'},{code:'rose',name:'玫瑰烟紫',color:'#b18b9f'},{code:'graphite',name:'玄黑鎏金',color:'#343a44'}];
const styles=[['paper','手工纸艺'],['ink','水墨留白'],['watercolor','水彩晕染'],['oil','油画肌理'],['etching','版画刻纹'],['botanical','植物线描'],['marble','大理石纹'],['silk','丝绸流光'],['geometric','几何抽象'],['deco','装饰艺术'],['fluid','流体艺术'],['cosmos','数字星云']].map(x=>({code:x[0],name:x[1]}));
const effects=[{code:'slide',name:'平滑滑动'},{code:'fade',name:'淡入淡出'},{code:'book',name:'立体硬页翻转'},{code:'lift',name:'纸页掀起'},{code:'none',name:'直接切换'}];
const ratios=['3:4','4:3','1:1','9:16','16:9','2:3','3:2'];
const hex=/^#[0-9a-f]{6}$/i;
function clone(x){return JSON.parse(JSON.stringify(x));}
function gcd(a,b){while(b){const r=a%b;a=b;b=r;}return a;}
function ratio(w,h){
 if(h===undefined){const p=String(w).replace(/：/g,':').replace(/ /g,'').split(':');if(p.length!==2)throw Error('比例格式应为宽:高');w=p[0];h=p[1];}
 w=String(w).trim();h=String(h).trim();const re=/^\d{1,11}(?:\.\d{1,4})?$/;
 if(!re.test(w)||!re.test(h))throw Error('宽高须为正数且使用相同单位');
 const m=Math.max((w.split('.')[1]||'').length,(h.split('.')[1]||'').length);const scale=Math.pow(10,m);
 let a=Math.round(Number(w)*scale),b=Math.round(Number(h)*scale);
 if(!a||!b||a/b<1/20||a/b>20)throw Error('宽高比须在1:20至20:1之间');
 const d=gcd(a,b);if(a/d>99999999999||b/d>99999999999)throw Error('比例精度过高，请减少小数位');return String(a/d)+':'+String(b/d);
}
function aspect(value){try{const p=ratio(value).split(':');return Number(p[0])/Number(p[1]);}catch(e){return .75;}}
function normalize(s){s=clone(s||{});s.ratio=ratio(s.ratio||'3:4');s.effect=effects.some(x=>x.code===s.effect)?s.effect:'slide';s.theme=s.theme||'ivory';s.schema_version=2;s.background=s.background||{mode:'none'};return s;}
function choose(asset,old){old=old||{};return {mode:old.mode==='gradient'?'gradient':'fixed',asset:asset.id,scope:old.scope||'scene',padding:old.padding||0,tint:old.tint === undefined ? 0.18 : old.tint,stops:old.stops||[{at:0,color:asset.color},{at:1,color:palettes[2].color}]};}
function oklab(v){const c=[1,3,5].map(i=>parseInt(v.slice(i,i+2),16)/255).map(x=>x<=.04045?x/12.92:Math.pow((x+.055)/1.055,2.4));const r=c[0],g=c[1],b=c[2];const l=Math.cbrt(.4122214708*r+.5363325363*g+.0514459929*b),m=Math.cbrt(.2119034982*r+.6806995451*g+.1073969566*b),s=Math.cbrt(.0883024619*r+.2817188376*g+.6299787005*b);return [.2104542553*l+.793617785*m-.0040720468*s,1.9779984951*l-2.428592205*m+.4505937099*s,.0259040371*l+.7827717662*m-.808675766*s];}
function rgb(lab){const L=lab[0],a=lab[1],b=lab[2],l=Math.pow(L+.3963377774*a+.2158037573*b,3),m=Math.pow(L-.1055613458*a-.0638541728*b,3),s=Math.pow(L-.0894841775*a-1.291485548*b,3);return '#'+[4.0767416621*l-3.3077115913*m+.2309699292*s,-1.2684380046*l+2.6097574011*m-.3413193965*s,-.0041960863*l-.7034186147*m+1.707614701*s].map(x=>{x=x<=.0031308?12.92*x:1.055*Math.pow(x,1/2.4)-.055;return Math.max(0,Math.min(255,Math.floor(x*255+.5))).toString(16).padStart(2,'0');}).join('');}
function colorAt(stops,t){if(t<=0)return stops[0].color;if(t>=1)return stops[stops.length-1].color;for(let i=1;i<stops.length;i++){let lo=stops[i-1],hi=stops[i];if(lo.at<=t&&t<=hi.at){let u=(t-lo.at)/(hi.at-lo.at);u=u*u*(3-2*u);let a=oklab(lo.color),b=oklab(hi.color);return rgb(a.map((v,k)=>v+(b[k]-v)*u));}}return stops[stops.length-1].color;}
function colors(recipe,pages,base){const total=pages.reduce((n,p)=>n+(p.spread?2:1),0);let k=0;return pages.map(p=>{const n=p.spread?2:1;const row=Array.from({length:n},(_,i)=>recipe.mode==='gradient'?colorAt(recipe.stops,(k+i)/Math.max(1,total-1)):base);k+=n;return row;});}
function render(recipe,meta,pages){if(!recipe||recipe.mode==='none'||!meta||!meta.image_url)return {mode:'none'};return Object.assign({},meta,recipe,{colors:colors(recipe,pages,meta.base_color||meta.color||'#e8dfca')});}
function visual(bg,index,place){
 if(!bg||bg.mode==='none'||!(bg.scope===place||bg.scope==='both'))return null;
 const cs=(bg.colors&&bg.colors[index])||[bg.base_color||'#e8dfca'];const left=hex.test(cs[0])?cs[0]:'#e8dfca',right=hex.test(cs[cs.length-1])?cs[cs.length-1]:left;
 const paint='linear-gradient(90deg,'+left+','+right+')';
 const tintable=bg.mode==='gradient'&&bg.tintable&&bg.texture_url;
 return {base:paint,image:tintable?bg.texture_url:bg.image_url,overlay:bg.mode==='gradient'&&!tintable?Number(bg.tint||0):0,padding:Number(bg.padding||0)};
}
function group(bg,indices){if(!bg||bg.mode==='none'||!bg.colors||!indices.length)return bg;const a=bg.colors[indices[0]],z=bg.colors[indices[indices.length-1]];return Object.assign({},bg,{colors:[[a[0],z[z.length-1]]]});}
function css(bg,index,place){const v=visual(bg,index,place);if(!v)return '';const url=String(v.image||'').replace(/["'()\\\s]/g,c=>'%'+c.charCodeAt(0).toString(16));let layers=[];if(v.overlay){const cs=(bg.colors&&bg.colors[index])||[bg.base_color];function rgba(c){return 'rgba('+[1,3,5].map(i=>parseInt(c.slice(i,i+2),16)).join(',')+','+v.overlay+')';}layers.push('linear-gradient(90deg,'+rgba(cs[0])+','+rgba(cs[cs.length-1])+')');}if(url)layers.push('url("'+url+'")');layers.push(v.base);return 'background-image:'+layers.join(',')+';background-size:cover;background-position:center;';}
return {BUILD,palettes,styles,effects,ratios,clone,ratio,aspect,normalize,choose,colorAt,colors,render,visual,css,group};
});
