document.addEventListener('DOMContentLoaded', () => {
  const publicKey = location.pathname.match(/^\/ebook\/read\/([0-9a-f-]{36})\/$/i)?.[1];
  const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
  const button = document.getElementById('readerShare');
  const reader = document.getElementById('reader');
  const dialog = document.getElementById('shareDialog');
  const input = document.getElementById('shareUrl');
  const channels = document.getElementById('webShareChannels');
  const apps = document.getElementById('shareToApps');
  const email = document.getElementById('shareByEmail');
  const browserLink = document.getElementById('openBrowserShareLink');
  const qr = document.getElementById('shareQr');
  const embedded = document.querySelector('meta[name="ebook-miniapp-workbench"]');

  function currentShareKey() {
    // The published snapshot omits the key; openReader receives it separately
    // even when reading starts from the shelf without changing the browser URL.
    const key = publicKey || (!embedded && (shareKey || readData?.share));
    return uuid.test(key || '') ? key : '';
  }

  function syncReaderShare() {
    button.hidden = reader.hidden || !currentShareKey();
  }
  new MutationObserver(syncReaderShare).observe(reader, {attributes: true, attributeFilter: ['hidden']});
  syncReaderShare();

  const signIn = document.getElementById('readerShareSignIn');
  button.addEventListener('click', async () => {
    const key = currentShareKey();
    if (!key) return;
    const readPath = '/ebook/read/' + key + '/';
    button.disabled = true;
    try {
      const csrf = document.cookie.split('; ').find(value => value.startsWith('ebook_csrf='));
      const response = await fetch(`/ebook/api/read/${key}/share/`, {
        method: 'POST',
        headers: csrf ? {'X-CSRFToken': decodeURIComponent(csrf.slice('ebook_csrf='.length))} : {},
      });
      if (response.status === 401) {
        const returnTo = readPath + '#page=' + readIndex;
        signIn.querySelector('a').href = '/ebook/?login=1&next=' + encodeURIComponent(returnTo);
        signIn.showModal();
        return;
      }
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || '暂时无法分享，请稍后重试');
      input.value = new URL(result.url, location.origin).href;
      dialog.showModal();
    } catch (error) {
      toast(error instanceof SyntaxError ? '暂时无法分享，请稍后重试' : error.message);
    } finally {
      button.disabled = false;
    }
  });

  if (embedded) {
    channels.hidden = true;
    return;
  }

  function shareData() {
    return {title: reader.hidden ? 'E·BOOK 企业画册' : readData?.title || 'E·BOOK 企业画册', url: input.value};
  }

  function updateChannels() {
    const {title, url} = shareData();
    apps.hidden = typeof navigator.share !== 'function' || Boolean(navigator.canShare && !navigator.canShare({title, url}));
    browserLink.href = url;
    email.href = 'mailto:?subject=' + encodeURIComponent(title) + '&body=' + encodeURIComponent(url);
    qr.hidden = true;
  }

  new MutationObserver(() => { if (dialog.open) updateChannels(); })
    .observe(dialog, {attributes: true, attributeFilter: ['open']});
  apps.addEventListener('click', async () => {
    try { await navigator.share(shareData()); }
    catch (error) {
      if (error.name !== 'AbortError') toast('暂时无法打开系统分享，可复制链接或使用微信扫码。');
    }
  });
  document.getElementById('shareToWeChat').addEventListener('click', () => {
    if (!qr.hidden) { qr.hidden = true; return; }
    const code = ebookShareQr(0, 'M');
    code.addData(input.value);
    code.make();
    const svg = code.createSvgTag(4, 12);
    const image = new Image();
    image.alt = '画册分享二维码';
    image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
    document.getElementById('shareQrImage').replaceChildren(image);
    qr.hidden = false;
  });
}, {once: true});
