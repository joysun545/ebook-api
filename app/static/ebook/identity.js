/* Shared header identity, fed only by authenticated /me. */
'use strict';
window.EBookIdentity = {
  render(me) {
    const name = document.getElementById('identity') || document.getElementById('adminName');
    if (name) name.textContent = me.name || (me.super_admin ? '超级管理员' : '微信用户');
    const image = document.getElementById('accountAvatar');
    if (image) {
      image.onerror = () => {image.onerror = null; image.src = '/ebook/static/ebook/avatar-default.png';};
      image.src = (me.profile && me.profile.avatar_url) || '/ebook/static/ebook/avatar-default.png';
      image.alt = '我的头像';
    }
    const link = document.getElementById('accountCenter');
    if (link) {link.hidden = false; link.title = '个人中心 · 编辑头像、昵称和联系资料';}
  }
};
