/* BF1: one source sequence, two presentation layouts. Identical Web/mini-program source.
 * Generated leaves exist ONLY in this view model: no Asset/Page rows, quota or file changes.
 */
(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory();else root.EBookStructure=factory();})(typeof window!=='undefined'?window:this,function(){
'use strict';
const BUILD='BF1-20260919';
function binding(value){value=value||{};return {version:1,blank_front:value.blank_front===true,blank_back:value.blank_back===true};}
function mode(device,width,height){return device==='desktop'||Number(width)>Number(height)?'double':'single';}
function webDevice(nav){nav=nav||{};const ua=String(nav.userAgent||'');return /Android|iPhone|iPad|iPod|Mobile/i.test(ua)||(/Macintosh/i.test(ua)&&Number(nav.maxTouchPoints)>1)?'mobile':'desktop';}
function miniDevice(info){return /^(windows|mac|linux)$/i.test(String((info||{}).platform||''))?'desktop':'mobile';}
function plan(pages,settings){
 pages=Array.isArray(pages)?pages:[];const config=binding(settings&&settings.binding),blanks=[],faces=[],double=[],single=[];
 let serial=0;
 function source(index,part,role){const p=pages[index];return {key:'source:'+String(p.id||index)+':'+part,sourceId:String(p.id||index),sourceIndex:index,part,generated:false,role:role||'body',spread:!!p.spread};}
 function blank(reason){const f={key:'system:'+reason+':'+(++serial),sourceId:null,sourceIndex:null,part:'full',generated:true,role:reason,reason,spread:false};blanks.push(f);return f;}
 pages.forEach((p,i)=>single.push({key:'single:'+String(p.id||i),kind:'single',faces:[source(i,'full',i===0?'cover':i===pages.length-1?'back':'body')]}));
 if(!pages.length)return {build:BUILD,config,pages,faces,double,single,blanks,uploaded:0,contentUnits:0,physicalUnits:0};
 const front=source(0,'full','cover');double.push({key:'closed:front',kind:'closed_front',faces:[front]});faces.push(front);
 // Legacy one-image publications remain readable, without inventing a second source image.
 if(pages.length===1)return {build:BUILD,config,pages,faces,double,single,blanks,uploaded:1,contentUnits:pages[0].spread?2:1,physicalUnits:1};
 let inside=[];
 if(config.blank_front)inside.push(blank('blank_front'));
 for(let i=1;i<pages.length-1;i++){
  if(pages[i].spread){
   // A spread must occupy left+right of the SAME opening; never split source storage.
   if(inside.length%2)inside.push(blank('pair_before_spread'));
   inside.push(source(i,'left'),source(i,'right'));
  }else inside.push(source(i,'full'));
 }
 if(config.blank_back){
  if(inside.length%2===0)inside.push(blank(inside.length?'pair_before_back':'blank_front'));
  inside.push(blank('blank_back'));
 }else if(!inside.length){
  // Two uploaded covers still have two real inside faces; portrait skips them.
  inside=[blank('blank_front'),blank('blank_back')];
 }else if(inside.length===1&&inside[0].generated){inside.push(blank('blank_back'));}
 else if(inside.length%2){
  // Keep the last uploaded interior in the inside-back position. Insert, never replace it.
  inside.splice(inside.length-1,0,blank('pair_before_last'));
 }
 inside[0].role='inside_front';inside[inside.length-1].role='inside_back';
 for(let i=0;i<inside.length;i+=2){double.push({key:'open:'+inside[i].key+'|'+inside[i+1].key,kind:'open',faces:inside.slice(i,i+2)});}
 faces.push.apply(faces,inside);const back=source(pages.length-1,'full','back');faces.push(back);double.push({key:'closed:back',kind:'closed_back',faces:[back]});
 faces.forEach((f,i)=>{f.physicalIndex=i;});
 return {build:BUILD,config,pages,faces,double,single,blanks,uploaded:pages.length,contentUnits:pages.reduce((n,p)=>n+(p.spread?2:1),0),physicalUnits:faces.length};
}
function sourceIndices(group){return [...new Set((group&&group.faces||[]).filter(f=>!f.generated).map(f=>f.sourceIndex))];}
function locate(groups,anchor,key){let at=key?groups.findIndex(g=>g.key===key):-1;if(at<0)at=groups.findIndex(g=>sourceIndices(g).includes(anchor));return at<0?0:at;}
function anchor(groups,index,fallback,dir){const ids=sourceIndices(groups[index]);if(ids.length)return dir<0?ids[ids.length-1]:ids[0];for(let k=1;k<groups.length;k++){for(const i of [index+(dir<0?-k:k),index+(dir<0?k:-k)]){const a=sourceIndices(groups[i]);if(a.length)return a[0];}}return fallback||0;}
function slots(group){if(!group)return [null,null];if(group.kind==='closed_front')return [null,group.faces[0]];if(group.kind==='closed_back')return [group.faces[0],null];return [group.faces[0]||null,group.faces[1]||null];}
function offset(group,pw){return group.kind==='closed_front'?-pw/2:group.kind==='closed_back'?pw/2:0;}
function geometry(p,group,mode,width,height,ratio){
 const ar=Number(ratio)>0?Number(ratio):.75,maxW=Math.max(1,width-40),maxH=Math.max(1,height-34);
 if(mode==='double'){
  const pw=Math.min(maxW/2,maxH*ar),h=pw/ar;return {pageWidth:pw,width:pw*2,height:h,offset:offset(group,pw),closed:group.kind!=='open',visibleWidth:group.kind==='open'?pw*2:pw};
 }
 const f=group.faces[0],units=f&&p.pages[f.sourceIndex].spread?2:1,w=Math.min(maxW,maxH*ar*units);return {pageWidth:w,width:w,height:w/(ar*units),offset:0,closed:false,visibleWidth:w};
}
function transition(from,to,mode,dir){
 if(mode==='single')return {front:from.faces[0],back:null,base:[to.faces[0]],movingSide:dir>0?'right':'left',origin:dir>0?'left center':'right center',angle:dir>0?-180:180};
 const a=slots(from),b=slots(to);return dir>0?{front:a[1],back:b[0],base:[a[0],b[1]],movingSide:'right',origin:'left center',angle:-180}:{front:a[0],back:b[1],base:[b[0],a[1]],movingSide:'left',origin:'right center',angle:180};
}
function roleName(face){if(!face)return '';if(face.generated)return {'blank_front':'纯白封二','blank_back':'纯白封三','pair_before_spread':'跨页配对留白','pair_before_last':'末组配对留白','pair_before_back':'封三配对留白'}[face.reason]||'系统留白';return {cover:'封面',back:'封底',inside_front:'封二位置',inside_back:'封三位置',body:'正文'}[face.role]||'正文';}
function label(group,plan,mode){if(!group)return '0 / 0';if(mode==='single'){const f=group.faces[0];return '图片 '+(f.sourceIndex+1)+' / '+plan.uploaded+(plan.pages[f.sourceIndex].spread?' · 跨页图完整显示':'');}if(group.kind==='closed_front')return '封面 · 合上的书';if(group.kind==='closed_back')return '封底 · 合上的书';return group.faces.map(f=>f.generated?roleName(f):'图'+(f.sourceIndex+1)+(f.part==='left'?'左半':f.part==='right'?'右半':'')).join(' │ ');}
function description(p){
 const lines=['首图封面、末图封底；第二图可直接作封二，倒数第二图可直接作封三。','电脑与手机横屏按书脊双页翻阅；手机竖屏按上传图片顺序阅读。','系统留白竖屏跳过；你上传的白色图片保留。'];
 if(p.uploaded<2)lines.push('请至少准备封面与封底两张图片；不要求上传数量为偶数。');
 lines.push('上传 '+p.uploaded+' 张，内容容量 '+p.contentUnits+' 页；双页排版 '+p.physicalUnits+' 面，含 '+p.blanks.length+' 面系统留白（不新增容量占用）。');
 const spreadCover=p.pages.length&&(p.pages[0].spread||p.pages[p.pages.length-1].spread);if(spreadCover)lines.push('首尾跨页图片在封皮单面内完整缩放，不改源图及原容量计数。');
 return lines.join('\n');
}
return {BUILD,binding,mode,webDevice,miniDevice,plan,sourceIndices,locate,anchor,slots,offset,geometry,transition,roleName,label,description};
});
