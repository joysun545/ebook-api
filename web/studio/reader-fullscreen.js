document.addEventListener('DOMContentLoaded', () => {
  const reader = document.getElementById('reader');
  const button = document.getElementById('readerFullscreen');
  if (!reader || !button) return;

  let fallback = false;
  function sync() {
    const active = document.fullscreenElement === reader || fallback;
    reader.classList.toggle('reader-fullscreen', active);
    button.textContent = active ? '退出全屏' : '全屏阅读';
    button.setAttribute('aria-pressed', String(active));
  }

  function exit() {
    fallback = false;
    if (document.fullscreenElement === reader) {
      void document.exitFullscreen().catch(sync);
    }
    sync();
  }

  button.addEventListener('click', async () => {
    if (document.fullscreenElement === reader || fallback) {
      exit();
      return;
    }
    if (document.fullscreenEnabled && reader.requestFullscreen) {
      try {
        await reader.requestFullscreen();
        if (reader.hidden) exit();
        else sync();
        return;
      } catch {
        if (reader.hidden) return;
      }
    }
    fallback = true;
    sync();
  });

  document.addEventListener('fullscreenchange', sync);
  document.addEventListener('keydown', event => {
    if (fallback && event.key === 'Escape') exit();
  });
  new MutationObserver(() => {
    if (reader.hidden) exit();
  }).observe(reader, {attributes: true, attributeFilter: ['hidden']});
}, {once: true});
