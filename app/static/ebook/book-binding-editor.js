/* Explicit, reversible formation confirmation. No uploaded page is inserted/deleted here. */
(function(){
'use strict';const F=window.EBookStructure;let action='save',working=null;
function summary(){if(!book||!working)return;working.blank_front=$('bindingFront').checked;working.blank_back=$('bindingBack').checked;const p=F.plan(book.pages,{binding:working});$('bindingSummary').textContent=F.description(p);$('bindingRows').innerHTML=p.double.map((g,i)=>'<div class="bf-preview-row"><b>'+ (g.kind==='closed_front'?'合上的封面':g.kind==='closed_back'?'合上的封底':'展开 '+i)+'</b><span>'+g.faces.map(f=>f.generated?F.roleName(f):'图'+(f.sourceIndex+1)+(f.part==='left'?' 左半':f.part==='right'?' 右半':'')+' · '+F.roleName(f)).map(esc).join(' │ ')+'</span></div>').join('');$('bindingAccept').disabled=action==='publish'&&book.pages.length<2;}
async function open(kind){await flush();if(!book)return;if(book.structure_build!==F.BUILD)throw Error('请先完成 BF1 后端部署，防止成书规则保存丢失');action=kind;working=F.binding(book.settings.binding);$('bindingFront').checked=working.blank_front;$('bindingBack').checked=working.blank_back;$('bindingAccept').textContent=kind==='publish'?'确认规则并发布':'保存成书规则';summary();$('bindingDialog').showModal();}
bind('bindingSettings',()=>open('save'));bind('publish',()=>open('publish'));bind('bindingCancel',()=>$('bindingDialog').close());$('bindingFront').onchange=summary;$('bindingBack').onchange=summary;
bind('bindingAccept',async()=>{
 if(busy||!working)return;summary();const settings=F.binding(working);book.settings.binding=settings;changed();
 $('bindingAccept').disabled=true;
 try{await flush();if(action==='publish'){book=await api('books/'+book.id+'/publish/','POST',{revision:book.revision,formation_confirmed:true});renderEditor();$('bindingDialog').close();toast('成书并发布成功');showShare(book);}else{$('bindingDialog').close();renderEditor();toast('成书规则已保存到草稿，已发布版本不变');}}
 finally{if($('bindingDialog').open)summary();}
});
})();
