document.addEventListener('DOMContentLoaded', () => {
  const reader = document.getElementById('reader');
  const button = document.getElementById('readerFullscreen');
  const viewport = document.getElementById('readViewport');
  if (!reader || !button || !viewport) return;

  const viewportMeta = document.querySelector('meta[name="viewport"]');
  const originalViewport = viewportMeta?.content;
  const portraitTouch = matchMedia('(orientation: portrait) and (pointer: coarse), (orientation: portrait) and (max-width: 700px)');
  let fallback = false;

  function syncViewport(active) {
    if (!viewportMeta || !originalViewport) return;
    const content = active && portraitTouch.matches
      ? originalViewport.replace(/,?\s*viewport-fit=[^,]+/i, '') + ', viewport-fit=cover'
      : originalViewport;
    if (viewportMeta.content !== content) viewportMeta.content = content;
  }
  function syncBackground() {
    const root = document.documentElement;
    const active = !reader.hidden && portraitTouch.matches &&
      reader.classList.contains('reader-fullscreen');
    root.classList.toggle('ebook-fullscreen-scene', active);
    if (active) {
      root.style.setProperty('--ebook-fullscreen-image', viewport.style.backgroundImage || 'none');
      root.style.setProperty('--ebook-fullscreen-color', reader.style.backgroundColor || '#18241e');
    } else {
      root.style.removeProperty('--ebook-fullscreen-image');
      root.style.removeProperty('--ebook-fullscreen-color');
    }
  }

  function sync() {
    const active = document.fullscreenElement === reader || fallback;
    const changed = reader.classList.contains('reader-fullscreen') !== active;
    reader.classList.toggle('reader-fullscreen', active);
    syncViewport(active);
    syncBackground();
    button.textContent = active ? '退出全屏' : '全屏阅读';
    button.setAttribute('aria-pressed', String(active));
    if (changed && !reader.hidden) requestAnimationFrame(() => window.renderReader?.());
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

  let mousePress;
  viewport.addEventListener('pointerdown', event => {
    mousePress = undefined;
    if (!reader.classList.contains('reader-fullscreen') || event.pointerType !== 'mouse' ||
        event.button !== 0 || event.target.closest('button, a, input')) return;
    mousePress = {id: event.pointerId, x: event.clientX, y: event.clientY};
  });
  viewport.addEventListener('pointermove', event => {
    if (mousePress?.id === event.pointerId &&
        Math.hypot(event.clientX - mousePress.x, event.clientY - mousePress.y) > 8) {
      mousePress = undefined;
    }
  });
  viewport.addEventListener('pointerup', event => {
    const press = mousePress;
    mousePress = undefined;
    if (!press || press.id !== event.pointerId ||
        !reader.classList.contains('reader-fullscreen') ||
        Math.hypot(event.clientX - press.x, event.clientY - press.y) > 8) return;
    const bounds = viewport.getBoundingClientRect();
    const direction = event.clientX < bounds.left + bounds.width / 2 ? 'prev' : 'next';
    document.getElementById(direction).click();
  });
  viewport.addEventListener('pointercancel', () => { mousePress = undefined; });

  const sceneObserver = new MutationObserver(syncBackground);
  sceneObserver.observe(viewport, {attributes: true, attributeFilter: ['style']});
  sceneObserver.observe(reader, {attributes: true, attributeFilter: ['style']});
  document.addEventListener('fullscreenchange', sync);
  portraitTouch.addEventListener('change', sync);
  document.addEventListener('keydown', event => {
    if (fallback && event.key === 'Escape') exit();
  });
  new MutationObserver(() => {
    if (reader.hidden) exit();
  }).observe(reader, {attributes: true, attributeFilter: ['hidden']});
}, {once: true});
