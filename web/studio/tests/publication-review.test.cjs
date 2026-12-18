const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {runInNewContext} = require('node:vm');
const source = readFileSync(join(__dirname, '../publication-review.js'), 'utf8');
const reader = readFileSync(join(__dirname, '../reader-share.js'), 'utf8');

function studio(api) {
  const elements = {}, timers = new Map();
  const $ = id => elements[id] ??= {
    dataset:{}, removeAttribute(name) { delete this[name]; },
    showModal() { this.open = true; },
    close() { this.open = false; this.onclose?.(); },
  };
  const context = {
    $, me:{can_create_books:true, usable:true},
    book:{id:'a', revision:1, title:'草稿', published:false}, books:[],
    busy:false, saving:null, dirty:false, document:{},
    window:{EBookDialogs:{confirm:async () => true}},
    setTimeout(fn, delay) { timers.set(fn, delay); return fn; },
    clearTimeout(fn) { timers.delete(fn); },
    lock(flag) { context.busy = flag; if (!flag) context.review.render(); },
    renderEditor() { context.review.render(); },
    renderCards() { context.review.shelf(); },
    api,
  };
  context.review = runInNewContext(source + '\npublicationReview', context);
  async function tick() {
    assert.equal(timers.size, 1);
    const [next] = timers.keys();
    timers.delete(next);
    await next();
  }
  return {context, review:context.review, $, tick, timers};
}

test('approval updates only publication state and never opens the share dialog', async () => {
  const {context, review, $, tick, timers} = studio(async (path, method, payload) => {
    if (method === 'POST') {
      assert.equal(path, 'books/a/publish/');
      assert.equal(payload.formation_confirmed, true);
      assert.equal(payload.revision, 1);
      return {...context.book, revision:2, review_status:'pending'};
    }
    assert.equal(path, 'books/a/');
    return {revision:2, title:'服务器书名', published:true, review_status:'approved', share:'key'};
  });
  await review.submit();
  assert.equal($('publish').disabled, true);
  assert.equal($('share').disabled, true);
  await tick();
  assert.equal(context.book.title, '草稿');
  assert.equal($('share').disabled, false);
  assert.equal($('shareDialog').open, undefined);
  assert.equal(timers.size, 0);
});

test('a late result does not overwrite a changed draft, switched book or another revision', async () => {
  for (const reason of ['dirty','switched','newer']) {
    const {context, review, tick} = studio(async () => {
      if (reason === 'dirty') context.dirty = true;
      if (reason === 'switched') context.book = {...context.book, id:'other'};
      return {revision:reason === 'newer' ? 2 : 1, published:true, share:'key', review_status:'approved'};
    });
    context.book.review_status = 'pending';
    review.render();
    await tick();
    assert.equal(context.book.share, undefined);
  }
});

test('a rejected update preserves the old share key and only shows the public explanation', () => {
  const {context, review, $} = studio();
  Object.assign(context.book, {review_status:'rejected', published:true, share:'old',
    share_title:'旧书名', review_message:'private moderation label'});
  review.render();
  assert.equal($('share').textContent, '分享已发布版');
  assert.equal($('share').disabled, false);
  assert.match($('reviewNotice').textContent, /所发布的内容含有违规信息，请修改后重新提交。/);
  assert.doesNotMatch($('reviewNotice').textContent, /private|草稿/);
});

test('held review submits only the original snapshot request and leaves the draft untouched', async () => {
  let submitted = 0;
  const {context, review} = studio(async (path, method, payload) => {
    submitted++;
    assert.equal(path, 'books/a/publish/');
    assert.equal(method, 'POST');
    assert.deepEqual({...payload}, {revision:1, review_held:true});
    return {revision:2, held_publication:true, review_status:'pending'};
  });
  const item = {...context.book, owned:true, held_publication:true};
  context.books = [item];
  const button = {dataset:{held:'a'}};
  context.me.can_create_books = false;
  await review.submitHeld(button);
  assert.equal(submitted, 0);
  context.me.can_create_books = true;
  await review.submitHeld(button);
  await review.submitHeld(button);
  assert.equal(submitted, 1);
  assert.equal(item.title, '草稿');
  assert.equal(item.review_status, 'pending');
  assert.equal(review.shareable(item), false);
  assert.equal(review.shareable({...item, published:true, share:'old'}), false);
});

test('verification waits for the same account and never resubmits without user action', async () => {
  const calls = [];
  const {review, $, tick, timers} = studio(async path => {
    calls.push(path);
    if (path === 'security/identity/') return {ready:false, image:'data:image/jpeg;base64,AA=='};
    if (path === 'security/identity/?status=1') return {ready:true};
    throw Object.assign(Error('verify'), {status:409, code:'wechat_review_login'});
  });
  await review.submit();
  await new Promise(setImmediate);
  assert.equal($('reviewIdentity').open, true);
  assert.equal($('reviewCode').hidden, false);
  await tick();
  assert.deepEqual(calls, ['books/a/publish/','security/identity/','security/identity/?status=1']);
  assert.equal(timers.size, 0);
  assert.match($('reviewIdentityState').textContent, /重新点击/);
});

test('a binding prerequisite is shown without a misleading wait loop', async () => {
  const {review, $, timers} = studio(async path => {
    if (path === 'security/identity/') return {ready:false, binding_hint:'请先完成微信绑定。'};
    throw Object.assign(Error('verify'), {status:409, code:'wechat_review_login'});
  });
  await review.submit();
  await new Promise(setImmediate);
  assert.equal($('reviewIdentityState').textContent, '请先完成微信绑定。');
  assert.equal($('reviewInstructions').hidden, true);
  assert.equal(timers.size, 0);
});

test('guest and expired sessions hide WeChat menus without registering share APIs', () => {
  const shareKey = '12345678-1234-1234-1234-123456789abc';
  for (const expired of [false,true]) {
    const events = {}, calls = [];
    const attach = (name, fn) => { events[name] = fn; };
    const context = {
      document:{querySelector:() => expired, addEventListener:attach},
      shareKey, readData:{can_share:false},
      location:{pathname:'/ebook/read/' + shareKey + '/', search:'?shareprobe=small', hash:'#friend'},
      window:{wx:{hideOptionMenu:() => calls.push('hide')}, addEventListener:attach},
    };
    runInNewContext(reader, context);
    if (expired) events['ebook:public-reader-ready']();
    else assert.equal(events['ebook:public-reader-ready'], undefined);
    context.window.WeixinJSBridge = {call:name => calls.push(name)};
    events.WeixinJSBridgeReady();
    assert.deepEqual(calls, ['hide','hide','hideOptionMenu']);
  }
});
