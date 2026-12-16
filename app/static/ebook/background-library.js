// Shared in-page dialogs for the mobile browser and the WeChat WebView.
(() => {
  if (window.EBookDialogs) return;

  function ask({title, message, initial, label = '名称', confirmLabel = '确定'}) {
    return new Promise(resolve => {
      const dialog = document.createElement('dialog');
      dialog.className = 'ebook-action-dialog';
      dialog.style.cssText = 'box-sizing:border-box;width:min(440px,92vw);padding:20px;border:1px solid #dce2d9;border-radius:14px;background:#fff;color:#203930';
      const form = document.createElement('form');
      const heading = document.createElement('h2');
      heading.id = 'ebook-action-title';
      heading.textContent = title;
      dialog.setAttribute('aria-labelledby', heading.id);
      dialog.append(form);
      form.append(heading);
      let input;
      if (initial !== undefined) {
        const field = document.createElement('label');
        field.textContent = label;
        input = document.createElement('input');
        input.value = initial;
        input.maxLength = 100;
        input.required = true;
        input.style.cssText = 'display:block;width:100%;box-sizing:border-box;margin:8px 0 16px';
        field.append(input);
        form.append(field);
      }
      if (message) {
        const paragraph = document.createElement('p');
        paragraph.textContent = message;
        form.append(paragraph);
      }
      const actions = document.createElement('div');
      actions.style.cssText = 'display:flex;justify-content:flex-end;gap:8px;margin-top:16px';
      const cancel = document.createElement('button');
      cancel.type = 'button';
      cancel.textContent = '取消';
      const proceed = document.createElement('button');
      proceed.type = 'submit';
      proceed.className = 'primary';
      proceed.textContent = confirmLabel;
      actions.append(cancel, proceed);
      form.append(actions);

      function finish(value) {
        dialog.remove();
        resolve(value);
      }
      cancel.addEventListener('click', () => finish(null));
      dialog.addEventListener('cancel', event => {
        event.preventDefault();
        finish(null);
      });
      form.addEventListener('submit', event => {
        event.preventDefault();
        const value = input ? input.value.trim() : true;
        if (!value) { input.focus(); return; }
        finish(value);
      });
      document.body.append(dialog);
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else {
        dialog.setAttribute('open', '');
        dialog.setAttribute('role', 'dialog');
        dialog.style.cssText += ';position:fixed;inset:0;margin:auto;height:max-content;z-index:10000;box-shadow:0 0 0 100vmax #0006';
      }
      if (input) { input.focus(); input.select(); }
      else cancel.focus();
    });
  }

  window.EBookDialogs = {
    text: (title, initial, label, confirmLabel) => ask({title, initial, label, confirmLabel}),
    confirm: message => ask({title: '确认操作', message}),
    async copy(field) {
      try {
        await navigator.clipboard.writeText(field.value);
        return true;
      } catch (_) {
        field.focus();
        field.select();
        field.setSelectionRange(0, field.value.length);
        try { return document.execCommand('copy'); } catch (_) { return false; }
      }
    },
  };
})();

/* A reusable picker and manager. It never rewrites an existing image version. */
(function(){'use strict';const D=window.EBookDesign;
const esc=s=>String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path,method='GET',body){const headers={};const csrf=document.cookie.split('; ').find(x=>x.startsWith('ebook_csrf='));if(csrf)headers['X-CSRFToken']=decodeURIComponent(csrf.slice(11));if(body&&!(body instanceof FormData)){body=JSON.stringify(body);headers['Content-Type']='application/json';}const r=await fetch('/ebook/api/'+path,{method,body,headers});const data=await r.json().catch(()=>({error:'服务器响应异常'}));if(!r.ok)throw Error(data.error||'操作失败');return data;}
function mount(root,options){
 let me,items=[],offset=0,next=null,busy=false,replacement=null;
 root.innerHTML=`<div class="bgFilters"><label>艺术风格<select data-style><option value="">全部风格</option>${D.styles.map(x=>`<option value="${x.code}">${x.name}</option>`).join('')}</select></label><label>色系<select data-palette><option value="">全部色系</option>${D.palettes.map(x=>`<option value="${x.code}">${x.name}</option>`).join('')}</select></label><label>范围<select data-scope><option value="">公共＋我的</option><option value="system">公共背景</option><option value="personal">我的背景</option></select></label><label class="check"><input type="checkbox" data-archived> 显示下架项</label></div><div class="bgActions"><button data-upload>＋ 上传背景</button><button data-refresh>刷新</button><span data-tip></span><input data-file type="file" accept="image/jpeg,image/png,image/webp" hidden></div><div class="bgGrid"></div><button data-more hidden>更多素材</button>`;
 const q=x=>root.querySelector(x),tip=s=>q('[data-tip]').textContent=s;
 async function run(fn){if(busy)return;busy=true;root.classList.add('isBusy');try{await fn();}catch(e){tip(e.message);}finally{busy=false;root.classList.remove('isBusy');}}
 function draw(){q('.bgGrid').innerHTML=items.map(a=>`<article class="bgChoice"><button data-pick="${a.id}" ${a.active?'':'disabled'}><img loading="lazy" src="${esc(a.thumb_url)}" alt=""><strong>${esc(a.name)}</strong><small>${a.tintable?'可平滑变色纹理':'原图 / 可叠加调色'} · ${a.active?'可使用':'已下架'}</small></button>${a.can_manage?`<div class="actions"><button data-replace="${a.id}">替换图片</button><button data-toggle="${a.id}">${a.active?'下架':'重新上架'}</button>${!a.active&&!a.family?`<button data-purge="${a.id}">清理未使用图片</button>`:''}</div>`:''}</article>`).join('')||'<p>当前分类还没有背景，可以上传。</p>';q('[data-more]').hidden=next===null;
 root.querySelectorAll('[data-pick]').forEach(el=>el.onclick=()=>{const a=items.find(x=>x.id===el.dataset.pick);if(options.onPick)options.onPick(a);});
 root.querySelectorAll('[data-toggle]').forEach(el=>el.onclick=()=>run(async()=>{const a=items.find(x=>x.id===el.dataset.toggle);if(!await window.EBookDialogs.confirm(a.active?'下架只影响新选择，已使用的书不会改变。继续？':'重新上架此素材？'))return;await api('backgrounds/'+a.id+'/','PUT',{active:!a.active});await load(true);}));
 root.querySelectorAll('[data-purge]').forEach(el=>el.onclick=()=>run(async()=>{if(!await window.EBookDialogs.confirm('仅未被任何书籍使用的图片才能永久清理。确认？'))return;await api('backgrounds/'+el.dataset.purge+'/','DELETE',{purge:true});await load(true);}));
 root.querySelectorAll('[data-replace]').forEach(el=>el.onclick=()=>{replacement=items.find(x=>x.id===el.dataset.replace);q('[data-file]').click();});
 }
 async function load(reset){if(reset){offset=0;items=[];}const query=new URLSearchParams({offset:String(offset),style:q('[data-style]').value,palette:q('[data-palette]').value,scope:q('[data-scope]').value,archived:q('[data-archived]').checked?'1':'0'});const r=await api('backgrounds/?'+query);items=items.concat(r.items);next=r.next;draw();tip(`共 ${r.total} 张 · 已显示 ${items.length} 张`);}
 q('[data-upload]').onclick=()=>{replacement=null;q('[data-file]').click();};
 q('[data-file]').onchange=()=>run(async()=>{const f=q('[data-file]').files[0];if(!f)return;const name=await window.EBookDialogs.text('背景名称',replacement?replacement.name:f.name.replace(/\.[^.]+$/,''),'素材名称','继续');if(!name){q('[data-file]').value='';return;}const style=replacement?replacement.style:q('[data-style]').value||'paper',palette=replacement?replacement.palette:q('[data-palette]').value||'ivory';const fd=new FormData();fd.append('file',f);fd.append('name',name);fd.append('style',style);fd.append('palette',palette);fd.append('scope',me.super_admin?'system':'personal');if(replacement)fd.append('replace',replacement.id);tip('上传并转换WebP中…');await api('backgrounds/','POST',fd);q('[data-file]').value='';replacement=null;await load(true);});
 q('[data-refresh]').onclick=()=>run(()=>load(true));q('[data-more]').onclick=()=>run(()=>{offset=next;return load(false);});root.querySelectorAll('select,input[type=checkbox]').forEach(el=>el.onchange=()=>run(()=>load(true)));
 run(async()=>{me=await api('me/');if(me.super_admin)q('[data-scope]').value='system';await load(true);});return {reload:()=>run(()=>load(true))};
}
window.EBookBackgroundLibrary={mount};})();
