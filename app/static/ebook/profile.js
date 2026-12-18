(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const DEFAULT_AVATAR = '/ebook/static/ebook/avatar-default.png';
  const fields = ['nickname', 'company_name', 'real_name', 'phone'];
  let me = null, file = null, clearAvatar = false, saving = false, dirty = false, objectURL = null;
  function status(message, error = false) {
    $('status').textContent = message; $('status').hidden = false;
    $('status').classList.toggle('error', error); $('reload').hidden = !error;
  }
  function releasePreview() {if (objectURL) URL.revokeObjectURL(objectURL); objectURL = null;}
  async function api(method = 'GET', body) {
    const headers = {};
    const csrf = document.cookie.split('; ').find(x => x.startsWith('ebook_csrf='));
    if (csrf) headers['X-CSRFToken'] = decodeURIComponent(csrf.slice(11));
    if (body && !(body instanceof FormData)) {headers['Content-Type'] = 'application/json'; body = JSON.stringify(body);}
    const r = await fetch('/ebook/api/profile/', {method, headers, credentials: 'same-origin', cache: 'no-store', ...(body ? {body} : {})});
    const d = await r.json().catch(() => ({error: '服务器响应异常'}));
    if (r.status === 401) {location.href = '/ebook/?login=1'; throw Error('请重新登录');}
    if (!r.ok) throw Error(d.error || '资料保存失败');
    return d;
  }
  function display(account) {
    me = account; const p = me.profile;
    fields.forEach(k => {$(k).value = k === 'nickname' ? (p.nickname || me.name || '微信用户') : (p[k] || '');});
    $('displayNickname').textContent = me.name;
    $('roleSummary').textContent = (me.super_admin ? '超级管理员' : '用户') + ' #' + me.id + ' · ' + (p.wechat_bound ? '已连接微信身份' : '系统账号');
    $('quotaSummary').textContent = me.super_admin ? '只管理平台，不提供个人电子书入口' :
      !me.can_create_books ? '阅读账号 · 创作申请通过后即可制作画册' :
      (me.capacity.code === 'trial' ? '试用权限' : me.capacity.code + '级权限') + ' · ' + me.usage.books + '/' + me.capacity.books + ' 本';
    $('portrait').src = p.avatar_url || DEFAULT_AVATAR;
    const target = me.super_admin ? '/ebook/console/' : '/ebook/studio/';
    const label = me.super_admin ? '返回管理首页' : '返回我的书架';
    ['headerBack', 'formBack'].forEach(k => {$(k).href = target; $(k).textContent = label + (k === 'headerBack' ? ' ↗' : '');});
    $('acknowledged').checked = !!p.details_confirmed;
    $('avatarFile').value = ''; file = null; clearAvatar = false; dirty = false; releasePreview();
  }
  async function load() {
    $('profileFields').disabled = true; $('status').hidden = true; $('reload').hidden = true;
    try {display(await api());} catch (e) {status(e.message, true);}
    finally {$('profileFields').disabled = !me;}
  }
  $('portrait').onerror = () => {if (!$('portrait').src.endsWith(DEFAULT_AVATAR)) $('portrait').src = DEFAULT_AVATAR;};
  $('profileForm').addEventListener('input', () => {dirty = true;});
  $('avatarFile').onchange = () => {
    const chosen = $('avatarFile').files[0];
    if (!chosen) return;
    if (chosen.size > 5 * 1024 * 1024) {status('头像图片不能超过5MB', true); $('avatarFile').value = ''; return;}
    releasePreview(); file = chosen; clearAvatar = false; dirty = true;
    objectURL = URL.createObjectURL(file); $('portrait').src = objectURL;
  };
  $('clearAvatar').onclick = () => {
    releasePreview(); file = null; clearAvatar = true; dirty = true;
    $('avatarFile').value = ''; $('portrait').src = DEFAULT_AVATAR;
  };
  $('profileForm').onsubmit = async e => {
    e.preventDefault();
    if (saving || !me) return;
    if (!$('acknowledged').checked) {status('请阅读并同意个人资料使用说明', true); return;}
    const payload = {revision: me.profile.revision, acknowledged: true, clear_avatar: clearAvatar};
    fields.forEach(k => {payload[k] = $(k).value.trim();});
    let body = payload, method = 'PUT';
    if (file) {body = new FormData(); Object.keys(payload).forEach(k => body.append(k, String(payload[k]))); body.append('file', file); method = 'POST';}
    saving = true; $('profileFields').disabled = true; $('saveProfile').textContent = '正在保存…';
    try {display(await api(method, body)); status('个人资料已保存。返回首页或重新登录后仍会显示本次资料。');}
    catch (err) {status(err.message, true);}
    finally {saving = false; $('profileFields').disabled = false; $('saveProfile').textContent = '保存个人资料';}
  };
  $('reload').onclick = () => {if (saving) return; if (!dirty || confirm('重新加载会放弃尚未保存的修改，确定继续？')) load();};
  ['headerBack', 'formBack'].forEach(k => {$(k).onclick = e => {if (saving || (dirty && !confirm('放弃尚未保存的修改并返回？'))) e.preventDefault(); else dirty = false;};});
  window.addEventListener('beforeunload', e => {if (dirty || saving) {e.preventDefault(); e.returnValue = '';}});
  load();
})();
