function shareInMiniapp(book, fallback) {
  if (!document.querySelector('meta[name="ebook-miniapp-workbench"]')) {
    fallback();
    return;
  }
  const share = book.share;
  if (!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(share)) {
    toast('画册分享链接无效');
    return;
  }
  const deadline = Date.now() + 2000;
  function open() {
    if (window.wx?.miniProgram?.navigateTo) {
      window.wx.miniProgram.navigateTo({
        url: '/pages/share/index?share=' + encodeURIComponent(share),
        fail: () => { toast('当前小程序无法打开分享页，可复制网页链接'); fallback(); },
      });
    } else if (Date.now() < deadline) {
      setTimeout(open, 80);
    } else {
      toast('微信分享暂不可用，可复制网页链接');
      fallback();
    }
  }
  open();
}

document.addEventListener('DOMContentLoaded', () => {
  const cards = document.getElementById('cards');
  const search = document.getElementById('search');
  if (document.querySelector('meta[name="ebook-miniapp-workbench"]')) {
    const home = document.querySelector('header a[href="/ebook/"]');
    if (home) home.href = '/ebook/studio/?miniapp=1';
    const logout = document.getElementById('logout');
    if (logout) logout.remove();
  }

  function updateEmptyMessage() {
    const empty = cards.querySelector(':scope > .empty');
    const message = search.value.trim()
      ? '未找到匹配的画册。'
      : document.getElementById('create').hidden
        ? '读过的分享画册会显示在这里。'
        : '还没有画册，点击「创建画册」开始制作。';
    if (empty && empty.textContent !== message) empty.textContent = message;
  }

  search.addEventListener('input', () => {
    cards.scrollTo(0, 0);
    updateEmptyMessage();
  });
  new MutationObserver(updateEmptyMessage).observe(cards, {childList: true});
  updateEmptyMessage();
}, {once: true});
