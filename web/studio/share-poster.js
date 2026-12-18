// Compose a temporary, long-pressable poster in the browser. No uploads or third-party assets.
async function createSharePoster(card, code) {
  const page = new URL(card.url, location.href);
  const image = new URL(card.image, location.href);
  if (page.origin !== location.origin || !/^\/ebook\/read\/[\da-f-]{36}\/$/i.test(page.pathname) ||
      image.origin !== page.origin || !image.pathname.startsWith(page.pathname + 'cover/')) {
    throw Error('封面地址不匹配');
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  const cover = new Image();
  try {
    const response = await fetch(image, {mode:'same-origin', redirect:'error', signal:controller.signal});
    if (!response.ok) throw Error('封面不可用');
    cover.src = URL.createObjectURL(await response.blob());
    try { await cover.decode(); } finally { URL.revokeObjectURL(cover.src); }
  } finally { clearTimeout(timer); }

  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d');
  const ink = '#153e32', gold = '#caa66c';
  const titleFont = 'bold 56px "Songti SC", "Noto Serif CJK SC", serif';
  const bodyFont = '36px sans-serif';
  function lines(text, font, limit) {
    ctx.font = font;
    const rows = [''];
    for (const char of text.trim().replace(/\s+/g, ' ')) {
      const i = rows.length - 1;
      if (ctx.measureText(rows[i] + char).width <= 786) rows[i] += char;
      else if (rows.length < limit) rows.push(char);
      else { rows[i] = Array.from(rows[i]).slice(0, -1).join('') + '…'; break; }
    }
    return rows;
  }
  const title = lines(card.title, titleFont, 3);
  const description = lines(card.description, bodyFont, 4);
  const footer = 795 + title.length * 76 + description.length * 54;
  canvas.width = 900;
  canvas.height = footer + 490;
  function rect(color, x, y, w, h) {
    ctx.fillStyle = color;
    ctx.fillRect(x, y, w, h);
  }
  function label(text, font, color, x, y, align = 'left') {
    ctx.fillStyle = color;
    ctx.font = font;
    ctx.textAlign = align;
    ctx.fillText(text, x, y);
  }
  rect('#faf8f0', 0, 0, 900, canvas.height);
  rect(ink, 0, 0, 900, 422);
  label('E·BOOK', 'bold 50px Georgia, serif', '#fffdf7', 56, 80);
  rect(gold, 300, 61, 345, 2);
  label('企业画册', '38px sans-serif', '#fffdf7', 844, 77, 'right');
  ctx.shadowColor = 'rgba(19,39,30,.22)';
  ctx.shadowBlur = 32;
  ctx.shadowOffsetY = 16;
  ctx.drawImage(cover, 150, 124, 600, 600);
  ctx.shadowColor = 'transparent';
  title.forEach((row, i) => label(row, titleFont, ink, 450, 820 + i * 76, 'center'));
  description.forEach((row, i) => label(row, bodyFont, '#52645b', 450, 810 + title.length * 76 + i * 54, 'center'));
  rect(gold, 56, footer, 788, 2);
  rect(gold, 56, footer + 138, 76, 6);
  label('在线阅读', 'bold 56px sans-serif', ink, 56, footer + 237);
  label('长按识别二维码', '36px sans-serif', '#52645b', 56, footer + 310);

  // Integer module boundaries with at least four clear modules on every side.
  const count = code.getModuleCount();
  const unit = Math.floor(405 / (count + 8));
  const inset = Math.floor((405 - count * unit) / 2);
  rect('#fff', 439, footer + 42, 405, 405);
  ctx.fillStyle = '#000';
  for (let y = 0; y < count; y++) {
    for (let x = 0; x < count; x++) {
      if (code.isDark(y, x)) ctx.fillRect(439 + inset + x * unit, footer + 42 + inset + y * unit, unit, unit);
    }
  }
  const poster = new Image();
  poster.alt = card.title + ' · 长按识别二维码阅读';
  poster.src = canvas.toDataURL('image/png');
  await poster.decode();
  return poster;
}
