// Share card: a 1080 x 1920 story image of a piece of the canvas, with the
// painter's name, avatar and a few stats, in the spirit of a year-end
// "wrapped" card. Pure drawing: app.js picks the area and gathers the data.
//
// Three styles, each with only the main things: name, username, avatar, the
// art, how many of your pixels are in it, the hashtag and a QR code.
//   duotone a cream two-ink card: slashes, pixel suits, the name huge at the bottom
//   arcade  the art on a retro CRT monitor under an 80s-logo name
//   hero    an RPG character card: level badge, name banner, the art as the scene
//   poster  colour on top, black below, the art across the split
//   deck    the art on a pixel playing card with a name panel underneath
//   mosaic  a black name card with a column of pixel squares in the art's colours
// Everything is drawn on whole pixels so the card stays crisp when scaled.

export const CARD_W = 1080, CARD_H = 1920;
export const HASHTAG = '#pixelpartytandem';
export const PARTY_URL = 'https://saharshbaiju.github.io/tandem/easteregg/';
export const STYLES = [
  { id: 'duotone', name: 'Duotone' }, { id: 'arcade', name: 'Arcade' }, { id: 'hero', name: 'Hero' },
  { id: 'poster', name: 'Poster' }, { id: 'deck', name: 'Card deck' }, { id: 'mosaic', name: 'Mosaic' },
];

// QR code for PARTY_URL (version 4, error correction M), made with
// `qrencode -l M -m 0`. The URL never changes, so the page needs no QR library.
const QR = [
  '111111101101110011111111001111111', '100000101111110010101011001000001',
  '101110100011100011001001001011101', '101110101110101010011010101011101',
  '101110100101111001001000101011101', '100000100100101001111110001000001',
  '111111101010101010101010101111111', '000000001101000001101010000000000',
  '101101110000000011110100101001011', '001011001011000010110101001101101',
  '000010111100001001000111111111011', '010001011110011100111000000101000',
  '110001101000100000100010010111000', '110001011110000010100100100100110',
  '000110111000100110000010101100100', '001000010111001010011100011011100',
  '100101111000010100110111011011100', '000011001101101111101011101011011',
  '101111101001101101000010100110110', '111101011000011100011011011010001',
  '101010100100001000101111000001100', '101011011101011100100101011101101',
  '000011101111010011100101001101011', '010111000010101010010010101101010',
  '100001111110010101000010111110000', '000000001101110111010101100011010',
  '111111101001000000011101101010000', '100000101110010110000111100011111',
  '101110100101100001011001111110110', '101110101100111001111011000101001',
  '101110101101001000110100101101100', '100000100010011111010010101110001',
  '111111101001110101100101001010100',
];

/* ------------------------------------------------------------- colours */

const BLACK = '#0A0A0A', WHITE = '#FFFFFF', MUTED = '#8A9099', LINE = '#262626', GOLD = '#F5B800';

function rgb(hex) { const n = parseInt(hex.slice(1), 16); return [n >> 16, (n >> 8) & 255, n & 255]; }
function luma(hex) {
  const [r, g, b] = rgb(hex).map(v => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; });
  return .2126 * r + .7152 * g + .0722 * b;
}
function saturation(hex) {
  const [r, g, b] = rgb(hex), mx = Math.max(r, g, b), mn = Math.min(r, g, b);
  return mx === 0 ? 0 : (mx - mn) / mx;
}
function mix(a, b, t) {
  const A = rgb(a), B = rgb(b);
  return '#' + A.map((v, i) => Math.round(v + (B[i] - v) * t).toString(16).padStart(2, '0')).join('');
}
// Text colour that reads on a background.
function inkOn(bg) { return luma(bg) > .36 ? BLACK : WHITE; }

// Card themes. "art" takes the boldest common colour of the piece itself, so
// every card looks like its own art; the rest are the party's colours.
export const THEMES = [
  { id: 'art', name: 'From your art' },
  { id: 'gold', name: 'Tandem gold', accent: GOLD },
  { id: 'red', name: 'Santa red', accent: '#E5161B' },
  { id: 'ice', name: 'Ice', accent: '#5FD3F3' },
  { id: 'pine', name: 'Pine', accent: '#1F8A4C' },
  { id: 'aurora', name: 'Aurora', accent: '#9B5CFF' },
];

// The art theme: the most used colour that is bright and colourful enough to
// carry a poster (not near-black, near-white or grey); gold when there is none.
export function artAccent(counts) {
  const good = [...counts].filter(([hex]) => {
    const l = luma(hex);
    return l > .06 && l < .8 && saturation(hex) > .35;
  }).sort((a, b) => b[1] - a[1]);
  return good.length ? good[0][0] : GOLD;
}

/* -------------------------------------------------------------- drawing */

function font(ctx, size, family, weight = '') { ctx.font = `${weight} ${size}px ${family}`.trim(); }
const ARCHIVO = 'Archivo, system-ui, sans-serif';
const PIXEL = '"Press Start 2P", monospace';
const MONO = '"Geist Mono", ui-monospace, monospace';

// Largest font size (<= max) at which `text` fits in `width`.
function fitText(ctx, text, width, max, min, family, weight) {
  for (let s = max; s > min; s -= 2) { font(ctx, s, family, weight); if (ctx.measureText(text).width <= width) return s; }
  font(ctx, min, family, weight);
  return min;
}
// Shorten with an ellipsis until it fits (for names that are long even at the minimum size).
function clip(ctx, text, width) {
  if (ctx.measureText(text).width <= width) return text;
  while (text.length > 1 && ctx.measureText(text + '…').width > width) text = text.slice(0, -1);
  return text + '…';
}

function drawGrid(ctx, grid, ink, x, y, k) {
  grid.forEach((row, gy) => row.forEach((c, gx) => {
    if (c !== '.') { ctx.fillStyle = ink[c]; ctx.fillRect(x + gx * k, y + gy * k, k, k); }
  }));
}

// Where the art goes: scaled in whole pixels (at most 56 per square) and
// centred in its box.
const MOUNT = 14;
function artLayout(d, box) {
  const { w, h } = d.art;
  const k = Math.max(1, Math.min(56, Math.floor(Math.min((box.w - MOUNT * 2) / w, (box.h - MOUNT * 2) / h))));
  const W = w * k, H = h * k;
  return { k, W, H, x: Math.round(box.x + (box.w - W) / 2), y: Math.round(box.y + (box.h - H) / 2) };
}

// The art on a white mount with a hard shadow, like a sticker.
function art(ctx, d, { k, W, H, x, y }) {
  const { w, h } = d.art, mount = MOUNT;
  ctx.fillStyle = BLACK; ctx.fillRect(x - mount + 18, y - mount + 18, W + mount * 2, H + mount * 2);
  ctx.fillStyle = WHITE; ctx.fillRect(x - mount, y - mount, W + mount * 2, H + mount * 2);
  for (let gy = 0; gy < h; gy++) for (let gx = 0; gx < w; gx++) {
    ctx.fillStyle = d.art.color(gx, gy);
    ctx.fillRect(x + gx * k, y + gy * k, k, k);
  }
  return { x: x - mount, y: y - mount, w: W + mount * 2, h: H + mount * 2 };
}

function footer(ctx, accent, top = 1660) {
  ctx.fillStyle = LINE; ctx.fillRect(72, top, CARD_W - 144, 2);
  // QR, on a white tile with a two-module quiet zone
  const m = 5, quiet = m * 2, size = QR.length * m + quiet * 2;
  const qx = CARD_W - 72 - size, qy = top + 36;
  ctx.fillStyle = WHITE; ctx.fillRect(qx, qy, size, size);
  ctx.fillStyle = BLACK;
  QR.forEach((row, y) => { for (let x = 0; x < row.length; x++) if (row[x] === '1') ctx.fillRect(qx + quiet + x * m, qy + quiet + y * m, m, m); });
  // hashtag and where to go
  const tag = luma(accent) < .03 ? GOLD : accent;
  ctx.textAlign = 'left'; ctx.textBaseline = 'top';
  ctx.fillStyle = tag === BLACK ? GOLD : tag;
  font(ctx, 30, PIXEL); ctx.fillText(HASHTAG, 72, qy + 8);
  ctx.fillStyle = WHITE; font(ctx, 30, MONO, 600);
  ctx.fillText('Paint with us. Scan the code or go to', 72, qy + 74);
  ctx.fillStyle = MUTED; font(ctx, 26, MONO);
  ctx.fillText('saharshbaiju.github.io/tandem/easteregg', 72, qy + 118);
}


/* ------------------------------------------------------------ deck style */
// A second look: the art on a pixel playing card, the name stacked down one
// corner and upside down in the opposite one, and a panel underneath with
// the full name and your pixels in the piece.


// A box with stepped (pixel-rounded) corners.
function pixBox(ctx, x, y, w, h, s, color) {
  ctx.fillStyle = color;
  ctx.fillRect(x + 2 * s, y, w - 4 * s, h);
  ctx.fillRect(x + s, y + s, w - 2 * s, h - 2 * s);
  ctx.fillRect(x, y + 2 * s, w, h - 4 * s);
}

function drawDeck(ctx, d, accent) {
  // table: black with a faint checker in the accent colour
  ctx.fillStyle = BLACK; ctx.fillRect(0, 0, CARD_W, CARD_H);
  ctx.fillStyle = mix(BLACK, accent, .09);
  for (let y = 0; y < CARD_H; y += 48) for (let x = (y / 48) % 2 ? 48 : 0; x < CARD_W; x += 96) ctx.fillRect(x, y, 48, 48);

  // header: logo and the party, centred
  const k = 4, lw = d.logo.grid[0].length * k;
  font(ctx, 40, ARCHIVO, 800);
  const tw = ctx.measureText('Tandem').width, hx = (CARD_W - lw - 20 - tw) / 2;
  drawGrid(ctx, d.logo.grid, d.logo.ink, hx, 52, k);
  ctx.fillStyle = WHITE; ctx.textAlign = 'left'; ctx.textBaseline = 'top';
  ctx.fillText('Tandem', hx + lw + 20, 50);
  font(ctx, 14, PIXEL); ctx.fillStyle = MUTED; ctx.textAlign = 'center';
  ctx.fillText('PIXEL PARTY', CARD_W / 2, 118);

  // the playing card
  const cx = 140, cy = 170, cw = 800, ch = 1110, s = 8;
  pixBox(ctx, cx + 16, cy + 16, cw, ch, s, '#000000');
  pixBox(ctx, cx - 6, cy - 6, cw + 12, ch + 12, s, '#C9D4E8');
  const face = mix(accent, WHITE, .84);
  pixBox(ctx, cx, cy, cw, ch, s, face);
  // corner name, one letter a line, and the same upside down
  const word = (d.name.split(/\s+/)[0] || d.name).toUpperCase().slice(0, 8);
  const ls = word.length > 6 ? 46 : 56, lh = ls + 10;
  const corner = () => {
    ctx.fillStyle = BLACK; font(ctx, ls, PIXEL); ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    [...word].forEach((c, i) => ctx.fillText(c, cx + 62, cy + 40 + i * lh));
  };
  corner();
  ctx.save(); ctx.translate(cx * 2 + cw, cy * 2 + ch); ctx.rotate(Math.PI); corner(); ctx.restore();
  if (d.handle) {
    ctx.fillStyle = mix(face, BLACK, .55); font(ctx, 26, MONO, 600); ctx.textAlign = 'left'; ctx.textBaseline = 'bottom';
    ctx.fillText(clip(ctx, '@' + d.handle, cw - 260), cx + 40, cy + ch - 34);
  }
  // the art between the corner columns
  const at = artLayout(d, { x: cx + 120, y: cy + 50, w: cw - 240, h: ch - 100 });
  art(ctx, d, at);

  // name panel: the name, and your pixels in a white box
  const px = 100, py = 1324, pw = CARD_W - 200, ph = 300;
  pixBox(ctx, px, py, pw, ph, s, '#3A4046');
  ctx.fillStyle = WHITE; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
  const title = d.name.toUpperCase();
  fitText(ctx, title, pw - 80, 34, 18, PIXEL);
  ctx.fillText(clip(ctx, title, pw - 80), CARD_W / 2, py + 30);
  pixBox(ctx, px + 24, py + 92, pw - 48, 184, s, WHITE);
  font(ctx, 72, PIXEL);
  const num = String(d.stats.mine), nw = ctx.measureText(num).width;
  font(ctx, 24, PIXEL);
  const lab = 'PIXELS PAINTED', lw2 = ctx.measureText(lab).width, gap = 28;
  const x0 = (CARD_W - nw - gap - lw2) / 2;
  ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
  ctx.fillStyle = '#E5161B'; font(ctx, 72, PIXEL); ctx.fillText(num, x0, py + 92 + 96);
  ctx.fillStyle = BLACK; font(ctx, 24, PIXEL); ctx.fillText(lab, x0 + nw + gap, py + 92 + 96);

  ctx.fillStyle = BLACK; ctx.fillRect(0, 1652, CARD_W, CARD_H - 1652);
  footer(ctx, accent, 1676);
}


/* ---------------------------------------------------------- poster style */
// Colour on top, black below, split through the middle of the art with a row
// of pixel teeth like a knit hem. Name and avatar above, one number below.

function drawPoster(ctx, d, accent) {
  const ink = inkOn(accent);
  const at = artLayout(d, { x: 72, y: 430, w: CARD_W - 144, h: 900 });
  const split = Math.round((at.y + at.H / 2) / 24) * 24, t = 24;
  ctx.fillStyle = BLACK; ctx.fillRect(0, 0, CARD_W, CARD_H);
  ctx.fillStyle = accent; ctx.fillRect(0, 0, CARD_W, split);
  for (let x = 0; x < CARD_W; x += t * 2) ctx.fillRect(x, split, t, t);

  // brand
  const k = 5, y0 = 72;
  drawGrid(ctx, d.logo.grid, d.logo.ink, 72, y0, k);
  const tx = 72 + d.logo.grid[0].length * k + 24;
  ctx.fillStyle = ink; ctx.textBaseline = 'top'; ctx.textAlign = 'left';
  font(ctx, 46, ARCHIVO, 800); ctx.fillText('Tandem', tx, y0 - 4);
  font(ctx, 16, PIXEL); ctx.globalAlpha = .75; ctx.fillText('PIXEL PARTY', tx + 2, y0 + 50); ctx.globalAlpha = 1;

  // painter: avatar, name, username
  const top = 210, av = d.avatar, ak = Math.floor(132 / Math.max(av.width, av.height));
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(av, 72, top + (150 - av.height * ak) / 2, av.width * ak, av.height * ak);
  const nx = 72 + av.width * ak + 36, nw = CARD_W - 72 - nx;
  ctx.fillStyle = ink;
  font(ctx, 20, PIXEL); ctx.globalAlpha = .75; ctx.fillText('PAINTED BY', nx, top + 6); ctx.globalAlpha = 1;
  const name = d.name.toUpperCase(), size = fitText(ctx, name, nw, 104, 54, ARCHIVO, 800);
  ctx.fillText(clip(ctx, name, nw), nx, top + 40 + (104 - size) * .6);
  if (d.handle) {
    font(ctx, 30, MONO, 600); ctx.globalAlpha = .8;
    ctx.fillText(clip(ctx, '@' + d.handle, nw), nx, top + 152);
    ctx.globalAlpha = 1;
  }

  const frame = art(ctx, d, at);

  // one number: your pixels in the piece
  const ny = Math.max(1300, frame.y + frame.h + 60);
  ctx.fillStyle = WHITE; ctx.textBaseline = 'alphabetic'; ctx.textAlign = 'left';
  font(ctx, 150, ARCHIVO, 800);
  const num = String(d.stats.mine), w = ctx.measureText(num).width;
  ctx.fillText(num, 66, ny + 130);
  ctx.fillStyle = luma(accent) < .03 ? GOLD : accent;
  font(ctx, 24, PIXEL); ctx.fillText('PIXELS', 72 + w + 28, ny + 86);
  ctx.fillStyle = MUTED; ctx.fillText('PAINTED HERE', 72 + w + 28, ny + 126);

  footer(ctx, accent, 1676);
}

/* ------------------------------------------------------- shared helpers */

// The QR code at m pixels a module with a 2-module quiet zone; returns its size.
function qr(ctx, x, y, m, dark = BLACK, light = WHITE) {
  const quiet = m * 2, size = QR.length * m + quiet * 2;
  ctx.fillStyle = light; ctx.fillRect(x, y, size, size);
  ctx.fillStyle = dark;
  QR.forEach((row, ry) => { for (let rx = 0; rx < row.length; rx++) if (row[rx] === '1') ctx.fillRect(x + quiet + rx * m, y + quiet + ry * m, m, m); });
  return size;
}

// Tiny pixel icons, 7 x 7 ('#' filled).
const ICONS = {
  heart: ['.##.##.', '#######', '#######', '#######', '.#####.', '..###..', '...#...'],
  cross: ['#.....#', '.#...#.', '..#.#..', '...#...', '..#.#..', '.#...#.', '#.....#'],
  diamond: ['...#...', '..###..', '.#####.', '#######', '.#####.', '..###..', '...#...'],
  person: ['..###..', '..###..', '..###..', '.......', '.#####.', '#######', '#######'],
  grid: ['###.###', '###.###', '###.###', '.......', '###.###', '###.###', '###.###'],
  hash: ['.#..#..', '#######', '.#..#..', '.#..#..', '#######', '.#..#..', '.#..#..'],
  arrow: ['#......', '##.....', '###....', '####...', '#####..', '##.....', '#......'],
};
function icon(ctx, name, x, y, k, color) {
  ctx.fillStyle = color;
  ICONS[name].forEach((row, iy) => [...row].forEach((c, ix) => { if (c === '#') ctx.fillRect(x + ix * k, y + iy * k, k, k); }));
}

// A small deterministic random, so the same card always looks the same.
function seeded(text) {
  let h = 2166136261;
  for (const c of text) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return () => { h = Math.imul(h ^ (h >>> 15), 2246822507); h = Math.imul(h ^ (h >>> 13), 3266489909); return ((h ^= h >>> 16) >>> 0) / 4294967296; };
}

// The art scaled into a box, with no mount (for styles that frame it themselves).
function artBare(ctx, d, box) {
  const at = artLayout(d, { x: box.x - MOUNT, y: box.y - MOUNT, w: box.w + MOUNT * 2, h: box.h + MOUNT * 2 });
  for (let gy = 0; gy < d.art.h; gy++) for (let gx = 0; gx < d.art.w; gx++) {
    ctx.fillStyle = d.art.color(gx, gy);
    ctx.fillRect(at.x + gx * at.k, at.y + gy * at.k, at.k, at.k);
  }
  return { x: at.x, y: at.y, w: at.W, h: at.H };
}

/* --------------------------------------------------------- duotone style */
// A cream card printed in two inks, the theme colour and navy.

function drawDuotone(ctx, d, accent) {
  const NAVY = '#1E2A4A', CREAM = '#F1E6D0', ink1 = luma(accent) > .45 ? mix(accent, BLACK, .35) : accent;
  ctx.fillStyle = '#141318'; ctx.fillRect(0, 0, CARD_W, CARD_H);
  const cx = 36, cy = 36, cw = CARD_W - 72, ch = CARD_H - 72;
  pixBox(ctx, cx, cy, cw, ch, 12, CREAM);
  ctx.save(); ctx.beginPath(); ctx.rect(cx + 24, cy + 24, cw - 48, ch - 48); ctx.clip();
  // slashes: stepped diagonal bands
  const slash = (x, y0, y1, w, color) => {
    ctx.fillStyle = color;
    for (let y = y0; y < y1; y += 12) ctx.fillRect(Math.round((x - (y - y0) * .55) / 12) * 12, y, w, 12);
  };
  // two slashes, both behind the art
  slash(1000, 200, 900, 72, ink1);
  slash(1120, 200, 860, 24, NAVY);
  ctx.restore();
  // a row of pixel suits, like a printed border
  const suits = (y, n) => {
    const step = 64, x0 = (CARD_W - (n - 1) * step - 42) / 2;
    for (let i = 0; i < n; i++) icon(ctx, ['heart', 'cross', 'diamond', 'cross'][i % 4], x0 + i * step, y, 6, i % 2 ? NAVY : ink1);
  };
  // corner index: initial and a heart, and the same upside down
  const initial = (d.name.trim()[0] || '?').toUpperCase();
  const corner = () => {
    ctx.fillStyle = ink1; font(ctx, 64, PIXEL); ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    ctx.fillText(initial, cx + 80, cy + 56);
    icon(ctx, 'heart', cx + 59, cy + 140, 6, ink1);
  };
  corner();
  ctx.save(); ctx.translate(CARD_W, CARD_H); ctx.rotate(Math.PI); corner(); ctx.restore();
  // brand, top right
  ctx.fillStyle = NAVY; font(ctx, 16, PIXEL); ctx.textAlign = 'right'; ctx.textBaseline = 'top';
  ctx.fillText('TANDEM PIXEL PARTY', cx + cw - 56, cy + 64);
  // the art in a navy frame, the avatar on top of it
  const a = artBare(ctx, d, { x: 180, y: 260, w: 720, h: 780 });
  ctx.fillStyle = NAVY;
  ctx.fillRect(a.x - 12, a.y - 12, a.w + 24, 12); ctx.fillRect(a.x - 12, a.y + a.h, a.w + 24, 12);
  ctx.fillRect(a.x - 12, a.y, 12, a.h); ctx.fillRect(a.x + a.w, a.y, 12, a.h);
  const av = d.avatar, k = 10;
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(av, a.x + a.w - av.width * k - 20, a.y - 12 - av.height * k + k * 2, av.width * k, av.height * k);
  // username, set sideways along the art
  if (d.handle) {
    ctx.save(); ctx.translate(a.x - 40, a.y + a.h); ctx.rotate(-Math.PI / 2);
    ctx.fillStyle = ink1; font(ctx, 20, PIXEL); ctx.textAlign = 'left'; ctx.textBaseline = 'bottom';
    ctx.fillText(clip(ctx, '@' + d.handle.toUpperCase(), a.h), 0, 0); ctx.restore();
  }
  // the name, huge
  const word = (d.name.split(/\s+/)[0] || d.name).toUpperCase();
  ctx.textAlign = 'center'; ctx.textBaseline = 'alphabetic';
  const size = fitText(ctx, word, cw - 120, 300, 90, ARCHIVO, 800);
  const by = Math.max(a.y + a.h + 40 + size * .74, 1330);
  ctx.fillStyle = NAVY; ctx.fillText(word, CARD_W / 2 + 8, by + 8);
  ctx.fillStyle = ink1; ctx.fillText(word, CARD_W / 2, by);
  // pixels chip
  font(ctx, 24, PIXEL);
  const chip = `${d.stats.mine} PIXELS PAINTED`, chw = ctx.measureText(chip).width + 48;
  pixBox(ctx, (CARD_W - chw) / 2, by + 44, chw, 64, 6, NAVY);
  ctx.fillStyle = CREAM; ctx.textBaseline = 'middle'; ctx.fillText(chip, CARD_W / 2, by + 78);
  suits(Math.min(1560, by + 150), 9);
  // footer: QR in navy on cream, hashtag
  const qs = qr(ctx, 96, 1636, 5, NAVY, CREAM);
  ctx.textAlign = 'left'; ctx.textBaseline = 'top';
  ctx.fillStyle = NAVY; font(ctx, 26, PIXEL); ctx.fillText(HASHTAG, 96 + qs + 28, 1666);
  font(ctx, 26, MONO, 600); ctx.fillText('Scan to paint with us', 96 + qs + 28, 1724);
}

/* ------------------------------------------------------------ hero style */
// An RPG character card: stone frame, level badge, name banner, the art as
// the scene with you standing in it, and one stat bar.

function drawHero(ctx, d, accent) {
  const STONE = '#6B6470', STONE_HI = '#8D8592', STONE_LO = '#3E3944', DARK = '#211E27';
  ctx.fillStyle = '#0E0D12'; ctx.fillRect(0, 0, CARD_W, CARD_H);
  // frame
  pixBox(ctx, 60 + 14, 60 + 14, CARD_W - 120, CARD_H - 120, 14, '#000000');
  pixBox(ctx, 60, 60, CARD_W - 120, CARD_H - 120, 14, STONE);
  ctx.fillStyle = STONE_HI; ctx.fillRect(88, 72, CARD_W - 176, 8);
  ctx.fillStyle = STONE_LO; ctx.fillRect(88, CARD_H - 80, CARD_W - 176, 8);
  pixBox(ctx, 90, 90, CARD_W - 180, CARD_H - 180, 10, DARK);
  // level badge: your pixels in the piece
  const bs = 150;
  pixBox(ctx, 110, 110, bs, bs, 10, STONE_LO);
  pixBox(ctx, 120, 120, bs - 20, bs - 20, 8, accent);
  ctx.fillStyle = inkOn(accent); ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  const lv = String(d.stats.mine);
  fitText(ctx, lv, bs - 44, 64, 24, PIXEL); ctx.fillText(lv, 110 + bs / 2, 110 + bs / 2 + 4);
  // name banner
  const bx = 110 + bs + 20, bw = CARD_W - 110 - bx;
  pixBox(ctx, bx, 120, bw, 130, 10, STONE_LO);
  ctx.fillStyle = WHITE; ctx.textAlign = 'left';
  const name = d.name.toUpperCase();
  fitText(ctx, name, bw - 140, 44, 20, PIXEL);
  ctx.fillText(clip(ctx, name, bw - 140), bx + 30, 120 + 52);
  if (d.handle) { font(ctx, 24, MONO, 600); ctx.fillStyle = '#B9B2C2'; ctx.fillText(clip(ctx, '@' + d.handle, bw - 140), bx + 32, 120 + 98); }
  icon(ctx, 'heart', bx + bw - 90, 120 + 34, 9, '#E5161B');
  // scene: the art fills the window, you stand in it
  const wx = 110, wy = 290, ww = CARD_W - 220, wh = 1020;
  pixBox(ctx, wx, wy, ww, wh, 10, STONE_LO);
  ctx.fillStyle = '#111015'; ctx.fillRect(wx + 12, wy + 12, ww - 24, wh - 24);
  artBare(ctx, d, { x: wx + 24, y: wy + 24, w: ww - 48, h: wh - 48 });
  // a dark band at the foot of the scene for the hero to stand on
  const av = d.avatar, k = 16, fy = wy + wh - 40;
  ctx.fillStyle = 'rgba(0,0,0,.45)'; ctx.fillRect(wx + 12, fy - 60, ww - 24, 48);
  ctx.fillStyle = 'rgba(0,0,0,.6)'; ctx.fillRect(wx + 48, fy - 36, av.width * k - 24, 16);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(av, wx + 36, fy - 28 - av.height * k, av.width * k, av.height * k);
  // hearts and the stat bar
  for (let i = 0; i < 3; i++) icon(ctx, 'heart', 120 + i * 84, 1356, 9, '#E5161B');
  const sy = 1450;
  icon(ctx, 'grid', 120, sy + 4, 6, accent);
  ctx.fillStyle = WHITE; font(ctx, 26, PIXEL); ctx.textAlign = 'left'; ctx.textBaseline = 'top';
  ctx.fillText('PIXELS', 190, sy + 10);
  const barX = 380, barW = CARD_W - 120 - barX - 120, fill = Math.max(.06, Math.min(1, d.stats.mine / 100));
  pixBox(ctx, barX, sy, barW, 56, 6, STONE_LO);
  ctx.fillStyle = accent;
  for (let x = 0; x < Math.floor((barW - 16) * fill / 20); x++) ctx.fillRect(barX + 8 + x * 20, sy + 10, 16, 36);
  ctx.textAlign = 'right'; ctx.fillStyle = WHITE; ctx.fillText(String(d.stats.mine), CARD_W - 120, sy + 10);
  // footer strip
  pixBox(ctx, 110, 1560, CARD_W - 220, 250, 10, STONE_LO);
  qr(ctx, CARD_W - 130 - 175, 1597, 5);
  ctx.textAlign = 'left'; ctx.fillStyle = accent === '#1F8A4C' ? '#7BD15A' : mix(accent, WHITE, .25);
  font(ctx, 24, PIXEL); ctx.fillText(HASHTAG, 140, 1640);
  ctx.fillStyle = WHITE; font(ctx, 26, MONO, 600); ctx.fillText('Join the party: scan the code', 140, 1700);
  ctx.fillStyle = '#B9B2C2'; font(ctx, 22, MONO); ctx.fillText('saharshbaiju.github.io/tandem/easteregg', 140, 1748);
  font(ctx, 14, PIXEL); ctx.fillText('TANDEM PIXEL PARTY', 140, 1596);
}

/* ---------------------------------------------------------- mosaic style */
// A black name card: a column of pixel squares down the right edge in the
// art's own colours, a clean name, the art, and a few lines with icons.

function drawMosaic(ctx, d, accent) {
  ctx.fillStyle = '#0B0B0C'; ctx.fillRect(0, 0, CARD_W, CARD_H);
  // colours from the art, most used first; padded with the theme and greys
  const cols = [...d.counts].sort((p, q) => q[1] - p[1]).map(([hex]) => hex).filter(h => luma(h) > .02);
  const pool = [...cols.slice(0, 8), accent, '#3A3A3E', '#2A2A2E', '#55555B'];
  const rnd = seeded(d.name + ':' + d.art.w + 'x' + d.art.h), sq = 68, gap = 8;
  for (let row = 0; row * (sq + gap) < CARD_H; row++) {
    const y = row * (sq + gap) + 10;
    const n = 2 + Math.floor(rnd() * 3) + (row % 5 === 2 ? 1 : 0);
    for (let c = 0; c < n; c++) {
      if (rnd() < .18) continue;
      const x = CARD_W - (c + 1) * (sq + gap);
      const dim = c === n - 1 && rnd() < .6;
      ctx.fillStyle = dim ? pool[pool.length - 1 - Math.floor(rnd() * 3)] : pool[Math.floor(rnd() * Math.min(pool.length - 3, cols.length + 1))];
      ctx.globalAlpha = dim ? .55 : 1;
      ctx.fillRect(x, y, sq, sq);
    }
  }
  ctx.globalAlpha = 1;
  const L = 88, maxW = CARD_W - L - 330;
  // brand mark
  const k = 4;
  drawGrid(ctx, d.logo.grid, d.logo.ink, L, 110, k);
  ctx.fillStyle = WHITE; ctx.textAlign = 'left'; ctx.textBaseline = 'top';
  font(ctx, 34, ARCHIVO, 800); ctx.fillText('Tandem', L + d.logo.grid[0].length * k + 18, 108);
  font(ctx, 13, PIXEL); ctx.fillStyle = MUTED; ctx.fillText('PIXEL PARTY', L + d.logo.grid[0].length * k + 20, 152);
  // name, one or two lines
  const parts = d.name.toUpperCase().split(/\s+/).filter(Boolean);
  const lines = parts.length > 1 ? [parts[0], parts.slice(1).join(' ')] : [parts[0] || ''];
  const size = Math.min(...lines.map(l => fitText(ctx, l, maxW, 150, 56, ARCHIVO, 800)));
  font(ctx, size, ARCHIVO, 800); ctx.fillStyle = WHITE;
  let y = 290;
  for (const ln of lines) { ctx.fillText(clip(ctx, ln, maxW), L - 4, y); y += size * .98; }
  ctx.fillStyle = accent === '#1F8A4C' ? '#7BD15A' : mix(accent, WHITE, .2);
  font(ctx, 34, MONO, 600); ctx.fillText('Pixel artist', L, y + 18);
  // the art on a dark panel
  const py = y + 110, ph = 1420 - py;
  pixBox(ctx, L, py, maxW + 60, ph, 10, '#18181B');
  artBare(ctx, d, { x: L + 30, y: py + 30, w: maxW, h: ph - 60 });
  // contact lines
  const rows = [['person', d.handle ? '@' + d.handle : '@' + d.name], ['grid', `${d.stats.mine} pixels painted`], ['hash', HASHTAG.slice(1)], ['arrow', 'saharshbaiju.github.io/tandem']];
  rows.forEach(([ic, text], i) => {
    const ry = 1480 + i * 62;
    pixBox(ctx, L, ry, 44, 44, 4, WHITE);
    icon(ctx, ic, L + 8, ry + 8, 4, '#0B0B0C');
    ctx.fillStyle = i === 2 ? (accent === '#1F8A4C' ? '#7BD15A' : mix(accent, WHITE, .2)) : WHITE;
    font(ctx, 30, MONO, i === 0 ? 600 : 400); ctx.textBaseline = 'middle';
    ctx.fillText(clip(ctx, text, maxW - 70), L + 70, ry + 23);
  });
  qr(ctx, L + maxW - 150, 1730, 4);
  ctx.textBaseline = 'top';
}

/* ---------------------------------------------------------- arcade style */

const pad = (n, len) => String(Math.min(n, 10 ** len - 1)).padStart(len, '0');

// Arcade HUD: your pixels in this piece as the score, the brand in the middle.
function hud(ctx, d, label) {
  ctx.textBaseline = 'top';
  font(ctx, 22, PIXEL);
  ctx.textAlign = 'left'; ctx.fillStyle = '#FF5A5E'; ctx.fillText('PIXELS', 64, 56);
  ctx.fillStyle = WHITE; ctx.fillText(pad(d.stats.mine, 6), 64, 92);
  const k = 4, lw = d.logo.grid[0].length * k;
  font(ctx, 40, ARCHIVO, 800);
  const tw = ctx.measureText('Tandem').width, x = (CARD_W - lw - 18 - tw) / 2;
  drawGrid(ctx, d.logo.grid, d.logo.ink, Math.round(x), 54, k);
  ctx.textAlign = 'left'; ctx.fillStyle = WHITE; ctx.fillText('Tandem', x + lw + 18, 52);
  font(ctx, 14, PIXEL); ctx.textAlign = 'center'; ctx.fillStyle = MUTED;
  ctx.fillText('PIXEL PARTY', CARD_W / 2, 112);
}

// The name as an 80s logo: white face on a stepped extrusion. Long names
// wrap onto two lines rather than shrinking to nothing.
function title(ctx, d, deep, label) {
  ctx.textAlign = 'center'; ctx.textBaseline = 'top';
  font(ctx, 20, PIXEL); ctx.fillStyle = label; ctx.fillText('PLAYER 1', CARD_W / 2, 170);
  const name = d.name.toUpperCase(), max = CARD_W - 140;
  let lines = [name], size = fitText(ctx, name, max, 96, 40, PIXEL);
  const sp = name.indexOf(' ', Math.floor(name.length / 2) - 4);
  if (size < 64 && name.includes(' ')) {
    const at = sp > 0 ? sp : name.indexOf(' ');
    lines = [name.slice(0, at), name.slice(at + 1)];
    size = Math.min(...lines.map(l => fitText(ctx, l, max, 80, 32, PIXEL)));
  }
  font(ctx, size, PIXEL);
  const depth = Math.max(3, Math.round(size / 16)), step = 4;
  let y = 212;
  for (const ln of lines.map(l => clip(ctx, l, max))) {
    for (let i = depth; i > 0; i--) {
      ctx.fillStyle = i === depth ? BLACK : mix(deep, BLACK, i / depth * .5);
      ctx.fillText(ln, CARD_W / 2 + i * step, y + i * step);
    }
    ctx.fillStyle = WHITE; ctx.fillText(ln, CARD_W / 2, y);
    y += size + depth * step + 14;
  }
  if (d.handle) { font(ctx, 28, MONO, 600); ctx.fillStyle = MUTED; ctx.fillText('@' + d.handle, CARD_W / 2, y + 4); y += 44; }
  return y;
}

// A beige CRT monitor with the art on its screen.
function monitor(ctx, d, box) {
  const { x, y, w, h } = box, chin = 96, s = 10;
  pixBox(ctx, x + 18, y + 18, w, h, s, '#000000');
  pixBox(ctx, x, y, w, h, s, '#CFC7B4');
  ctx.fillStyle = '#E8E1CF'; ctx.fillRect(x + 2 * s, y + 8, w - 4 * s, 8);              // top highlight
  ctx.fillStyle = '#A8A08C'; ctx.fillRect(x + 2 * s, y + h - 16, w - 4 * s, 8);         // bottom shade
  ctx.fillStyle = '#B9B19D'; ctx.fillRect(x + 28, y + h - chin, w - 56, 4);             // chin seam
  // screen recess and glass
  const sx = x + 40, sy = y + 40, sw = w - 80, sh = h - chin - 64;
  pixBox(ctx, sx - 12, sy - 12, sw + 24, sh + 24, 8, '#3A3744');
  pixBox(ctx, sx, sy, sw, sh, 8, '#111015');
  const at = artLayout(d, { x: sx + 18, y: sy + 18, w: sw - 36, h: sh - 36 });
  const { w: aw, h: ah } = d.art;
  for (let gy = 0; gy < ah; gy++) for (let gx = 0; gx < aw; gx++) {
    ctx.fillStyle = d.art.color(gx, gy);
    ctx.fillRect(at.x + gx * at.k, at.y + gy * at.k, at.k, at.k);
  }
  // scanlines and a stepped glare, only on the glass
  ctx.save();
  ctx.beginPath(); ctx.rect(sx, sy, sw, sh); ctx.clip();
  ctx.fillStyle = 'rgba(0,0,0,.28)';
  for (let ly = sy; ly < sy + sh; ly += 6) ctx.fillRect(sx, ly + 4, sw, 2);
  ctx.fillStyle = 'rgba(255,255,255,.05)';
  for (let i = 0; i < 6; i++) ctx.fillRect(sx + 20 + i * 12, sy + 20, 12, 84 - i * 14);
  ctx.restore();
  // chin: badge, power light, two knobs
  const cy = y + h - chin / 2 - 4;
  ctx.fillStyle = '#6E6858'; font(ctx, 26, ARCHIVO, 800); ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
  ctx.fillText('TANDEM', x + 48, cy);
  for (const kx of [w - 120, w - 72]) {
    pixBox(ctx, x + kx, cy - 18, 36, 36, 6, '#7A7362');
    ctx.fillStyle = '#5C5647'; ctx.fillRect(x + kx + 15, cy - 14, 6, 14);
  }
  ctx.fillStyle = '#1F8A4C'; ctx.fillRect(x + w - 170, cy - 6, 16, 12);
  ctx.fillStyle = '#7BD15A'; ctx.fillRect(x + w - 166, cy - 6, 8, 4);
  return { x, y, w, h };
}

function drawArcade(ctx, d, accent) {
  const label = mix(accent, WHITE, .3);
  ctx.fillStyle = BLACK; ctx.fillRect(0, 0, CARD_W, CARD_H);
  hud(ctx, d, label);
  const titleBottom = title(ctx, d, accent, label);
  const monTop = Math.max(500, titleBottom + 150);
  const mon = monitor(ctx, d, { x: 96, y: monTop, w: CARD_W - 192, h: 1560 - monTop });
  // the avatar sits on the monitor
  const av = d.avatar, k = 12;
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(av, mon.x + mon.w - 200, mon.y - av.height * k + k * 2, av.width * k, av.height * k);
  // footer
  const top = 1700;
  ctx.fillStyle = '#262626'; ctx.fillRect(72, top - 24, CARD_W - 144, 2);
  const m = 5, quiet = m * 2, size = QR.length * m + quiet * 2, qx = CARD_W - 72 - size, qy = top;
  ctx.fillStyle = WHITE; ctx.fillRect(qx, qy, size, size);
  ctx.fillStyle = BLACK;
  QR.forEach((row, y) => { for (let x = 0; x < row.length; x++) if (row[x] === '1') ctx.fillRect(qx + quiet + x * m, qy + quiet + y * m, m, m); });
  ctx.fillStyle = WHITE;
  [[0, 0, 4, 28], [4, 4, 4, 20], [8, 8, 4, 12], [12, 12, 4, 4]].forEach(([dx, dy, w, h]) => ctx.fillRect(72 + dx, top + 14 + dy, w, h));
  ctx.textAlign = 'left'; ctx.textBaseline = 'top';
  font(ctx, 30, PIXEL); ctx.fillText('SCAN TO PLAY', 104, top + 14);
  font(ctx, 26, PIXEL); ctx.fillStyle = label; ctx.fillText(HASHTAG, 72, top + 80);
  font(ctx, 24, MONO); ctx.fillStyle = MUTED; ctx.fillText('saharshbaiju.github.io/tandem/easteregg', 72, top + 136);
}

/**
 * Draws the card onto `canvas` (resized to 1080 x 1920).
 * d = {
 *   name, handle (username, or '' when the name already is it),
 *   avatar (canvas with the sprite at 1 px per pixel),
 *   art: { x, y, w, h, color(gx, gy) -> css colour }, counts (Map hex -> painted squares),
 *   stats: { mine, total, colours, painters, top: { hex, name } },
 *   theme (THEMES id), style (STYLES id), logo: { grid, ink },
 * }
 */
export function drawCard(canvas, d) {
  canvas.width = CARD_W; canvas.height = CARD_H;
  const ctx = canvas.getContext('2d');
  const theme = THEMES.find(t => t.id === d.theme) || THEMES[0];
  const accent = theme.accent || artAccent(d.counts);
  if (d.style === 'deck') drawDeck(ctx, d, accent);
  else if (d.style === 'poster') drawPoster(ctx, d, accent);
  else if (d.style === 'duotone') drawDuotone(ctx, d, accent);
  else if (d.style === 'hero') drawHero(ctx, d, accent);
  else if (d.style === 'mosaic') drawMosaic(ctx, d, accent);
  else drawArcade(ctx, d, accent);
  return canvas;
}

// Everything the card draws with, loaded before the first draw.
export function loadCardFonts() {
  return Promise.all(['800 100px Archivo', '20px "Press Start 2P"', '400 26px "Geist Mono"', '600 30px "Geist Mono"']
    .map(f => document.fonts.load(f).catch(() => {})));
}
