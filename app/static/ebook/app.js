'use strict';
const $=id=>document.getElementById(id), esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let me, books=[], book=null, selected=0, dirty=false, saveTimer, saving=null, busy=false;
let readData=null, shareKey=null, readIndex=0, zoom=1, pan={x:0,y:0}, layout='auto', groups=[];
const imageURL=(a,thumb=false,share=null)=>`/ebook/image/${encodeURIComponent(a)}/?${new URLSearchParams({...(thumb?{thumb:'1'}:{}),...(share?{share}:{})})}`;
function toast(msg){$('toast').textContent=msg;$('toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('toast').hidden=true,4500);}
async function api(url,method='GET',body){let opt={method,headers:{}};if(body instanceof FormData)opt.body=body;else if(body!==undefined){opt.body=JSON.stringify(body);opt.headers['Content-Type']='application/json';}const csrf=document.cookie.split('; ').find(s=>s.startsWith('ebook_csrf='));if(csrf)opt.headers['X-CSRFToken']=decodeURIComponent(csrf.slice(11));const r=await fetch('/ebook/api/'+url,opt);const j=await r.json().catch(()=>({error:'服务响应异常'}));if(r.status===401){location.href=studioLoginEntry();throw Error('请重新登录');}if(!r.ok){const e=Error(j.error||`请求失败 ${r.status}`);e.status=r.status;e.code=j.code;throw e;}return j;}
const safe=fn=>async(...args)=>{try{await fn(...args);}catch(e){toast(e.message);}};
function bind(id,fn){$(id).onclick=safe(fn);}
function date(s){return s?new Date(s).toLocaleString('zh-CN'):'首次创建后开始计时';}
function show(id){['shelf','editor'].forEach(x=>$(x).hidden=x!==id);}
async function loadShelf(){
  await flush();
  me=await api('me/');
  books=(await api('books/')).books;
  $('admin').hidden=!me.admin;
  window.EBookIdentity.render(me);
  $('shelfIntro').textContent=me.can_create_books
    ? '制作和管理企业介绍、产品目录与案例画册。'
    : '在这里重读画册。创作申请通过后即可制作画册。';
  $('create').hidden=me.can_create_books!==true;
  $('materialLibrary').hidden=!me.can_create_books;
  $('creatorApply').hidden=Boolean(me.can_create_books||me.super_admin);
  $('quota').hidden=!me.can_create_books;
  if(me.can_create_books){
    const c=me.capacity;
    $('quota').textContent=`${c.code==='trial'?'限时创作权限':c.code+'级权限'} · ${me.usage.books}/${c.books} 本 · ${me.usage.pages}/${c.pages} 页 · ${date(c.expires_at)}${!c.active?' · 已冻结':!me.usable?' · 已超容量，请删减或升级':''}`;
  }
  show('shelf');
  renderCards();
}
function renderCards(){
  publicationReview.shelf();
  const q=$('search').value.trim();
  const list=books.filter(b=>b.title.includes(q));
  $('bookcount').textContent=books.length;
  $('cards').innerHTML=list.length?list.map(b=>{
    const creator=b.owned&&me.can_create_books;
    const held=creator&&b.held_publication&&b.review_status!=='pending';
    const mayShare=publicationReview.shareable(b)&&me.usable;
    return `<article class="card">
      <button class="cover" data-read="${b.id}" aria-label="阅读 ${esc(b.title)}">${b.cover?`<img src="${esc(b.cover)}" alt="${esc(b.title)}">`:(creator?'＋ 导入成书':'暂无封面')}</button>
      <h3>${esc(b.title)}</h3>
      <div class="meta">${b.pages.reduce((n,p)=>n+(p.spread?2:1),0)} 页 · ${publicationReview.label(b)}</div>
      ${creator && b.review_status==='rejected'?'<div class="meta" role="status">所发布的内容含有违规信息，请修改后重新提交。</div>':''}
      ${creator?`<div class="actions">
        ${held?`<button data-held="${b.id}" ${me.usable?'':'disabled'}>补审原发布版</button>`:''}
        <button data-edit="${b.id}">编辑</button>
        <button data-share="${b.id}" ${mayShare?'':'disabled'}>${publicationReview.previous(b)?'分享旧版':'分享'}</button>
        <button data-delete="${b.id}">删除</button>
      </div>`:''}
    </article>`;
  }).join(''):'<div class="empty">书架还很安静</div>';
  $('cards').querySelectorAll('[data-held]').forEach(el=>el.onclick=safe(()=>publicationReview.submitHeld(el)));
$('cards').querySelectorAll('[data-edit]').forEach(el=>el.onclick=safe(()=>openEditor(el.dataset.edit)));
$('cards').querySelectorAll('[data-read]').forEach(el=>el.onclick=safe(()=>{const b=books.find(x=>x.id===el.dataset.read);if(!b.owned){location.assign('/ebook/read/'+b.share+'/');return;}if(!me.usable)throw Error('当前已冻结，请联系超级管理员开通权限');if(publicationReview.shareable(b))return openPublic(b.share);return openReader(b,null);}));
$('cards').querySelectorAll('[data-share]').forEach(el=>el.onclick=()=>showShare(books.find(x=>x.id===el.dataset.share)));
$('cards').querySelectorAll('[data-delete]').forEach(el=>el.onclick=safe(async()=>{const b=books.find(x=>x.id===el.dataset.delete);if(!await window.EBookDialogs.confirm(`确定删除“${b.title}”？原分享链接将失效。`))return;await api(`books/${b.id}/`,'DELETE',{revision:b.revision});await loadShelf();}));}
async function openEditor(id){await flush();me=await api('me/');if(!me.can_create_books)throw Error('创作申请通过后即可编辑画册');if(!me.capacity.active)throw Error('使用期限已到，请联系超级管理员续期');book=await api(`books/${id}/`);selected=0;dirty=false;show('editor');renderEditor();}
function lock(on){busy=on;$('editor').querySelectorAll('input,select,button').forEach(el=>el.disabled=on);if(!on)publicationReview.render();}
function renderEditor(){if(!book)return;publicationReview.render();$('title').value=book.title;$('shareDescription').value=book.settings.description||'';['theme','effect','ratio'].forEach(k=>$(k).value=book.settings[k]);$('saveState').textContent='已保存';renderPages();renderPage();}
function renderPages(){$('pages').innerHTML=book.pages.map((p,i)=>`<button class="pageItem ${i===selected?'selected':''}" data-index="${i}"><img src="${esc(imageURL(p.asset,true))}" alt=""><small>${i+1}${p.spread?' · 跨页':''} ${esc(p.title)}</small></button>`).join('');$('pages').querySelectorAll('button').forEach(el=>el.onclick=()=>{selected=Number(el.dataset.index);renderPages();renderPage();});}
function ratio(){const [w,h]=(book?.settings.ratio||'3:4').split(':').map(Number);return w/h;}
function renderPage(){const p=book?.pages[selected];$('pageSettings').hidden=!p;$('pageCanvas').hidden=!p;$('emptyCanvas').hidden=!!p;if(!p)return;const area=$('pageCanvas').parentElement;const ar=ratio()*(p.spread?2:1);const width=Math.min(area.clientWidth-40,(Math.min(innerHeight*.65,area.clientHeight-40))*ar);$('pageCanvas').style.width=Math.max(100,width)+'px';$('pageCanvas').style.height=Math.max(100,width)/ar+'px';$('pageCanvas').innerHTML=`<img src="${esc(imageURL(p.asset))}" style="object-fit:${p.fit};object-position:${p.focal_x}% ${p.focal_y}%" alt="${esc(p.title)}">`;$('pageTitle').value=p.title;$('spread').checked=p.spread;$('fit').value=p.fit;$('focalX').value=p.focal_x;$('focalY').value=p.focal_y;}
function changed(){dirty=true;$('saveState').textContent='待保存…';clearTimeout(saveTimer);saveTimer=setTimeout(()=>safe(flush)(),900);}
async function flush(){clearTimeout(saveTimer);if(saving)await saving;if(!dirty||!book)return;lock(true);$('saveState').textContent='保存中…';saving=(async()=>{try{const updated=await api(`books/${book.id}/`,'PUT',book);book=updated;dirty=false;$('saveState').textContent='已保存';}catch(e){$('saveState').textContent=e.status===409?'另一端已修改；本机输入保留，请先核对':'未保存，请重试或刷新';throw e;}finally{lock(false);saving=null;}})();await saving;}
$('shareDescription').oninput=()=>{if(!busy){book.settings.description=$('shareDescription').value;changed();}};
['title','theme','effect'].forEach(k=>$(k).oninput=()=>{if(busy)return;if(k==='title')book.title=$(k).value;else book.settings[k]=$(k).value;changed();if(k==='ratio')renderPage();});
['pageTitle','spread','fit','focalX','focalY'].forEach(k=>$(k).oninput=()=>{const p=book?.pages[selected];if(!p||busy)return;if(k==='pageTitle')p.title=$(k).value;else if(k==='spread')p.spread=$(k).checked;else if(k==='fit')p.fit=$(k).value;else p[k==='focalX'?'focal_x':'focal_y']=Number($(k).value);changed();renderPages();if(k!=='pageTitle')renderPage();});
bind('create',async()=>{if(!me?.can_create_books)return;const title=await window.EBookDialogs.text('创建画册','我的画册','画册名称','创建');if(!title?.trim())return;const b=await api('books/','POST',{title});await openEditor(b.id);});
bind('back',loadShelf);bind('library',loadShelf);bind('logout',async()=>{await flush();await api('logout/','POST',{});location.href=studioLoginEntry();});
$('search').oninput=renderCards;
$('upload').onchange=safe(async e=>{const files=[...e.target.files];await flush();lock(true);try{for(let i=0;i<files.length;i++){toast(`导入并转换 ${i+1}/${files.length}：${files[i].name}`);const f=new FormData();f.append('file',files[i]);f.append('revision',book.revision);book=await api(`books/${book.id}/upload/`,'POST',f);selected=book.pages.length-1;renderEditor();}toast('书页已导入');}finally{lock(false);$('upload').value='';renderEditor();}});
for(const [id,dir] of [['up',-1],['down',1]])bind(id,()=>{const to=selected+dir;if(to<0||to>=book.pages.length)return;[book.pages[selected],book.pages[to]]=[book.pages[to],book.pages[selected]];selected=to;changed();renderPages();renderPage();});
bind('deletePage',async()=>{if(!book.pages[selected]||!await window.EBookDialogs.confirm('删除当前页面？已发布版本在再次发布前保持不变。'))return;await flush();book=await api(`books/${book.id}/pages/${book.pages[selected].id}/`,'DELETE',{revision:book.revision});selected=Math.max(0,Math.min(selected,book.pages.length-1));renderEditor();});
bind('publish',()=>toast('成书规则尚未就绪，请刷新后重试'));
bind('unpublish',publicationReview.revoke);
bind('preview',async()=>{await flush();openReader(book,null);});bind('share',()=>showShare(book));
function showShare(item){
  if(!me||!$('shareDialog'))return;
  if(!publicationReview.shareable(item)){toast('画册审核通过并发布后才可分享');return;}
  const b={share:item.share};
  shareInMiniapp(b,()=>{
    $('shareUrl').value=location.origin+'/ebook/read/'+b.share+'/';
    $('shareDialog').showModal();
  });
}
if($('shareDialog')){
  bind('copyUrl',async()=>{const copied=await window.EBookDialogs.copy($('shareUrl'));toast(copied?'链接已复制':'请长按选中的链接复制');});
  bind('closeShare',()=>$('shareDialog').close());
}
async function openPublic(key){const d=await api(`read/${key}/`);openReader(d,key);
 if(location.pathname==='/ebook/read/'+key+'/') document.dispatchEvent(new Event('ebook:public-reader-ready'));
 const page = location.pathname === '/ebook/read/'+key+'/' && location.hash.match(/^#page=(\d+)$/);
 if(page){
   readIndex=Math.min(d.pages.length-1,Number(page[1]));
   renderReader();
 }
}
function openReader(d,key){if(!d.pages.length)throw Error('请先导入书页');readData=d;shareKey=key;readIndex=0;zoom=1;pan={x:0,y:0};layout='auto';$('reader').hidden=false;$('readTitle').textContent=d.title;$('toc').hidden=true;$('toc').innerHTML=d.pages.map((p,i)=>p.title?`<button data-jump="${i}">${esc(p.title)}</button>`:'').join('')||'<p>暂未设置目录</p>';$('toc').querySelectorAll('[data-jump]').forEach(el=>el.onclick=()=>{readIndex=Number(el.dataset.jump);$('toc').hidden=true;renderReader();});renderReader();}
function buildGroups(double){let result=[],i=0;while(i<readData.pages.length){const p=readData.pages[i];if(p.spread||!double||i===0){result.push([i]);i++;}else if(i+1<readData.pages.length&&!readData.pages[i+1].spread){result.push([i,i+1]);i+=2;}else{result.push([i]);i++;}}return result;}
function renderReader(){if(!readData||$('reader').hidden)return;const viewport=$('readViewport');const [rw,rh]=readData.settings.ratio.split(':').map(Number),ar=rw/rh;const double=layout==='double'||(layout==='auto'&&viewport.clientWidth>=700&&viewport.clientWidth>viewport.clientHeight*1.12);groups=buildGroups(double);const g=groups.find(x=>x.includes(readIndex))||groups[0];readIndex=g[0];const spread=readData.pages[g[0]].spread;const slots=spread||double?2:1;const width=Math.min(viewport.clientWidth-28,(viewport.clientHeight-25)*ar*slots);const height=width/(ar*slots);const colors={ivory:'#e7e8e1',night:'#1d2428',sage:'#cbd6c8',rose:'#ebd9d9',ocean:'#cedfe8',gold:'#e1d4ba'};$('reader').style.background=colors[readData.settings.theme]||colors.ivory;const stage=$('readStage');stage.style.width=width+'px';stage.style.height=height+'px';stage.innerHTML=g.map(i=>{const p=readData.pages[i];return `<img draggable="false" alt="${esc(p.title||'书页')}" src="${esc(imageURL(p.asset,false,shareKey))}" style="width:${spread?width:width/slots}px;object-fit:${p.fit};object-position:${p.focal_x}% ${p.focal_y}%">`;}).join('')+(double&&!spread&&g.length===1?`<div class="blank" style="width:${width/2}px"></div>`:'');zoom=1;pan={x:0,y:0};transform();let start=1;for(let i=0;i<g[0];i++)start+=readData.pages[i].spread?2:1;const amount=g.reduce((n,i)=>n+(readData.pages[i].spread?2:1),0),total=readData.pages.reduce((n,p)=>n+(p.spread?2:1),0);$('readProgress').textContent=`${start}${amount>1?'–'+(start+amount-1):''} / ${total}`;$('prev').disabled=groups[0]===g;$('next').disabled=groups[groups.length-1]===g;$('readHint').textContent=spread&&!double?'跨页完整显示 · 横屏查看更清晰 · 双指可放大':'左右滑动翻页 · 双指放大查看';$('layoutToggle').textContent={auto:'自动单双页',single:'强制单页',double:'强制双页'}[layout];if(!matchMedia('(prefers-reduced-motion: reduce)').matches){if(readData.settings.effect==='fade')stage.animate([{opacity:.2},{opacity:1}],{duration:260});else if(readData.settings.effect==='slide')stage.animate([{opacity:.4,translate:'18px 0'},{opacity:1,translate:'0 0'}],{duration:220});}}
function transform(){$('readStage').style.transform=`translate(${pan.x}px,${pan.y}px) scale(${zoom})`;}
function turn(dir){const at=groups.findIndex(g=>g.includes(readIndex)),g=groups[at+dir];if(g){readIndex=g[0];renderReader();}}
bind('prev',()=>turn(-1));bind('next',()=>turn(1));bind('tocToggle',()=>$('toc').hidden=!$('toc').hidden);bind('zoomIn',()=>{zoom=Math.min(4,zoom+.5);transform();});bind('zoomOut',()=>{zoom=Math.max(1,zoom-.5);if(zoom===1)pan={x:0,y:0};transform();});bind('zoomReset',()=>{zoom=1;pan={x:0,y:0};transform();});bind('layoutToggle',()=>{layout={auto:'single',single:'double',double:'auto'}[layout];renderReader();});bind('closeReader',()=>{if(location.pathname.includes('/read/'))location.href='/ebook/';else $('reader').hidden=true;});
const pointers=new Map();let gesture=null;
$('readViewport').onpointerdown=e=>{e.currentTarget.setPointerCapture(e.pointerId);pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});if(pointers.size===1)gesture={x:e.clientX,y:e.clientY,pan:{...pan},pinch:false};if(pointers.size===2){const a=[...pointers.values()];gesture={...gesture,pinch:true,distance:Math.hypot(a[0].x-a[1].x,a[0].y-a[1].y),zoom};}};
$('readViewport').onpointermove=e=>{if(!pointers.has(e.pointerId))return;pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});if(pointers.size===2){const a=[...pointers.values()];zoom=Math.min(4,Math.max(1,gesture.zoom*Math.hypot(a[0].x-a[1].x,a[0].y-a[1].y)/gesture.distance));transform();}else if(zoom>1&&!gesture.pinch){pan={x:gesture.pan.x+e.clientX-gesture.x,y:gesture.pan.y+e.clientY-gesture.y};transform();}};
$('readViewport').onpointerup=e=>{if(gesture&&!gesture.pinch&&zoom===1&&Math.abs(e.clientX-gesture.x)>60&&Math.abs(e.clientY-gesture.y)<90)turn(e.clientX<gesture.x?1:-1);pointers.delete(e.pointerId);if(!pointers.size)gesture=null;};$('readViewport').onpointercancel=()=>{pointers.clear();gesture=null;};
window.addEventListener('resize',()=>{renderPage();renderReader();});window.addEventListener('keydown',e=>{if(!$('reader').hidden){if(e.key==='ArrowRight')turn(1);if(e.key==='ArrowLeft')turn(-1);}});window.addEventListener('beforeunload',e=>{if(dirty||saving){e.preventDefault();e.returnValue='';}});
bind('accountCenter',async()=>{await flush();location.href='/ebook/profile/';});
bind('admin',async()=>{await flush();location.href='/ebook/console/';});
safe(async()=>{const key=location.pathname.match(/\/read\/([a-f0-9-]+)\//)?.[1];if(key){document.querySelector('header').hidden=true;$('shelf').hidden=true;try{await openPublic(key);}catch(e){$('reader').hidden=true;$('shelf').hidden=false;$('shelf').innerHTML='<div class="empty"><h2>该电子书暂不可访问</h2><p>'+esc(e.message)+'</p><a href="/ebook/">返回我的书架</a></div>';}}else{await loadShelf();const edit=new URLSearchParams(location.search).get('edit');if(edit)await openEditor(edit);}})();

function studioLoginEntry() {
  const embedded = document.querySelector('meta[name="ebook-miniapp-workbench"]')
    || new URLSearchParams(location.search).get('miniapp') === '1';
  return embedded ? '/ebook/?miniapp=1&login=1' : '/ebook/?login=1';
}
