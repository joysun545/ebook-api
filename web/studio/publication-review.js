// Only the server can promote a draft to the public snapshot.
const publicationReview = (() => {
  const rejected = '所发布的内容含有违规信息，请修改后重新提交。';
  const pending = item => item.review_status === 'pending';
  const shareable = item => Boolean(item?.published && item.share && !item.held_publication);
  const previous = item => shareable(item) && (item.review_status !== 'approved'
    || (item.share_title && item.share_title !== item.title));
  let timer;

  function label(item) {
    if (!item.owned) return '已发布';
    if (!me.usable) return '已冻结';
    if (pending(item)) return item.published ? '更新审核中' : '审核中';
    if (item.review_status === 'rejected') return '未通过';
    if (item.review_status === 'error') return '需重试';
    if (item.held_publication) return '待补审';
    return item.published ? '已发布' : '草稿';
  }

  // A shelf refresh must leave active editors and open share cards alone.
  function shelf() {
    clearTimeout(timer);
    if (!books.some(pending)) return;
    const current = books;
    timer = setTimeout(async () => {
      if ($('shelf').hidden || books !== current) return;
      if (!document.hidden) {
        try {
          const data = await api('books/');
          if ($('shelf').hidden || books !== current) return;
          const known = new Map(current.map(item => [item.id, item]));
          if (data.books.some(item => known.get(item.id)?.review_status !== item.review_status)
              || data.books.length !== current.length) {
            books = data.books;
            renderCards();
          }
        } catch { /* Retry on the next tick. */ }
      }
      if (!$('shelf').hidden && books === current) shelf();
    }, 10000);
  }

  function render() {
    if (!book || $('editor').hidden) return;
    clearTimeout(timer);
    $('publish').disabled = busy || !me?.can_create_books || pending(book);
    $('publish').textContent = pending(book) ? '审核中' : '提交审核';
    $('share').disabled = busy || !shareable(book);
    $('share').textContent = previous(book) ? '分享已发布版' : '分享';
    $('unpublish').disabled = busy || !(book.published || pending(book));
    $('unpublish').textContent = (book.published || book.held_publication) ? '撤销发布' : '撤回审核';
    $('unpublish').hidden = !book.published && !pending(book);
    const notice = $('reviewNotice');
    const status = book.review_status;
    const text = {
      pending: '审核通过后自动发布。继续编辑将撤回本次审核。',
      approved: '审核通过，画册已发布。',
      rejected,
      error: book.review_message || '审核暂时无法完成，请稍后重新提交。',
    }[status] || '';
    notice.dataset.status = status;
    const held = book.held_publication && !pending(book);
    notice.textContent = text + (previous(book) ? '当前分享的是已发布版本。' : '')
      + (held ? '原发布版已暂停访问，可返回书架补审。' : '');
    notice.hidden = !notice.textContent;
    if (pending(book) && !busy) timer = setTimeout(poll, 5000);
  }

  async function poll() {
    const current = book;
    const unchanged = () => current === book && !$('editor').hidden && !busy && !dirty && !saving;
    if (!unchanged()) return;
    if (document.hidden) return render();
    try {
      const result = await api('books/' + current.id + '/');
      if (!unchanged()) return;
      if (result.revision !== current.revision) {
        $('reviewNotice').textContent = '画册已在其他窗口修改，请返回书架重新打开。';
        return;
      }
      // Do not replace any editable fields, input values or cursor positions.
      for (const key of ['review_status','review_message','published','share','share_title','share_image','held_publication']) {
        current[key] = result[key];
      }
      render();
    } catch {
      if (!unchanged()) return;
      $('reviewNotice').textContent = '暂时无法获取审核进度，正在重试。';
      timer = setTimeout(poll, 10000);
    }
  }

  function verifyIdentity(held = false) {
    const dialog = $('reviewIdentity');
    const code = $('reviewCode');
    const state = $('reviewIdentityState');
    const check = $('checkReviewIdentity');
    let retry;
    code.hidden = true;
    code.removeAttribute('src');
    $('reviewInstructions').hidden = check.hidden = false;
    $('closeReviewIdentity').textContent = '关闭';
    state.textContent = '正在检测发布身份…';
    dialog.onclose = () => {
      clearTimeout(retry);
      check.onclick = null;
    };
    async function refresh(initial) {
      clearTimeout(retry);
      check.disabled = true;
      try {
        const result = await api('security/identity/' + (initial ? '' : '?status=1'));
        if (!dialog.open || check.onclick !== manual) return;
        if (result.ready) {
          $('reviewInstructions').hidden = check.hidden = true;
          state.textContent = held ? '身份已验证，请回到书架重新点击「补审原发布版」。'
                                    : '身份已验证，请返回编辑器重新点击「提交审核」。';
          $('closeReviewIdentity').textContent = held ? '返回书架' : '返回编辑器';
          return;
        }
        $('reviewInstructions').hidden = Boolean(result.binding_hint);
        if (result.binding_hint) {
          state.textContent = result.binding_hint;
          return;
        }
        if (initial && /^data:image\/(?:png|jpe?g);base64,/i.test(result.image || '')) {
          code.src = result.image;
          code.hidden = false;
        }
        state.textContent = '等待小程序验证，完成后此处会自动更新。';
      } catch {
        if (!dialog.open || check.onclick !== manual) return;
        state.textContent = '暂时无法检测发布身份，正在重试。';
      } finally {
        if (check.onclick === manual) check.disabled = false;
      }
      retry = setTimeout(() => refresh(false), 5000);
    }
    const manual = () => refresh(code.hidden);
    check.onclick = manual;
    dialog.showModal();
    refresh(true);
  }

  async function submit() {
    if (!book || !me?.can_create_books || pending(book) || busy || dirty || saving) return;
    if (book.held_publication && !await window.EBookDialogs.confirm(
      '当前草稿通过审核后将替换原发布版并沿用原链接。如需恢复原发布版，请取消并在书架选择「补审原发布版」。确认提交当前草稿？'
    )) return;
    lock(true);
    try {
      book = await api('books/' + book.id + '/publish/', 'POST',
                       {revision:book.revision, formation_confirmed:true});
      renderEditor();
    } catch (error) {
      if (error.status !== 409 || error.code !== 'wechat_review_login') throw error;
      verifyIdentity();
    } finally {
      lock(false);
    }
  }

  async function submitHeld(button) {
    const item = books.find(row => row.id === button.dataset.held);
    if (!me?.can_create_books || !item?.owned || !item.held_publication || pending(item)) return;
    if (!await window.EBookDialogs.confirm(
      '原链接已暂停访问。补审通过后恢复原发布版和原链接，当前草稿会保留。确认提交原发布版？'
    )) return;
    button.disabled = true;
    try {
      const result = await api('books/' + item.id + '/publish/', 'POST',
                               {revision:item.revision, review_held:true});
      if (!$('shelf').hidden && books.includes(item)) {
        Object.assign(item, result);
        renderCards();
      }
    } catch (error) {
      if (error.status !== 409 || error.code !== 'wechat_review_login') throw error;
      verifyIdentity(true);
    } finally {
      button.disabled = false;
    }
  }

  async function revoke() {
    if (busy) return;
    const question = book.published || book.held_publication
      ? (pending(book) ? '本次审核也将撤回。' : '') + '撤销发布后原分享链接将永久失效，是否继续？'
      : '撤回本次审核并保留草稿？';
    if (!await window.EBookDialogs.confirm(question)) return;
    await flush();
    lock(true);
    try {
      book = await api('books/' + book.id + '/publish/', 'DELETE', {revision:book.revision});
      renderEditor();
      toast('画册已转为草稿');
    } finally {
      lock(false);
    }
  }

  return {shareable, previous, label, shelf, render, submit, submitHeld, revoke};
})();
