// Shared in-page dialogs for the mobile browser and the WeChat WebView.
(() => {
  if (window.EBookDialogs) return;

  function ask({title, message, initial, label = '名称', confirmLabel = '确定'}) {
    return new Promise(resolve => {
      const dialog = document.createElement('dialog');
      dialog.className = 'ebook-action-dialog';
      dialog.style.cssText = 'box-sizing:border-box;width:min(440px,92vw);padding:20px;border:1px solid #dce2d9;border-radius:14px;background:#fff;color:#203930';
      const form = document.createElement('form');
      const heading = document.createElement('h2');
      heading.id = 'ebook-action-title';
      heading.textContent = title;
      dialog.setAttribute('aria-labelledby', heading.id);
      dialog.append(form);
      form.append(heading);
      let input;
      if (initial !== undefined) {
        const field = document.createElement('label');
        field.textContent = label;
        input = document.createElement('input');
        input.value = initial;
        input.maxLength = 100;
        input.required = true;
        input.style.cssText = 'display:block;width:100%;box-sizing:border-box;margin:8px 0 16px';
        field.append(input);
        form.append(field);
      }
      if (message) {
        const paragraph = document.createElement('p');
        paragraph.textContent = message;
        form.append(paragraph);
      }
      const actions = document.createElement('div');
      actions.style.cssText = 'display:flex;justify-content:flex-end;gap:8px;margin-top:16px';
      const cancel = document.createElement('button');
      cancel.type = 'button';
      cancel.textContent = '取消';
      const proceed = document.createElement('button');
      proceed.type = 'submit';
      proceed.className = 'primary';
      proceed.textContent = confirmLabel;
      actions.append(cancel, proceed);
      form.append(actions);

      function finish(value) {
        dialog.remove();
        resolve(value);
      }
      cancel.addEventListener('click', () => finish(null));
      dialog.addEventListener('cancel', event => {
        event.preventDefault();
        finish(null);
      });
      form.addEventListener('submit', event => {
        event.preventDefault();
        const value = input ? input.value.trim() : true;
        if (!value) { input.focus(); return; }
        finish(value);
      });
      document.body.append(dialog);
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else {
        dialog.setAttribute('open', '');
        dialog.setAttribute('role', 'dialog');
        dialog.style.cssText += ';position:fixed;inset:0;margin:auto;height:max-content;z-index:10000;box-shadow:0 0 0 100vmax #0006';
      }
      if (input) { input.focus(); input.select(); }
      else cancel.focus();
    });
  }

  window.EBookDialogs = {
    text: (title, initial, label, confirmLabel) => ask({title, initial, label, confirmLabel}),
    confirm: message => ask({title: '确认操作', message}),
    async copy(field) {
      try {
        await navigator.clipboard.writeText(field.value);
        return true;
      } catch (_) {
        field.focus();
        field.select();
        field.setSelectionRange(0, field.value.length);
        try { return document.execCommand('copy'); } catch (_) { return false; }
      }
    },
  };
})();
