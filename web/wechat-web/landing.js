(() => {
  const params = new URLSearchParams(location.search);
  const next = params.get('next');
  function open() {
    const query = next ? '?' + new URLSearchParams({next}) : '';
    location.assign('/ebook/login/wechat/' + query);
  }
  document.querySelectorAll('.login-trigger').forEach(button => button.addEventListener('click', open));
  if (params.get('login') === '1') open();
})();
