document.addEventListener('DOMContentLoaded', () => {
  const cards = document.getElementById('cards');
  const search = document.getElementById('search');
  if (document.querySelector('meta[name="ebook-miniapp-workbench"]')) {
    const home = document.querySelector('header a[href="/ebook/"]');
    if (home) home.href = '/ebook/studio/?miniapp=1';
    const logout = document.getElementById('logout');
    if (logout) logout.textContent = '返回小程序';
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
