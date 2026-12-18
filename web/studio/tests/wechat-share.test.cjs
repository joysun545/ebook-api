// Run with node --test web/studio/tests/wechat-share.test.cjs. No network or live tokens.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {runInNewContext} = require('node:vm');
const source = readFileSync(join(__dirname, '../wechat-share.js'), 'utf8');
const key = '12345678-1234-1234-1234-123456789abc';
const url = 'https://example.test/ebook/read/' + key + '/';
const card = {url, image:url + 'cover/' + key + '.jpg', title:'实际画册', description:'已发布的简介'};
const signature = {nonceStr:'private-nonce', appId:'wx12345678', timestamp:1234, signature:'a'.repeat(40)};

async function run({reject = false, legacy = false, response = signature, query = '?from=chat&title=a%20b'} = {}) {
  const cover = {naturalWidth:600, naturalHeight:600};
  const calls = {}, timers = new Map();
  let state, request, ready, error;
  const wx = {
    ready(fn) { ready = fn; },
    error(fn) { error = fn; },
    config(data) {
      calls.config = data;
      if (reject) error({errMsg:'config:fail_invalid_signature?token=private-value'});
      ready(); // SDK 1.6 can flush ready callbacks even after the error callback.
      ready();
    },
    updateAppMessageShareData(data) { calls.friend = data; },
    updateTimelineShareData(data) { calls.timeline = data; },
    onMenuShareAppMessage(data) { calls.oldFriend = data; },
    onMenuShareTimeline(data) { calls.oldTimeline = data; },
    checkJsApi(data) { calls.check = data; },
  };
  const context = {
    window:{wx}, URLSearchParams, location:new URL(url + query + '#page=2'),
    setTimeout(fn, ms) { timers.set(fn, ms); return fn; },
    clearTimeout(fn) { timers.delete(fn); },
    async fetch(path) {
      request = new URL(path, url);
      return {ok:true, status:200, json:async () => response};
    },
  };
  runInNewContext(source, context);
  context.configureWechatShare(key, card, legacy, cover, value => { state = value; });
  cover.onload();
  await new Promise(setImmediate);
  return {state, request, calls, timers, error};
}

test('sign the exact document, send the published link and independent channel metadata', async () => {
  const {request, calls, state} = await run();
  assert.equal(request.searchParams.get('url'), url + '?from=chat&title=a%20b');
  assert.equal(calls.config.debug, false);
  assert.equal(calls.friend.link, url);
  assert.equal(calls.friend.imgUrl, card.image);
  assert.equal(calls.friend.title, card.title);
  assert.equal(calls.friend.desc, card.description);
  assert.equal(calls.timeline.imgUrl, card.image);
  assert.equal(calls.timeline.desc, undefined);
  assert.equal(calls.oldFriend, undefined);
  calls.timeline.fail({errMsg:'fail, permission denied'});
  calls.friend.success();
  assert.equal(state.friend.status, 'ok');
  assert.equal(state.timeline.detail, 'permission denied');
  assert.doesNotMatch(JSON.stringify(state), /private-nonce|aaaaaaa/);
});

test('only a selected friend probe tags the link and thumbnail, never the signed page or canonical card', async () => {
  for (const legacy of [false, true]) {
    for (const variant of ['full', 'small', '1', 'fullx', 'small%26token', '']) {
      const query = '?from=message&shareprobe=' + variant + '&extra=private';
      const {request, calls, state} = await run({legacy, query});
      const data = legacy ? calls.oldFriend : calls.friend;
      const timeline = legacy ? calls.oldTimeline : calls.timeline;
      const active = ['full','small'].includes(variant);
      assert.equal(state.probe, active ? variant : undefined);
      assert.equal(request.searchParams.get('url'), url + query);
      assert.equal(data.link, url + (active ? '?wxcard=1' : ''));
      assert.equal(data.imgUrl, card.image + (active ? '?wxcover=' + variant : ''));
      assert.equal(data.title, card.title);
      assert.equal(data.desc, card.description);
      assert.equal(timeline.link, url);
      assert.equal(timeline.imgUrl, card.image);
    }
  }
});

test('nested, ambiguous and received links keep the default share and cover', async () => {
  for (const query of ['?next=https://example.test/?shareprobe=full', '?wxcard=1',
                       '?shareprobe=small&shareprobe=full', '?shareprobe=full&shareprobe=']) {
    const {state, calls} = await run({query});
    assert.equal(state.probe, undefined);
    assert.equal(calls.friend.link, url);
    assert.equal(calls.friend.imgUrl, card.image);
  }
});

test('failed config cannot be overwritten by ready or a successful update', async () => {
  const {calls, state} = await run({reject:true});
  assert.equal(state.config.status, 'failed');
  assert.equal(state.config.detail, 'invalid signature');
  assert.equal(calls.friend, undefined);
  assert.equal(calls.timeline, undefined);
  assert.doesNotMatch(JSON.stringify(state), /private-value/);
  const late = await run();
  late.error({errMsg:'config:invalid url domain'});
  late.calls.friend.success();
  assert.equal(late.state.config.status, 'failed');
  assert.notEqual(late.state.friend.status, 'ok');
});

test('legacy mode registers only the menu handlers, and respects unsupported channels', async () => {
  const {calls, state} = await run({legacy:true});
  assert.equal(calls.friend, undefined);
  assert.equal(calls.timeline, undefined);
  assert.equal(calls.oldFriend.link, url);
  assert.equal(calls.oldFriend.desc, card.description);
  assert.equal(calls.oldFriend.type, 'link');
  calls.check.success({checkResult:{onMenuShareTimeline:false, onMenuShareAppMessage:true}});
  assert.equal(state.timeline.status, 'failed');
  assert.equal(state.friend.status, 'legacy');
  calls.oldFriend.trigger();
  assert.match(state.friend.detail, /已触发/);
});

test('reject malformed signatures and time out missing update callbacks', async () => {
  const invalid = await run({response:{...signature, signature:'bad'}});
  assert.equal(invalid.state.sign.status, 'failed');
  assert.equal(invalid.calls.config, undefined);
  const {state, timers, calls} = await run();
  calls.friend.success();
  for (const timer of timers.keys()) timer();
  calls.timeline.success();
  assert.equal(state.friend.status, 'ok');
  assert.equal(state.timeline.status, 'failed');
});
