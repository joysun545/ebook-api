// One SDK configuration per public reader document. The two API families must
// never compete for the same menu event. Switching modes reloads the reader.
function configureWechatShare(key, card, compatibility, cover, render) {
  const signedUrl = location.href.split('#')[0];
  const apis = compatibility
    ? {friend:'onMenuShareAppMessage', timeline:'onMenuShareTimeline'}
    : {friend:'updateAppMessageShareData', timeline:'updateTimelineShareData'};
  // Only the SDK gets these fixed test markers. Keep the canonical URL, page
  // preview, poster and normal shares untouched. Never forward arbitrary input.
  const modes = new URLSearchParams(location.search).getAll('shareprobe');
  const probe = modes.length === 1 && ['full', 'small'].includes(modes[0]) ? modes[0] : undefined;
  const state = {apis, compatibility, probe};
  const timers = {};
  const settled = name => state[name] && state[name].status !== 'pending';

  function record(name, status, detail, timeout = 0) {
    clearTimeout(timers[name]);
    state[name] = {status, detail};
    if (timeout) timers[name] = setTimeout(() => record(name, 'failed', '等待超时'), timeout);
    render(state);
  }

  // Keep diagnostics local and allowlist messages. A raw callback can contain
  // a full URL, signed parameters or other identifying data.
  function reason(result) {
    const msg = String(result?.errMsg || result?.err_msg || '').replace(/_/g, ' ');
    const known = msg.match(/invalid url domain|invalid signature|invalid appid|invalid url|permission denied|no permission to execute|access denied|function not exist|not support(?:ed)?|system error|cancel/i);
    return known ? known[0].toLowerCase() : '接口调用失败';
  }

  function sdk() {
    record('sdk', 'pending', '加载中');
    return new Promise(resolve => {
      function failed(detail) {
        record('sdk', 'failed', detail);
        resolve(null);
      }
      timers.sdk = setTimeout(() => failed('脚本加载超时'), 12000);
      function loaded() {
        if (settled('sdk')) return;
        const wx = window.wx;
        if (!wx?.config || !wx.ready || !wx.error) return failed('接口不完整');
        record('sdk', 'ok', '已加载');
        resolve(wx);
      }
      if (window.wx?.config) return loaded();
      const tag = document.createElement('script');
      tag.src = 'https://res.wx.qq.com/open/js/jweixin-1.6.0.js';
      tag.onload = loaded;
      tag.onerror = () => failed('脚本加载失败');
      document.head.appendChild(tag);
    });
  }

  async function signature() {
    record('sign', 'pending', '请求中', 15000);
    const path = '/ebook/api/read/' + key + '/signature/?url=' + encodeURIComponent(signedUrl);
    for (let attempt = 0; attempt < 4; attempt++) {
      if (settled('sign')) return;
      const response = await fetch(path, {cache:'no-store', redirect:'error'});
      const data = await response.json().catch(() => null);
      if (settled('sign')) return;
      if (response.status === 503 && data?.retry && attempt < 3) {
        // A different request is filling the short-lived server ticket cache.
        await new Promise(resolve => setTimeout(resolve, 700 * (attempt + 1)));
        continue;
      }
      if (!response.ok || !/^wx[0-9a-z]+$/i.test(data?.appId) ||
          !Number.isInteger(data.timestamp) || !data.nonceStr || !/^[0-9a-f]{40}$/.test(data.signature)) {
        const errors = {'invalid URL':'网址不匹配', configuration:'服务号未配置', 'ticket unavailable':'票据不可用'};
        const code = Number.isInteger(data?.wechatCode) ? ' 微信 ' + data.wechatCode : '';
        return record('sign', 'failed', 'HTTP ' + response.status + ' ' + (errors[data?.error] || '数据异常') + code);
      }
      record('sign', 'ok', 'HTTP 200 · AppID 尾号 ' + data.appId.slice(-4));
      return data;
    }
  }

  function bind(wx, target) {
    const name = apis[target];
    const data = {title:card.title, link:card.url, imgUrl:card.image};
    if (probe && target === 'friend') {
      data.link += '?wxcard=1';
      data.imgUrl += '?wxcover=' + probe;
    }
    if (target === 'friend') data.desc = card.description;
    if (typeof wx[name] !== 'function') return record(target, 'failed', '客户端缺少该接口');
    // The modern API acknowledges metadata. Legacy callbacks happen only
    // after the user interacts with the native menu, never upon registration.
    const fail = result => record(target, 'failed', reason(result));
    try {
      if (compatibility) {
        record(target, 'legacy', '已注册，等待菜单事件');
        wx[name]({...data, type:'link', trigger:() => record(target, 'legacy', '已触发菜单'),
          success:() => record(target, 'legacy', '菜单返回 ok'),
          cancel:() => record(target, 'legacy', '已取消转发'), fail});
      } else {
        record(target, 'pending', '设置中', 8000);
        wx[name]({...data, fail, cancel:fail, success:() => {
          if (!settled(target) && state.config.status === 'ok') record(target, 'ok', '设置返回 ok');
        }});
      }
    } catch { record(target, 'failed', '接口异常'); }
  }

  function checkSupport(wx) {
    if (!wx.checkJsApi) return;
    record('support', 'pending', '查询中', 5000);
    try {
      wx.checkJsApi({
        jsApiList:Object.values(apis),
        success:result => {
          const supported = target => {
            const value = result?.checkResult?.[apis[target]];
            if (value === false || value === 'false') {
              if (state[target]?.status !== 'failed') record(target, 'failed', '客户端不支持该接口');
              return '不支持';
            }
            return value === true || value === 'true' ? '支持' : '未知';
          };
          record('support', 'ok', '好友' + supported('friend') + ' · 朋友圈' + supported('timeline'));
        },
        fail:result => record('support', 'failed', reason(result)),
      });
    } catch { record('support', 'failed', '能力查询异常'); }
  }

  function start(wx, config) {
    if (!config) return;
    if (signedUrl !== location.href.split('#')[0]) return record('config', 'failed', '阅读网址已变化');
    record('config', 'pending', '等待 wx.ready', 10000);
    try {
      wx.error(result => record('config', 'failed', reason(result)));
      wx.ready(() => {
        // JS-SDK 1.6 can drain its ready queue even after preVerifyJSAPI fails.
        if (settled('config')) return;
        record('config', 'ok', 'wx.ready');
        bind(wx, 'friend');
        bind(wx, 'timeline');
        checkSupport(wx);
      });
      wx.config({...config, debug:false, jsApiList:[...Object.values(apis), 'checkJsApi']});
    } catch {
      if (state.config.status !== 'failed') record('config', 'failed', '配置异常');
    }
  }

  if (!card.title || !card.description || !card.image?.startsWith(card.url + 'cover/') ||
      card.url !== location.origin + location.pathname) {
    return record('config', 'failed', '公开画册资料不完整或网址不符');
  }
  record('image', 'pending', '加载中', 15000);
  cover.onload = () => record('image', 'ok', cover.naturalWidth + ' × ' + cover.naturalHeight);
  cover.onerror = () => record('image', 'failed', '封面加载失败');
  cover.src = card.image;
  Promise.all([
    sdk().catch(() => record('sdk', 'failed', '脚本加载异常')),
    signature().catch(() => record('sign', 'failed', '请求异常')),
  ]).then(([wx, config]) => { if (wx) start(wx, config); });
}
