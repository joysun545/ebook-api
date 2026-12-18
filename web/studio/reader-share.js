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

  button.addEventListener('click', () => {
    const key = currentShareKey();
    if (!key) return;
    input.value = location.origin + '/ebook/read/' + key + '/';
    dialog.showModal();
  });

  if (embedded) {
    channels.hidden = true;
    return;
  }

  const wechat = /MicroMessenger/i.test(navigator.userAgent);
  const hint = document.getElementById('shareHint');
  const preview = document.getElementById('cardPreview');
  const friend = document.getElementById('shareToWeChat');
  const timeline = document.getElementById('shareTimeline');
  let card, generation = 0;
  let sdkState = 'loading';

  function message(text) {
    hint.textContent = text;
    hint.hidden = !text;
  }

  function guide(target) {
    const action = target === 'timeline' ? '分享到朋友圈' : '发送给朋友';
    const status = sdkState === 'ready' ? '' : sdkState === 'loading'
      ? '正在配置微信卡片…' : '微信卡片配置未完成，可复制链接分享。';
    message(status + '点击微信右上角“…”选择“' + action + '”。');
  }

  // Configure only the public document. A studio URL must never become the shared link.
  async function configure() {
    const meta = name => document.querySelector('meta[property="og:' + name + '"]')?.content;
    if (!wechat || !publicKey || !meta('url')) return;
    // Legacy links can still be read on their original host. Only sign the registered host.
    if (new URL(meta('url')).origin !== location.origin) return;
    function update(state) {
      sdkState = state;
      if (dialog.open && hint.dataset.target) guide(hint.dataset.target);
    }
    try {
      const url = location.href.split('#')[0];
      const script = new Promise((resolve, reject) => {
        if (window.wx?.config) return resolve();
        const tag = document.createElement('script');
        tag.src = 'https://res.wx.qq.com/open/js/jweixin-1.6.0.js';
        tag.onload = resolve;
        tag.onerror = reject;
        document.head.appendChild(tag);
      });
      const [response] = await Promise.all([
        fetch('/ebook/api/read/' + publicKey + '/signature/?url=' + encodeURIComponent(url)),
        script,
      ]);
      if (!response.ok) throw Error();
      const config = await response.json();
      const wx = window.wx;
      wx.error(() => update('failed'));
      wx.ready(() => {
        const data = {title:meta('title'), link:meta('url'), imgUrl:meta('image')};
        let pending = 2;
        const success = () => { if (!--pending) update('ready'); };
        const fail = () => update('failed');
        try {
          wx.updateAppMessageShareData({...data, desc:meta('description'), success, fail});
          wx.updateTimelineShareData({...data, success, fail});
        } catch { fail(); }
      });
      wx.config({...config, debug:false, jsApiList:['updateAppMessageShareData','updateTimelineShareData']});
    } catch { update('failed'); }
  }

  function payload() {
    return {title:card.title, text:card.description, url:card.url};
  }

  async function refresh() {
    const id = ++generation;
    if (!dialog.open) return;
    card = null;
    qr.hidden = apps.hidden = email.hidden = true;
    friend.disabled = timeline.disabled = true;
    preview.hidden = true;
    hint.dataset.target = '';
    message('正在读取已发布画册…');
    const key = new URL(input.value).pathname.split('/')[3];
    try {
      const response = await fetch('/ebook/api/read/' + key + '/card/', {cache:'no-store'});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (id !== generation) return;
      card = data;
      input.value = data.url;
      preview.querySelector('strong').textContent = data.title;
      preview.querySelector('p').textContent = data.description;
      const cover = preview.querySelector('img');
      cover.hidden = !data.image;
      if (data.image) cover.src = data.image;
      preview.hidden = email.hidden = false;
      friend.disabled = timeline.disabled = false;
      email.href = 'mailto:?subject=' + encodeURIComponent(data.title) + '&body=' +
        encodeURIComponent(data.description + '\n' + data.url);
      apps.hidden = !navigator.share || Boolean(navigator.canShare && !navigator.canShare(payload()));
      message('');
      if (wechat && publicKey && ['#friend','#timeline'].includes(location.hash)) {
        hint.dataset.target = location.hash.slice(1);
        guide(hint.dataset.target);
      }
    } catch {
      if (id === generation) message('无法获取分享卡片，请检查画册是否仍在发布中。');
    }
  }
  new MutationObserver(refresh).observe(dialog, {attributes:true, attributeFilter:['open']});

  async function send(target) {
    if (!card) return;
    if (target && wechat) {
      if (!publicKey || new URL(card.url).origin !== location.origin) {
        return location.assign(card.url + '#' + target);
      }
      hint.dataset.target = target;
      guide(target);
      return;
    }
    if (!apps.hidden) {
      try { await navigator.share(payload()); return; }
      catch (error) { if (error.name === 'AbortError') return; }
    }
    message('当前浏览器无法直接分享，请复制链接到微信，或用微信扫描下方二维码。');
    if (qr.hidden) showCode();
  }
  apps.onclick = () => send();
  friend.onclick = () => send('friend');
  timeline.onclick = () => send('timeline');
  function showCode() {
    if (!qr.hidden) { qr.hidden = true; return; }
    const code = ebookShareQr(0, 'M');
    code.addData(input.value);
    code.make();
    const image = new Image();
    image.alt = '画册分享二维码';
    image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(code.createSvgTag(4,12));
    document.getElementById('shareQrImage').replaceChildren(image);
    qr.hidden = false;
  }
  document.getElementById('shareCode').onclick = showCode;
  configure();
  if (wechat && publicKey && ['#friend','#timeline'].includes(location.hash)) {
    input.value = location.origin + location.pathname;
    dialog.showModal();
  }
}, {once:true});
