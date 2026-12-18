// Guests can read the public snapshot, but the page must never register
// WeChat share callbacks, even with a saved intent or a probe in the URL.
function hideGuestShareMenu() {
  function hide() {
    try { window.wx?.hideOptionMenu?.(); } catch {}
    try {
      const bridge = window.WeixinJSBridge;
      if (bridge?.call) bridge.call('hideOptionMenu');
      else bridge?.invoke?.('hideOptionMenu', {}, () => {});
    } catch {}
  }
  document.addEventListener('WeixinJSBridgeReady', hide);
  document.addEventListener('visibilitychange', hide);
  window.addEventListener('pageshow', hide);
  hide();
}

function setupReaderShare() {
  const publicKey = location.pathname.match(/^\/ebook\/read\/([0-9a-f-]{36})\/$/i)?.[1];
  if (publicKey && (shareKey !== publicKey || readData?.can_share !== true)) {
    hideGuestShareMenu();
    return;
  }
  const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
  const button = document.getElementById('readerShare');
  const reader = document.getElementById('reader');
  const dialog = document.getElementById('shareDialog');
  if (!button || !dialog) return;
  const input = document.getElementById('shareUrl');
  const channels = document.getElementById('webShareChannels');
  const apps = document.getElementById('shareToApps');
  const email = document.getElementById('shareByEmail');
  const qr = document.getElementById('shareQr');
  const embedded = document.querySelector('meta[name="ebook-miniapp-workbench"]');

  function currentShareKey() {
    // The published snapshot omits the key; openReader receives it separately
    // even when reading starts from the shelf without changing the browser URL.
    if (embedded) return '';
    const key = shareKey
      ? (readData?.can_share === true && shareKey)
      : (me && publicationReview.shareable(readData) && readData.share);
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
  const cover = preview.querySelector('img');
  const diagnostics = document.getElementById('wxShareDiagnostics');
  const report = diagnostics.querySelector('textarea');
  const switchMode = document.getElementById('switchShareMode');
  const codeButton = document.getElementById('shareCode');
  const meta = name => document.querySelector('meta[property="og:' + name + '"]')?.content;
  const published = {title:meta('title'), description:meta('description'), url:meta('url'), image:meta('image')};
  const publicWechat = wechat && publicKey && published.url === location.origin + location.pathname;
  let card, generation = 0, wxState, matches;
  const intentKey = 'ebook.wechat.share';
  const intent = publicWechat && readIntent();
  const compatibility = Boolean(intent?.compatibility);

  // Keep the outgoing link free of UI flags. Only this tab can consume the
  // short-lived intent. Older links and cross-origin readers still support hashes.
  function readIntent() {
    try {
      const value = sessionStorage.getItem(intentKey);
      sessionStorage.removeItem(intentKey);
      const item = JSON.parse(value);
      if (item?.url === published.url && Date.now() < item.until &&
          ['friend','timeline'].includes(item.target)) return item;
    } catch { /* Storage disabled in this WebView. */ }
    const match = location.hash.match(/^#(friend|timeline)(-compat)?$/);
    return match && {target:match[1], compatibility:Boolean(match[2])};
  }

  function openWechat(url, target, compat = false) {
    const probe = wxState?.probe;
    const base = probe ? url + '?shareprobe=' + probe : url;
    let destination = base;
    try {
      if (new URL(url).origin !== location.origin) throw Error();
      sessionStorage.setItem(intentKey, JSON.stringify({url,target,compatibility:compat,until:Date.now()+60000}));
    } catch {
      destination += '#' + target + (compat ? '-compat' : '');
    }
    if (base === location.href.split('#')[0]) {
      if (destination !== base) location.hash = destination.split('#')[1];
      location.reload();
    } else location.assign(destination);
  }

  function message(text, failed = false) {
    hint.classList.toggle('error', failed);
    hint.textContent = text;
    hint.hidden = !text;
  }

  function guide(target) {
    if (!wxState || !target) return;
    friend.setAttribute('aria-pressed', String(target === 'friend'));
    timeline.setAttribute('aria-pressed', String(target === 'timeline'));
    if (!matches) return message('画册资料已变化，请在微信分享诊断中重新检测。', true);
    const action = target === 'timeline' ? '分享到朋友圈' : '转发给朋友';
    const stages = ['sdk','sign','config','image',target];
    const failed = stages.map(name => wxState[name]).find(step => step?.status === 'failed');
    if (failed) return message('卡片未就绪（' + failed.detail + '），请查看微信分享诊断。', true);
    if (stages.some(name => !['ok','legacy'].includes(wxState[name]?.status))) {
      return message('正在设置微信分享卡片，请稍候…');
    }
    const status = compatibility ? '已启用兼容模式。' : '微信已接收分享资料。';
    const group = target === 'friend' && wxState.probe
      ? (wxState.probe === 'small' ? 'B 组 · 小封面。' : 'A 组 · 原封面。') : '';
    message(group + status + '请点右上角“…”选择“' + action + '”，发送前核对预览。');
  }

  function fitReport() {
    if (!diagnostics.open || !dialog.open) return;
    report.style.height = 'auto';
    report.style.height = report.scrollHeight + 'px';
  }

  function renderStatus(state) {
    wxState = state;
    const detail = name => state[name]?.detail || '未执行';
    const ua = navigator.userAgent;
    const os = /Android/i.test(ua) ? 'Android' : /iPhone|iPad/i.test(ua) ? 'iOS' : '其他';
    const version = ua.match(/MicroMessenger\/([\d.]+)/i)?.[1] || '';
    report.value = [
      'E·BOOK · ' + (compatibility ? '兼容模式' : '标准模式') + ' · ' + os + ' 微信 ' + version,
      location.host + (location.search ? ' · 签名含查询参数' : ' · 无查询参数'),
      '卡片与阅读页 ' + (matches == null ? '未比对' : matches ? '一致' : '不一致'),
      '书名 ' + (published.title?.length || 0) + ' 字 · 简介 ' + (published.description?.length || 0) + ' 字',
      (state.probe ? '网页预览封面 ' : '封面 ') + detail('image'),
      ...(state.probe ? ['好友测试 · 目标 ?wxcard=1 · ' +
        (state.probe === 'small' ? '小封面 300 × 300' : '原封面 600 × 600')] : []),
      'JS-SDK ' + detail('sdk'),
      '签名 ' + detail('sign'),
      'wx.config ' + detail('config'),
      'checkJsApi ' + detail('support'),
      '好友 ' + state.apis.friend + ' ' + detail('friend'),
      '朋友圈 ' + state.apis.timeline + ' ' + detail('timeline'),
    ].join('\n');
    fitReport();
    if (dialog.open && card) guide(hint.dataset.target);
  }

  if (wechat) {
    dialog.classList.add('wechat-share');
    const heading = dialog.querySelector('h2');
    heading.tabIndex = -1;
    heading.setAttribute('autofocus', '');
    codeButton.textContent = '海报与二维码';
  }
  if (publicWechat) {
    diagnostics.hidden = false;
    diagnostics.ontoggle = () => {
      if (!diagnostics.open) return;
      fitReport();
      diagnostics.scrollIntoView({block:'nearest'});
    };
    if (compatibility) switchMode.textContent = '切换到标准模式';
    document.getElementById('reloadShare').onclick = () =>
      openWechat(published.url, hint.dataset.target || 'friend', compatibility);
    switchMode.onclick = () => openWechat(published.url, hint.dataset.target || 'friend', !compatibility);
    document.getElementById('copyShareDiagnostics').onclick = async event => {
      const button = event.currentTarget;
      button.textContent = await window.EBookDialogs.copy(report) ? '已复制' : '请长按复制';
      setTimeout(() => { button.textContent = '复制诊断'; }, 2000);
    };
    configureWechatShare(publicKey, published, compatibility, cover, renderStatus);
  }

  function payload() {
    return {title:card.title, text:card.description, url:card.url};
  }

  async function refresh() {
    const id = ++generation;
    card = null;
    if (!dialog.open) {
      diagnostics.open = false;
      document.getElementById('shareQrImage').replaceChildren();
      return;
    }
    qr.hidden = apps.hidden = email.hidden = true;
    friend.disabled = timeline.disabled = codeButton.disabled = true;
    preview.hidden = true;
    hint.dataset.target = publicWechat ? intent?.target || 'friend' : '';
    if (wxState) {
      matches = null;
      renderStatus(wxState);
    }
    message('正在读取已发布画册…');
    try {
      const key = new URL(input.value).pathname.split('/')[3];
      if (!uuid.test(key)) throw Error();
      const response = await fetch('/ebook/api/read/' + key + '/card/', {cache:'no-store'});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (id !== generation) return;
      if (data.url !== 'https://ebook.joysundigitech.com/ebook/read/' + key + '/') throw Error();
      card = data;
      input.value = data.url;
      preview.querySelector('strong').textContent = data.title;
      preview.querySelector('p').textContent = data.description;
      cover.hidden = !data.image;
      if (data.image && cover.src !== data.image) cover.src = data.image;
      preview.hidden = email.hidden = false;
      friend.disabled = timeline.disabled = codeButton.disabled = false;
      email.href = 'mailto:?subject=' + encodeURIComponent(data.title) + '&body=' +
        encodeURIComponent(data.description + '\n' + data.url);
      apps.hidden = wechat || !navigator.share || Boolean(navigator.canShare && !navigator.canShare(payload()));
      message('');
      if (publicWechat) {
        matches = Object.keys(published).every(name => published[name] === data[name]);
        renderStatus(wxState);
      } else if (wechat) {
        message('选择微信好友或朋友圈后，将打开这本画册的公开阅读页。');
      }
    } catch {
      if (id === generation) message('无法获取分享卡片，请检查画册是否仍在发布中。', true);
    }
  }
  new MutationObserver(refresh).observe(dialog, {attributes:true, attributeFilter:['open']});

  async function send(target) {
    if (!card) return;
    if (target && wechat) {
      if (!publicWechat) return openWechat(card.url, target);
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
  async function showCode() {
    if (!qr.hidden) { qr.hidden = true; return; }
    if (!card) return;
    const code = ebookShareQr(0, 'M');
    code.addData(card.url);
    code.make();
    const slot = document.getElementById('shareQrImage');
    const note = qr.querySelector('p');
    const id = generation;
    slot.replaceChildren();
    note.textContent = '正在生成海报…';
    qr.hidden = false;
    let image;
    if (wechat) {
      try { image = await createSharePoster(card, code); }
      catch { /* A plain QR still works if the cover cannot be drawn. */ }
    }
    if (id !== generation || qr.hidden) return;
    if (image) {
      image.className = 'share-poster';
      note.textContent = '长按海报保存或转发，收件人可识别二维码阅读。';
    } else {
      image = new Image();
      image.alt = '画册分享二维码';
      image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(code.createSvgTag(4,16));
      note.textContent = '用微信扫码打开画册。';
    }
    slot.replaceChildren(image);
    qr.scrollIntoView({block:'nearest'});
  }
  codeButton.onclick = showCode;
  if (intent || wxState?.probe) {
    input.value = location.origin + location.pathname;
    dialog.showModal();
  }
}

if (location.pathname.startsWith('/ebook/read/')) {
  if (document.querySelector('meta[name="ebook-reader-share"][content="1"]')) {
    document.addEventListener('ebook:public-reader-ready', setupReaderShare, {once:true});
  } else {
    hideGuestShareMenu();
  }
} else {
  document.addEventListener('DOMContentLoaded', setupReaderShare, {once:true});
}
