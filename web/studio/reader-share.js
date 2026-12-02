document.addEventListener('DOMContentLoaded', () => {
  const match = location.pathname.match(/^\/ebook\/read\/([0-9a-f-]{36})\/$/i);
  const button = document.getElementById('readerShare');
  if (!match || !button) return;

  const signIn = document.getElementById('readerShareSignIn');
  const loginURL = () => '/ebook/login/wechat/?next=' + encodeURIComponent(location.pathname + '#page=' + readIndex);
  document.getElementById('readerSignup')?.addEventListener('click', () => location.assign(loginURL()));
  button.hidden = false;
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      const csrf = document.cookie.split('; ').find(value => value.startsWith('ebook_csrf='));
      const response = await fetch(`/ebook/api/read/${match[1]}/share/`, {
        method: 'POST',
        headers: csrf ? {'X-CSRFToken': decodeURIComponent(csrf.slice('ebook_csrf='.length))} : {},
      });
      if (response.status === 401) {
        signIn.querySelector('a').href = loginURL();
        signIn.showModal();
        return;
      }
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || '暂时无法分享，请稍后重试');
      document.getElementById('shareUrl').value = new URL(result.url, location.origin).href;
      document.getElementById('shareDialog').showModal();
    } catch (error) {
      toast(error instanceof SyntaxError ? '暂时无法分享，请稍后重试' : error.message);
    } finally {
      button.disabled = false;
    }
  });
});
