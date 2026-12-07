(() => {
  const dialog = document.getElementById('loginModal');
  const qr = document.getElementById('qrImage');
  const loading = document.getElementById('qrLoading');
  const status = document.getElementById('qrState');
  const retry = document.getElementById('retryLogin');
  const link = document.createElement('a');
  link.textContent = '打开微信确认';
  link.className = 'enter';
  link.id = 'ebook-wechat-open';
  link.target = '_blank';
  link.rel = 'noopener';
  link.hidden = true;
  status.before(link);
  const miniButton = document.createElement('button');
  miniButton.type = 'button';
  miniButton.textContent = '用 E·BOOK 小程序扫码';
  miniButton.className = 'enter';
  status.after(miniButton);
  let endpoint = 'qr';

  const mobile = matchMedia('(orientation: portrait) and (pointer: coarse), (max-width: 700px)');
  const next = new URLSearchParams(location.search).get('next');
  const readingReturn = next && /^\/ebook\/read\/[a-f0-9-]{36}\/#page=\d+$/i.test(next) ? next : null;
  let current, timer, run = 0, polling = false;
  async function call(path, method = 'GET') {
    const csrf = document.cookie.split('; ').find(v => v.startsWith('ebook_csrf='))?.slice(11);
    const response = await fetch('/ebook/api/' + endpoint + '/' + path, {
      method, cache: 'no-store', credentials: 'same-origin',
      headers: method === 'POST' ? {'X-CSRFToken': decodeURIComponent(csrf || '')} : {}
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(data.error || '微信登录暂不可用');
    return data;
  }
  function stop() {
    clearTimeout(timer);
    run++;
    if (current) void call(current.id + '/cancel/', 'POST').catch(() => {});
    current = null;
  }
  function message(text) {
    current = null;
    loading.hidden = true;
    qr.hidden = link.hidden = true;
    retry.hidden = false;
    status.textContent = text;
  }
  async function poll() {
    if (!dialog.open || !current || polling) return;
    const generation = run;
    const id = current.id;
    clearTimeout(timer);
    polling = true;
    try {
      if (Date.parse(current.expires_at) <= Date.now()) throw Error('授权已过期，请重试。');
      const result = await call(id + '/status/');
      if (generation !== run) return;
      if (result.state === 'approved') {
        const account = await call(id + '/consume/', 'POST');
        if (generation !== run) return;
        current = null;
        if (!account.redirect) throw Error('登录未完成，请重新授权。');
        location.replace(readingReturn || account.redirect);
        return;
      }
      if (result.state !== 'pending') throw Error('授权已失效，请重试。');
    } catch (error) {
      if (generation === run) message(error.message);
    } finally {
      polling = false;
      if (current && dialog.open) timer = setTimeout(poll, 2000);
    }
  }
  async function start(method = endpoint) {
    stop();
    endpoint = method;
    miniButton.textContent = endpoint === 'miniapp-pc' ? '切回微信扫码' : '用 E·BOOK 小程序扫码';
    const generation = run;
    loading.hidden = false;
    loading.textContent = '正在准备微信授权…';
    retry.hidden = qr.hidden = link.hidden = true;
    status.textContent = '';
    try {
      const result = await call('start/' + (endpoint === 'qr' && mobile.matches ? '?mode=mobile' : ''), 'POST');
      if (generation !== run || !dialog.open) return;
      loading.hidden = true;
      current = result;
      if (endpoint === 'miniapp-pc' && result.payload) {
        const code = qrcode(0, 'M');
        code.addData(result.payload);
        code.make();
        qr.src = code.createDataURL(6, 24);
        qr.hidden = false;
        status.textContent = '打开 E·BOOK 小程序的「扫一扫」，核对代码 ' + result.code + ' 后确认。';
      } else if (result.url_link) {
        link.href = result.url_link;
        link.hidden = false;
        status.textContent = '在微信中确认后，请切回当前浏览器。';
      } else if (!mobile.matches && result.image) {
        qr.src = result.image;
        qr.hidden = false;
        status.textContent = '请用微信扫一扫，在手机上确认授权。';
      } else {
        message('手机微信授权暂不可用。');
        return;
      }
      void poll();
    } catch (error) {
      if (generation === run) message(error.message);
    }
  }
  function open() {
    if (document.body.dataset.authenticated === 'yes') {
      location.assign(readingReturn || document.body.dataset.destination);
      return;
    }
    if (!dialog.open) dialog.showModal();
    void start('qr');
  }
  document.querySelectorAll('.login-trigger').forEach(button => button.addEventListener('click', open));
  document.getElementById('closeLogin').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', stop);
  retry.textContent = '重新授权';
  retry.addEventListener('click', () => start());
  miniButton.addEventListener('click', () => start(endpoint === 'qr' ? 'miniapp-pc' : 'qr'));
  document.addEventListener('visibilitychange', () => { if (!document.hidden) void poll(); });
  window.addEventListener('pageshow', poll);
  window.addEventListener('focus', poll);
  if (new URLSearchParams(location.search).get('login') === '1') open();
})();
