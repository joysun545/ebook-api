function updateJoySunHeader(shadowStyles) {
  const header = document.querySelector('body > header');
  if (!header) return;

  const orbit = document.querySelector('#home .home-visual .orbit');
  if (orbit) {
    const tabs = header.querySelector('.bar > .tabs');
    if (!tabs) return;
    const entries = [...tabs.querySelectorAll('a.tab[href]')];
    const cards = [...orbit.querySelectorAll(':scope > a[href]')];
    for (const card of cards) {
      const entry = entries.find(link => link.href === card.href);
      if (!entry) continue;
      card.replaceChildren(...Array.from(entry.children, child => child.cloneNode(true)));
      card.classList.add('joysun-orbit-entry');
    }
    // Leave any unmatched header navigation available.
    if (entries.length && entries.every(entry => cards.some(card => card.href === entry.href))) {
      tabs.hidden = true;
      header.classList.add('joysun-portal-header');
      document.body.classList.add('joysun-portal-home');
    }
    return;
  }

  const slot = header.querySelector('[data-joysun-v06]');
  const shadow = slot?.shadowRoot;
  const row = shadow?.querySelector('.jsd-row');
  const projects = row?.querySelector('.tabs');
  const current = projects?.querySelector('[aria-current="page"], .active');
  const actions = [...header.children].find(child => child.matches('nav, .actions'));
  if (!current || !actions) return;

  for (const project of projects.children) project.hidden = project !== current;
  // The E·BOOK landing page needs room for just one badge and one action.
  if (current.dataset.id === 'ebook' && header.matches('body.landing > header.sitehead')) {
    header.classList.remove('jsd-mobile-header');
    row.classList.remove('jsd-mobile-row');
    row.classList.add('ebook-identity');
  }
  const style = document.createElement('style');
  style.textContent = shadowStyles;
  shadow.append(style);
  slot.classList.add('joysun-identity-slot');
  actions.classList.add('joysun-app-actions');
  header.classList.add('joysun-app-header');
}
