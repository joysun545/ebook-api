(() => {
  const byId = id => document.getElementById(id);
  const trigger = document.querySelector('.login-trigger');
  const panel = byId('loginModal');
  const art = panel.closest('.ebook-catalog-art');
  const slot = byId('qrSlot');
  const info = byId('qrInfo');
  const status = byId('qrState');
  const image = byId('qrImage');
  const close = byId('closeLogin');
  const retry = byId('retryLogin');
  const mini = byId('miniLogin');
  const website = byId('website-wechat-login');
  const config = panel.dataset;
  const params = new URLSearchParams(location.search);
  const next = params.get('next') || '';
  const readingReturn = /^\/ebook\/read\/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\/#page=\d{1,8}$/i.test(next) ? next : '';
  const miniPath = '/ebook/api/miniapp-pc/';
  let attempt, cancellingMini;

  function withReader(path) {
    return path + (readingReturn ? '?next=' + encodeURIComponent(readingReturn) : '');
  }

  async function request(path, data, signal) {
    const options = {cache: 'no-store', credentials: 'same-origin', redirect: 'error', signal};
    if (data) {
      const cookie = document.cookie.split('; ').find(part => part.startsWith('ebook_csrf='));
      options.method = 'POST';
      options.headers = {'X-CSRFToken': cookie ? decodeURIComponent(cookie.slice(11)) : config.csrf};
      options.body = new URLSearchParams(data);
    }
    const response = await fetch(path, options);
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(result.error || (response.status === 403
        ? '登录状态已更新，请刷新首页后重试。' : '微信登录暂不可用，请重试。'));
      error.unbound = result.unbound === true;
      throw error;
    }
    return result;
  }

  function stop() {
    if (attempt) {
      clearTimeout(attempt.timer);
      attempt.controller.abort();
      if (attempt.ticket) {
        // Finish cancelling the old code before refreshing it on the same session.
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 5000);
        cancellingMini = request(miniPath + attempt.ticket.id + '/cancel/', {}, controller.signal)
          .catch(() => {}).finally(() => clearTimeout(timer));
      }
      attempt = null;
    }
    slot.replaceChildren();
    image.hidden = true;
    image.removeAttribute('src');
  }

  function notice(text, canUseMini = false) {
    info.hidden = false;
    status.textContent = text;
    mini.hidden = !canUseMini;
    website.hidden = !config.qr || panel.dataset.mode !== 'mini';
  }

  function fail(active, error) {
    if (active !== attempt) return;
    stop();
    retry.disabled = false;
    notice(error.message || '登录未完成，请重试。', error.unbound);
  }

  function timeout(active, seconds, text) {
    clearTimeout(active.timer);
    active.timer = setTimeout(() => fail(active, new Error(text)), seconds * 1000);
  }

  function sizeWidget() {
    if (panel.hidden) return;
    slot.style.setProperty('--qr-scale', Math.min(1, slot.clientWidth / 300, slot.clientHeight / 400));
    const bounds = panel.getBoundingClientRect();
    if (bounds.top < 0 || bounds.bottom > window.innerHeight) {
      panel.scrollIntoView({block: 'nearest', inline: 'nearest', behavior: 'instant'});
    }
  }
  if (window.ResizeObserver) new ResizeObserver(sizeWidget).observe(slot);
  window.addEventListener('resize', sizeWidget);

  async function frameLoaded(active, frame, state, expires) {
    if (active !== attempt || !frame.isConnected) return;
    let url;
    try {
      // The WeChat document is cross-origin. Only our inert callback can be read.
      url = new URL(frame.contentWindow.location.href);
    } catch {
      info.hidden = true;
      frame.style.visibility = 'visible';
      timeout(active, Math.max(0, expires - Date.now()) / 1000, '二维码已过期，请刷新二维码。');
      return;
    }
    if (url.href === 'about:blank') return;
    const query = url.searchParams;
    if (url.origin !== location.origin || url.pathname !== config.callback ||
        query.get('embedded') !== '1' || query.getAll('state').length !== 1 ||
        query.get('state') !== state || query.getAll('code').length > 1) {
      return fail(active, new Error('授权已失效，请刷新二维码。'));
    }
    slot.replaceChildren();
    retry.disabled = true;
    notice('正在确认登录…');
    timeout(active, 15, '登录确认超时，请重新扫码。');
    try {
      const code = query.has('error') ? '' : query.get('code') || '';
      const result = await request(config.callback, {state, code}, active.controller.signal);
      if (active !== attempt) return;
      if (!result.redirect) throw new Error('微信授权未完成，请重新扫码。');
      location.replace(result.redirect);
    } catch (error) {
      fail(active, error);
    }
  }

  async function websiteLogin(active) {
    const result = await request(withReader(config.qr), {}, active.controller.signal);
    if (active !== attempt) return;
    if (result.redirect) return location.replace(result.redirect);
    const url = new URL(result.url);
    const state = url.searchParams.get('state');
    if (url.origin !== 'https://open.weixin.qq.com' || url.pathname !== '/connect/qrconnect' ||
        url.searchParams.get('redirect_uri') !== location.origin + config.callback + '?embedded=1' ||
        !/^[a-zA-Z0-9_-]{43}$/.test(state)) throw new Error('微信登录地址无效，请刷新重试。');
    const frame = document.createElement('iframe');
    frame.title = '微信登录二维码';
    frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-forms');
    frame.setAttribute('scrolling', 'no');
    frame.referrerPolicy = 'no-referrer';
    frame.style.visibility = 'hidden';
    const expires = Date.now() + result.expiresIn * 1000;
    frame.addEventListener('load', () => frameLoaded(active, frame, state, expires));
    frame.src = url.href;
    slot.append(frame);
  }

  async function poll() {
    const active = attempt;
    if (!active?.ticket || active.polling) return;
    const path = miniPath + active.ticket.id + '/';
    active.polling = true;
    clearTimeout(active.timer);
    try {
      if (Date.parse(active.ticket.expires_at) <= Date.now()) throw new Error('授权已过期，请重试。');
      const result = await request(path + 'status/', null, active.controller.signal);
      if (active !== attempt) return;
      if (result.state === 'approved') {
        retry.disabled = true;
        const account = await request(path + 'consume/', {}, active.controller.signal);
        if (active !== attempt) return;
        if (!account.redirect) throw new Error('登录未完成，请重新授权。');
        active.ticket = null;
        location.replace(readingReturn || account.redirect);
        return;
      }
      if (result.state !== 'pending') throw new Error('授权已失效，请重试。');
      active.timer = setTimeout(poll, 2000);
    } catch (error) {
      fail(active, error);
    } finally {
      active.polling = false;
    }
  }

  async function miniLogin(active) {
    if (cancellingMini) await cancellingMini;
    if (active !== attempt) return;
    const ticket = await request(miniPath + 'start/', {}, active.controller.signal);
    if (active !== attempt) return;
    if (!ticket.payload) throw new Error('小程序二维码暂不可用。');
    clearTimeout(active.timer);
    active.ticket = ticket;
    const code = qrcode(0, 'M');
    code.addData(ticket.payload);
    code.make();
    image.src = code.createDataURL(6, 24);
    image.hidden = false;
    notice('打开 E·BOOK 小程序的「扫一扫」，核对代码 ' + ticket.code + ' 后确认。');
    void poll();
  }

  async function open(mode) {
    if (document.body.dataset.authenticated === 'yes') {
      return location.assign(readingReturn || document.body.dataset.destination);
    }
    if (mode === 'web') {
      if (config.phone === 'yes') return location.assign(withReader(config.start));
      // Keep the session and the registered frame callback on the same host.
      if (location.origin !== config.origin) {
        const home = new URL('/ebook/?login=1', config.origin);
        if (readingReturn) home.searchParams.set('next', readingReturn);
        return location.assign(home.href);
      }
    }
    stop();
    const active = {controller: new AbortController()};
    attempt = active;
    panel.dataset.mode = mode;
    panel.hidden = false;
    art.classList.add('scanning');
    trigger.setAttribute('aria-expanded', 'true');
    retry.disabled = false;
    notice('正在加载微信二维码…');
    close.focus({preventScroll: true});
    sizeWidget();
    timeout(active, 15, '二维码加载超时，请刷新重试。');
    try {
      if (mode === 'web') await websiteLogin(active);
      else await miniLogin(active);
    } catch (error) {
      fail(active, error);
    }
  }

  function dismiss() {
    stop();
    panel.hidden = true;
    art.classList.remove('scanning');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.focus({preventScroll: true});
  }

  const defaultMode = config.qr && params.get('login') !== 'miniapp' ? 'web' : 'mini';
  trigger.setAttribute('aria-controls', panel.id);
  trigger.setAttribute('aria-expanded', 'false');
  trigger.addEventListener('click', () => panel.hidden ? open(defaultMode) : dismiss());
  close.addEventListener('click', dismiss);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !panel.hidden) dismiss();
  });
  retry.addEventListener('click', () => open(panel.dataset.mode));
  mini.addEventListener('click', () => open('mini'));
  website.addEventListener('click', () => open('web'));
  document.addEventListener('visibilitychange', () => { if (!document.hidden) void poll(); });
  window.addEventListener('pageshow', poll);
  window.addEventListener('focus', poll);
  if (['1', 'miniapp'].includes(params.get('login'))) open(defaultMode);
})();
