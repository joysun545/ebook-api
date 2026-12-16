/* ER1 enhancement, deliberately extends the existing editor rather than forking identity/auth. */
'use strict';
const Design=window.EBookDesign;
let backgroundMeta=null, backgroundPicker=null, turning=false;
function currentBackground(b){const r=(b.settings||{}).background||{mode:'none'};const m=backgroundMeta&&backgroundMeta.asset===r.asset?backgroundMeta:b.background_render;return Design.render(r,m,b.pages);}
function refreshDesign(){if(!book)return;book.settings=Design.normalize(book.settings);const s=book.settings,b=s.background;
 const preset=Design.ratios.includes(s.ratio);$('ratio').value=preset?s.ratio:'custom';$('customRatio').hidden=preset;
 const pair=s.ratio.split(':');$('ratioWidth').value=pair[0];$('ratioHeight').value=pair[1];$('ratioResult').textContent='实际保存比例：'+s.ratio;
 const meta=currentBackground(book);$('bgSelected').textContent=b.mode==='none'?'未使用背景':(meta.name||'已选背景图片');$('bgOptions').hidden=b.mode==='none';
 if(b.mode!=='none'){$('bgMode').value=b.mode;$('bgScope').value=b.scope;$('bgPadding').value=b.padding||0;$('bgTint').value=Math.round((b.tint === undefined ? 0.18 : b.tint)*100);}
 $('gradientOptions').hidden=b.mode!=='gradient';renderStops();
}
function renderStops(){const b=book?.settings.background;if(!b||b.mode!=='gradient'){$('gradientStops').innerHTML='';return;}
 $('gradientStops').innerHTML=b.stops.map((s,i)=>`<div class="gradientStop"><input data-pos="${i}" type="number" min="0" max="100" step=".1" value="${s.at*100}" ${i===0||i===b.stops.length-1?'disabled':''} aria-label="节点位置百分比"><span>%</span><input data-color="${i}" type="color" value="${s.color}" aria-label="节点颜色"><select data-palette="${i}" aria-label="预置色"><option value="">预置色</option>${Design.palettes.map(p=>`<option value="${p.color}">${p.name}</option>`).join('')}</select>${i>0&&i<b.stops.length-1?`<button data-remove="${i}">移除</button>`:''}</div>`).join('');
 $('addColorStop').hidden=b.stops.length>=5;
 $('gradientStops').querySelectorAll('[data-color]').forEach(el=>el.oninput=()=>{if(busy)return;b.stops[+el.dataset.color].color=el.value;changed();renderPage();});
 $('gradientStops').querySelectorAll('[data-palette]').forEach(el=>el.onchange=()=>{if(busy||!el.value)return;b.stops[+el.dataset.palette].color=el.value;changed();renderStops();renderPage();});
 $('gradientStops').querySelectorAll('[data-pos]').forEach(el=>el.onchange=()=>{if(busy)return;const i=+el.dataset.pos,t=Number(el.value)/100;if(!Number.isFinite(t)||i===0||i===b.stops.length-1||t<=b.stops[i-1].at||t>=b.stops[i+1].at){toast('节点必须在前后节点之间');renderStops();return;}b.stops[i].at=t;changed();renderPage();});
 $('gradientStops').querySelectorAll('[data-remove]').forEach(el=>el.onclick=()=>{if(busy)return;b.stops.splice(+el.dataset.remove,1);changed();renderStops();renderPage();});
}
const previousRenderEditor=renderEditor;
renderEditor=function(){previousRenderEditor();refreshDesign();renderPage();};
const previousOpenEditor=openEditor;
openEditor=async function(id){backgroundMeta=null;await previousOpenEditor(id);};
const previousRenderPages=renderPages;
renderPages=function(){previousRenderPages();if(book)renderStops();};
renderPage=function(){const p=book?.pages[selected];$('pageSettings').hidden=!p;$('pageCanvas').hidden=!p;$('emptyCanvas').hidden=!!p;if(!p)return;
 const area=$('pageCanvas').parentElement,bg=currentBackground(book);area.style.cssText=Design.css(bg,selected,'scene');
 const ar=Design.aspect(book.settings.ratio)*(p.spread?2:1);const width=Math.max(1,Math.min(area.clientWidth-40,Math.min(innerHeight*.65,area.clientHeight-40)*ar));
 const stage=$('pageCanvas');stage.style.cssText=`width:${width}px;height:${width/ar}px;${Design.css(bg,selected,'page')}`;
 const v=Design.visual(bg,selected,'page'),pad=v?v.padding:0;
 stage.innerHTML=`<div class="contentInset" style="inset:${pad}%"><img src="${esc(imageURL(p.asset))}" style="object-fit:${p.fit};object-position:${p.focal_x}% ${p.focal_y}%" alt="${esc(p.title)}"></div>`;
 $('pageTitle').value=p.title;$('spread').checked=p.spread;$('fit').value=p.fit;$('focalX').value=p.focal_x;$('focalY').value=p.focal_y;
};
$('ratio').onchange=()=>{if(!book||busy)return;const val=$('ratio').value;if(val==='custom'){$('customRatio').hidden=false;const pair=book.settings.ratio.split(':');$('ratioWidth').value=pair[0];$('ratioHeight').value=pair[1];return;}book.settings.ratio=Design.ratio(val);changed();refreshDesign();renderPage();};
bind('applyRatio',()=>{if(busy)return;book.settings.ratio=Design.ratio($('ratioWidth').value,$('ratioHeight').value);changed();refreshDesign();renderPage();});
bind('chooseBackground',async()=>{await flush();$('backgroundDialog').showModal();if(!backgroundPicker)backgroundPicker=window.EBookBackgroundLibrary.mount($('backgroundLibrary'),{onPick:safe(async a=>{
 await flush();book.settings.background=Design.choose(a,book.settings.background);backgroundMeta={...a,asset:a.id};$('backgroundDialog').close();changed();refreshDesign();renderPage();})});else backgroundPicker.reload();});
bind('closeBackground',()=>$('backgroundDialog').close());
bind('clearBackground',()=>{if(busy)return;book.settings.background={mode:'none'};backgroundMeta=null;changed();refreshDesign();renderPage();});
$('bgMode').onchange=()=>{if(busy)return;const b=book.settings.background,meta=currentBackground(book);b.mode=$('bgMode').value;if(b.mode==='gradient'&&!b.stops)b.stops=[{at:0,color:meta.base_color||meta.color||'#e8dfca'},{at:1,color:'#416389'}];changed();refreshDesign();renderPage();};
$('bgScope').onchange=()=>{if(busy)return;book.settings.background.scope=$('bgScope').value;changed();renderPage();};
$('bgPadding').onchange=()=>{if(busy)return;const n=Number($('bgPadding').value);if(!Number.isFinite(n)||n<0||n>15){toast('内边距须为0至15%');refreshDesign();return;}book.settings.background.padding=n;changed();renderPage();};
$('bgTint').oninput=()=>{if(busy)return;book.settings.background.tint=Number($('bgTint').value)/100;changed();renderPage();};
bind('addColorStop',()=>{if(busy)return;const a=book.settings.background.stops;if(!a||a.length>=5)return;let i=0;for(let j=1;j<a.length-1;j++)if(a[j+1].at-a[j].at>a[i+1].at-a[i].at)i=j;const at=(a[i].at+a[i+1].at)/2;a.splice(i+1,0,{at,color:Design.colorAt(a,at)});changed();renderStops();renderPage();});
// Reading and spine animation are implemented by book-reader.js (BF1).
if(book){refreshDesign();renderPage();}
