/* BF1 reader: only a physical leaf rotates. The 2-page frame NEVER rotates. */
(function(){
'use strict';
const F=window.EBookStructure,D=window.EBookDesign;
const pageSound = new Audio(new URL('page-turn.mp3', document.currentScript.src).href);
pageSound.preload = 'auto';
let current=null,cursor=null,active=null,epoch=0,lastAnchor=null;
function element(tag,cls){const x=document.createElement(tag);x.className=cls;return x;}
function clearMotion(){epoch++;if(active){active.animations.forEach(a=>a.cancel());clearTimeout(active.timer);active=null;}turning=false;}
function environment(){return F.mode(F.webDevice(navigator),innerWidth,innerHeight);}
function state(){
 if(readIndex!==lastAnchor)cursor=null;
 const p=F.plan(readData.pages,readData.settings),m=environment(),list=p[m];
 const index=F.locate(list,readIndex,cursor&&cursor.mode===m?cursor.key:null),g=list[index];
 const v=$('readViewport'),geo=F.geometry(p,g,m,v.clientWidth,v.clientHeight,D.aspect(readData.settings.ratio));
 return {p,mode:m,list,index,g,geo,bg:D.render(readData.settings.background,readData.background_render,readData.pages)};
}
function faceNode(face,width,height,s){
 if(!face)return null;
 const box=element('div','bf-page'+(face.generated?' bf-system-white':''));box.style.width=width+'px';box.style.height=height+'px';box.dataset.leaf=face.key;box.dataset.role=face.role;
 if(face.generated){box.setAttribute('aria-label',F.roleName(face));return box;}
 box.dataset.sourceIndex=face.sourceIndex;
 const p=readData.pages[face.sourceIndex],split=face.part==='left'||face.part==='right',surface=element('div','bf-surface'),sw=split?width*2:width;
 surface.style.cssText='width:'+sw+'px;height:'+height+'px;left:'+(face.part==='right'?-width:0)+'px;'+D.css(s.bg,face.sourceIndex,'page');
 const visual=D.visual(s.bg,face.sourceIndex,'page'),inset=element('div','bf-inset');inset.style.inset=(visual?visual.padding:0)+'%';
 const img=document.createElement('img');img.draggable=false;img.alt=p.title||('图片 '+(face.sourceIndex+1));img.src=imageURL(p.asset,false,shareKey);img.style.objectFit=(p.spread&&!split&&s.mode==='double')?'contain':p.fit;img.style.objectPosition=p.focal_x+'% '+p.focal_y+'%';
 img.onerror=()=>{const note=element('button','bf-image-error');note.type='button';note.textContent='图片未加载，点击重试';note.onclick=e=>{e.stopPropagation();note.remove();img.src=imageURL(p.asset,false,shareKey)+'&retry='+Date.now();};if(!inset.querySelector('button'))inset.appendChild(note);};
 inset.appendChild(img);surface.appendChild(inset);box.appendChild(surface);return box;
}
function positionFace(face,side,s,frame,extra){
 if(!face)return null;const pw=s.geo.pageWidth,box=faceNode(face,s.mode==='double'?pw:s.geo.width,s.geo.height,s);box.style.left=(s.mode==='double'&&side===1?pw:0)+'px';
 if(extra)box.classList.add(extra);frame.appendChild(box);return box;
}
function makeFrame(s,base){
 const frame=element('div','bf-spread'+(s.mode==='double'?' bf-double':' bf-single'));
 frame.style.cssText='width:'+s.geo.width+'px;height:'+s.geo.height+'px;transform:translateX('+s.geo.offset+'px)';
 (base|| (s.mode==='double'?F.slots(s.g):s.g.faces)).forEach((f,i)=>positionFace(f,i,s,frame));
 if(!base&&s.mode==='double'){
  if(s.geo.closed){frame.classList.add('bf-closed',s.g.kind==='closed_front'?'bf-front-cover':'bf-back-cover');}
  else {const spine=element('div','bf-spine');spine.style.left=s.geo.pageWidth+'px';frame.appendChild(spine);}
 }
 return frame;
}
function prefetch(s){const ids=new Set();[s.index-1,s.index,s.index+1].forEach(i=>F.sourceIndices(s.list[i]).forEach(j=>ids.add(j)));ids.forEach(i=>{const img=new Image();img.src=imageURL(readData.pages[i].asset,false,shareKey);});}
function render(){
 if(!readData||$('reader').hidden||!readData.pages.length)return;
 clearMotion();const s=state();current=s;lastAnchor=readIndex;cursor={mode:s.mode,key:s.g.key};groups=s.list.map(g=>F.sourceIndices(g));
 const indices=F.sourceIndices(s.g),sceneIndex=indices.length?indices:[readIndex];$('readViewport').style.cssText=D.css(D.group(s.bg,sceneIndex),0,'scene');
 const colors={ivory:'#e7e8e1',night:'#1d2428',sage:'#cbd6c8',rose:'#ebd9d9',ocean:'#cedfe8',gold:'#e1d4ba'};$('reader').style.backgroundColor=colors[readData.settings.theme]||colors.ivory;
 const stage=$('readStage');stage.className='bf-stage';stage.style.width=s.geo.width+'px';stage.style.height=s.geo.height+'px';stage.replaceChildren(makeFrame(s));
 zoom=1;pan={x:0,y:0};transform();
 $('readProgress').textContent=F.label(s.g,s.p,s.mode);$('prev').disabled=s.index===0;$('next').disabled=s.index===s.list.length-1;
 $('layoutToggle').textContent=s.mode==='double'?'双页书本':'竖屏单页';$('layoutToggle').onclick=null;
 $('readHint').textContent=s.mode==='single'?'系统留白已跳过 · 上传白图照常显示 · 横屏双页':'封面封底独立合书 · 以中缝翻页 · 系统留白不增加内容容量';
 prefetch(s);
}
function setTarget(s,index){const g=s.list[index];readIndex=F.anchor(s.list,index,readIndex,index>s.index?1:-1);cursor={mode:s.mode,key:g.key};lastAnchor=readIndex;}
const oldOpen=openReader;
openReader=function(d,key){clearMotion();cursor=null;current=null;oldOpen(d,key);};
renderReader=render;
turn=function(dir){
 if(turning||!current||!readData)return;dir=dir>0?1:-1;const s=current,at=s.index+dir,to=s.list[at];if(!to)return;
 pageSound.currentTime = 0;
 pageSound.play().catch(() => {});
 const effect=readData.settings.effect,animate=['book','lift'].includes(effect)&&zoom===1&&typeof $('readStage').animate==='function'&&!matchMedia('(prefers-reduced-motion: reduce)').matches;
 if(!animate){setTarget(s,at);render();const frame=$('readStage').firstElementChild;if(frame&&frame.animate&&['slide','fade'].includes(effect))frame.animate([{opacity:.25},{opacity:1}],{duration:230});return;}
 // All dimensions come from the current layout. Right leaf => origin at its LEFT edge (the spine).
 const tr=F.transition(s.g,to,s.mode,dir);if(!tr.front){setTarget(s,at);render();return;}
 clearMotion();turning=true;const seq=epoch,stage=$('readStage'),frame=makeFrame(s,tr.base);
 const board=element('div','bf-leaf bf-effect-'+effect);const pw=s.mode==='double'?s.geo.pageWidth:s.geo.width;
 board.style.cssText='width:'+pw+'px;height:'+s.geo.height+'px;left:'+(s.mode==='double'&&dir>0?pw:0)+'px;transform-origin:'+tr.origin;
 const front=element('div','bf-leaf-front');front.appendChild(faceNode(tr.front,pw,s.geo.height,s));board.appendChild(front);
 if(tr.back){const back=element('div','bf-leaf-back');back.appendChild(faceNode(tr.back,pw,s.geo.height,s));board.appendChild(back);}
 const shadow=element('div','bf-leaf-shade');front.appendChild(shadow);
 frame.appendChild(board);stage.replaceChildren(frame);
 if(s.mode==='single')frame.classList.add('bf-single-turn');
 const duration=effect==='lift'?760:680,targetOffset=s.mode==='double'?F.offset(to,pw):0;
 const opts={duration,easing:'cubic-bezier(.36,.08,.2,1)',fill:'forwards'};
 // Independent animations: book centering is translation only; one leaf rotates 180 degrees.
 const motion=frame.animate([{transform:'translateX('+s.geo.offset+'px)'},{transform:'translateX('+targetOffset+'px)'}],opts);
 const rotation=board.animate([{transform:'rotateY(0deg)'},{transform:'rotateY('+tr.angle+'deg)'}],opts);
 const finish=()=>{if(seq!==epoch)return;setTarget(s,at);render();};
 active={animations:[motion,rotation],timer:setTimeout(finish,duration+180)};rotation.onfinish=finish;
};
const oldClose=$('closeReader').onclick;$('closeReader').onclick=e=>{clearMotion();if(oldClose)oldClose(e);};
document.addEventListener('visibilitychange',()=>{if(document.hidden&&active){const s=current;clearMotion();if(s)render();}});
// Keep automatic device mode; remove the old manual single/double cycle entirely.
$('layoutToggle').onclick=null;
if(readData&&!$('reader').hidden)render();
})();
