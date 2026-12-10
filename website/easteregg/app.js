// Tandem Pixel Party: a shared pixel canvas with live chat.
// Static page; Supabase does storage, auth and realtime (see supabase/easteregg.sql).
// With no Supabase config it runs a local demo backend so the page always works.

import { CONFIG } from './config.js';
import { sfx, cycleSound, soundMode, resumeOnGesture } from './sound.js?v=26';
import { createAvatars, defaultLook, drawAvatarPreview, avatarSprite, AVATAR_PRESETS, AVATAR_TINTS } from './avatars.js?v=26';
import { drawCard, loadCardFonts, THEMES, STYLES, HASHTAG, PARTY_URL } from './card.js?v=26';

// Bumped on every release: pages on an older build see a newer one online and offer a reload.
const BUILD = 26;

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const now = () => Date.now();

// 8-bit colour: index = rrrgggbb (3 bits red, 3 green, 2 blue), 256 colours.
// The index is what the database stores. PALETTE[i] = [hex, name].
const lvl3 = v => Math.round(v * 255 / 7), lvl2 = v => v * 85;
const hex2 = v => v.toString(16).padStart(2, '0').toUpperCase();
const PALETTE = Array.from({ length: 256 }, (_, i) => {
  const hex = '#' + hex2(lvl3(i >> 5)) + hex2(lvl3((i >> 2) & 7)) + hex2(lvl2(i & 3));
  return [hex, hex];
});
const nearest = hex => {
  const n = parseInt(hex.slice(1), 16);
  return (Math.round((n >> 16) / 255 * 7) << 5) | (Math.round(((n >> 8) & 255) / 255 * 7) << 2) | Math.round((n & 255) / 255 * 3);
};
// The festive quick colours, snapped to their 8-bit equivalents and named.
const FESTIVE = [
  ['#E5161B', 'Santa red'], ['#F5B800', 'Tandem gold'], ['#1F8A4C', 'Pine'], ['#F8FAFD', 'Snow'],
  ['#000000', 'Coal'], ['#8E0F1F', 'Berry'], ['#7BD15A', 'Holly'], ['#FF8FA3', 'Candy'],
  ['#1E5EFF', 'Royal'], ['#5FD3F3', 'Ice'], ['#FF7A1A', 'Ember'], ['#8B4A20', 'Gingerbread'],
  ['#9B5CFF', 'Aurora'], ['#2B3350', 'Night'], ['#7A8BA8', 'Slate'], ['#C9D4E8', 'Frost'],
].map(([hex, name]) => { const i = nearest(hex); PALETTE[i][1] = name; return i; });
const RED = FESTIVE[0];
const EMPTY_A = '#111015', EMPTY_B = '#16141C';
const NAME_COLORS = ['#FF8FA3', '#5FD3F3', '#7BD15A', '#FF7A1A', '#C9D4E8', '#9B5CFF', '#FF5A5E'];
const TOUCH = matchMedia('(pointer: coarse)').matches;
const REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches;
const NEW_YEAR = new Date(2027, 0, 1); // the visitor's own midnight

const S = {
  w: 96, h: 54,
  cells: new Int16Array(96 * 54).fill(-1),
  owners: new Array(96 * 54),
  bankMax: 10, refill: 25, frozenAt: new Date('2027-01-01T00:00:00+05:30'),
  me: null, bank: 0, nextAt: 0,
  color: nearest('#E5161B'),
  scale: 8, tx: 0, ty: 0,
  hover: null, sel: null,
  ready: false, queue: [],
  frozen: null,
  lastPromo: 0, placedThisVisit: 0,
  // daily cap and vote locks (values come from the server)
  dailyCap: 250, dayPixels: 0, dayVotes: 0, votesPerDay: 5,
  lockVotes: 20, lockMinutes: 60, voteWindow: 180, voteBoxMax: 12,
  locks: new Map(),       // cell index -> { lockedAt, until } (ms)
  votes: [],              // { x0, y0, x1, y1, voter, t }
  heat: new Map(),        // cell index -> distinct voters still counting
  voteMode: false, box: null, boxAnchor: null,
  cardMode: false,        // choosing an area for a share card (same box tool as voting)
};
const LOCK_INK = '#9FE8FF';

/* =============================================================== sprites */

const INK = {
  Y: '#F5B800', y: '#FFE38A', R: '#E5161B', r: '#8E0F1F', W: '#F8FAFD', G: '#1F8A4C',
  g: '#7BD15A', d: '#145C33', B: '#8B4A2B', L: '#C9CDD2', M: '#5C6168', D: '#17161C',
  P: '#FF8FA3', p: '#B4506A',
};

function grid(w, h) { return Array.from({ length: h }, () => Array(w).fill('.')); }
function rect(g, x0, y0, x1, y1, c) {
  for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) g[y][x] = c;
}

// Small solid tree for the header.
function treeSmall() {
  const g = grid(13, 16), c = 6;
  g[0][c] = 'Y'; rect(g, c - 1, 1, c + 1, 1, 'Y'); g[2][c] = 'Y';
  const widths = [3, 5, 7, 5, 7, 9, 7, 9, 11, 13];
  const tierEnds = new Set([2, 5, 9]);
  widths.forEach((w, i) => {
    const y = 3 + i, h = (w - 1) / 2;
    rect(g, c - h, y, c + h, y, tierEnds.has(i) ? 'd' : 'G');
  });
  [[4, 1, 'R'], [5, -2, 'Y'], [7, -1, 'W'], [8, 2, 'R'], [9, -3, 'Y'], [10, 1, 'Y'],
   [11, -2, 'R'], [11, 4, 'W'], [12, 3, 'R'], [12, -5, 'W'], [10, -4, 'R']]
    .forEach(([y, dx, col]) => { g[y][c + dx] = col; });
  rect(g, c - 1, 13, c + 1, 14, 'B');
  rect(g, c - 3, 15, c + 3, 15, 'R');
  return g;
}

// Spiral ribbon tree for the join card, after the reference art.
function treeSpiral() {
  const W = 41, H = 50, g = grid(W, H), cx = 20, top = 7, bottom = 46;
  // four-point star
  const star = [[0, -5], [0, -4], [0, -3], [0, -2], [0, -1], [0, 0], [0, 1], [0, 2], [0, 3],
                [-1, 0], [-2, 0], [-3, 0], [1, 0], [2, 0], [3, 0], [-1, -1], [1, -1], [-1, 1], [1, 1]];
  star.forEach(([dx, dy]) => { g[5 + dy][cx + dx] = Math.abs(dx) + Math.abs(dy) <= 1 ? 'y' : 'Y'; });
  // ribbon: back half drawn first and dimmer, front half on top
  const pts = [];
  for (let i = 0; i <= 900; i++) {
    const t = i / 900, y = Math.round(top + 2 + t * (bottom - top - 2));
    const a = t * Math.PI * 7.2, r = 1 + t * 17;
    pts.push({ x: Math.round(cx + Math.sin(a) * r), y, front: Math.cos(a) > 0, t });
  }
  pts.filter(p => !p.front).forEach(p => { if ((p.x + p.y) % 2 === 0) g[p.y][p.x] = 'p'; });
  pts.filter(p => p.front).forEach(p => {
    const c = p.t < .45 ? 'y' : (p.y % 4 === 0 ? 'P' : 'Y');
    g[p.y][p.x] = c;
    if (p.y + 1 < H) g[p.y + 1][p.x] = c === 'y' ? 'Y' : 'p';
  });
  // ornaments and sparkles inside the cone
  [[16, 22, 'R'], [24, 17, 'R'], [30, 26, 'R'], [37, 15, 'R'], [41, 27, 'R'], [33, 12, 'R']]
    .forEach(([y, x, c]) => { rect(g, x - 1, y, x + 1, y, c); g[y - 1][x] = c; g[y + 1][x] = c; g[y - 2][x] = 'M'; });
  [[13, 19], [20, 24], [27, 14], [28, 21], [35, 24], [39, 19], [44, 23], [22, 18], [43, 12]]
    .forEach(([y, x]) => { g[y][x] = 'W'; });
  return g;
}

// Laptop and phone showing one desktop spread across both screens.
function tandemSprite() {
  const g = grid(28, 13);
  rect(g, 1, 0, 18, 10, 'L'); rect(g, 2, 1, 17, 9, 'D');
  rect(g, 0, 11, 19, 11, 'L'); rect(g, 2, 12, 17, 12, 'M');
  rect(g, 22, 1, 27, 11, 'L'); rect(g, 23, 2, 26, 10, 'D');
  rect(g, 3, 2, 17, 2, 'Y'); rect(g, 23, 2, 25, 2, 'Y');            // panel runs across
  rect(g, 3, 4, 8, 4, 'R'); rect(g, 3, 6, 9, 6, 'G'); rect(g, 3, 8, 7, 8, 'M');
  rect(g, 12, 4, 17, 8, 'W'); rect(g, 23, 4, 24, 8, 'W');            // one window on both screens
  rect(g, 12, 4, 17, 4, 'Y'); rect(g, 23, 4, 24, 4, 'Y');
  rect(g, 24, 10, 25, 10, 'M');
  return g;
}

const SPRITES = { tree: treeSmall(), spiral: treeSpiral(), tandem: tandemSprite() };

// Pixel art is drawn at the screen's real resolution (each art pixel a whole
// block of device pixels), because Safari on iPhone ignores
// image-rendering: pixelated when it scales images up and blurs them.
const DPR = Math.max(1, Math.min(4, window.devicePixelRatio || 1));

function paintSprite(canvas) {
  const g = SPRITES[canvas.dataset.sprite], px = +canvas.dataset.px || 2;
  const k = Math.ceil(px * DPR);               // device pixels per art pixel
  canvas.width = g[0].length * k; canvas.height = g.length * k;
  canvas.style.width = g[0].length * px + 'px'; canvas.style.height = g.length * px + 'px';
  const ctx = canvas.getContext('2d');
  g.forEach((row, y) => row.forEach((c, x) => {
    if (c !== '.') { ctx.fillStyle = INK[c]; ctx.fillRect(x * k, y * k, k, k); }
  }));
}

// Ugly-sweater knit band with a zoetrope inside: Santa's sleigh pulled by two
// galloping reindeer (Rudolph in front), knitted white on red. Four gallop
// frames cycle while the band rolls along a stitch at a time, like a spun drum.
// Each frame is a 64 x 17 stitch tile used as a CSS background (--knit).
const KNIT_W = 64, KNIT_H = 17;

function knitFrame(f) {
  const g = grid(KNIT_W, KNIT_H);
  rect(g, 0, 0, KNIT_W - 1, KNIT_H - 1, 'R');
  for (let x = 0; x < KNIT_W; x++) {
    g[0][x] = g[16][x] = 'r';
    g[1][x] = x % 2 ? 'R' : 'W';
    g[15][x] = x % 2 ? 'W' : 'R';
  }
  const stamp = (ox, oy, rows) => rows.forEach((row, y) => [...row].forEach((c, x) => { if (c !== '.') g[oy + y][ox + x] = c; }));
  const line = (x0, y0, x1, y1, c, ox, oy) => {
    const n = Math.max(Math.abs(x1 - x0), Math.abs(y1 - y0));
    for (let k = 0; k <= n; k++) g[oy + Math.round(y0 + (y1 - y0) * k / n)][ox + Math.round(x0 + (x1 - x0) * k / n)] = c;
  };
  // reindeer facing right; legs drawn per frame (far legs grey for depth)
  const LEGS = [ // [back far, back near, front far, front near] foot x, and foot row
    [[0, 1, 10, 11], 10], [[2, 3, 8, 9], 10], [[4, 5, 6, 7], 10], [[2, 3, 9, 10], 9],
  ];
  const deer = (ox, frame, nose) => {
    stamp(ox, 3, [
      '........W.W.W',
      '.........WWW.',
      '.........WWW' + nose,
      '........WW...',
      '.WWWWWWWWW...',
      'WWWWWWWWWW...',
      '.WWWWWWWW....',
    ]);
    const [[bf, bn, ff, fn], fy] = LEGS[frame];
    line(2, 7, bf, 10, 'L', ox, 3); line(7, 7, ff, fy, 'L', ox, 3);
    line(3, 7, bn, 10, 'W', ox, 3); line(8, 7, fn, fy, 'W', ox, 3);
  };
  // sleigh with Santa
  stamp(2, 3, [
    '....Wrr.........',
    '.....rrr........',
    '.....WWWW.......',
    '.....rPPP.......',
    '.....WWWW.......',
    '.GG.rrWWrr....YY',
    'GGGGrKKKKr.....Y',
    'YYYYYYYYYYYYYYYY',
    '.YYYYYYYYYYYYYY.',
    '..W....W....W..W',
    '.WWWWWWWWWWWWWWW',
  ]);
  line(18, 8, 21, 8, 'Y', 0, 0);      // reins: sleigh to second reindeer
  deer(21, (f + 2) % 4, 'W');
  line(33, 8, 36, 8, 'Y', 0, 0);      // reins: second to Rudolph
  deer(36, f, 'Y');
  // a snowflake between teams
  stamp(54, 5, ['...W...', '.W.W.W.', '..WWW..', 'WWWYWWW', '..WWW..', '.W.W.W.', '...W...']);
  return g;
}

function knitBand() {
  const urls = [0, 1, 2, 3].map(f => {
    // drawn at device resolution (a stitch is 2 css px) so nothing is scaled up
    const k = Math.ceil(2 * DPR), c = document.createElement('canvas');
    c.width = KNIT_W * k; c.height = KNIT_H * k;
    const ctx = c.getContext('2d');
    knitFrame(f).forEach((row, y) => row.forEach((ch, x) => { ctx.fillStyle = INK[ch]; ctx.fillRect(x * k, y * k, k, k); }));
    return `url(${c.toDataURL()})`;
  });
  const root = document.documentElement.style;
  root.setProperty('--knit', urls[0]);
  if (REDUCED) return;
  let f = 0, x = 0;
  setInterval(() => {
    if (document.hidden) return;
    f = (f + 1) % 4;
    x = (x + 2) % KNIT_W;                       // two stitches per frame
    root.setProperty('--knit', urls[f]);
    root.setProperty('--knit-x', `${x * 2}px`);  // one stitch = 2 css px
  }, 125);
}

/* ============================================================ night sky */

// The page background: a snowy Christmas night street in pixel art. A dark
// sky with stars and falling snow, a far-off city with lit windows, a brick
// wall capped with snow and icicles, a big tree with twinkling garlands, and
// little Santas strolling along the pavement under the board (they stop,
// wave and carry presents). Santa's sleigh crosses the sky now and then and
// fireworks go off on New Year's Eve. Steps at 10 frames a second.
const SANTA = [                 // facing right; 8 x 9, legs drawn per frame
  'W.RRR...',
  '.RRRRR..',
  'WWWWWWW.',
  '.SSSKS..',
  '.WWWWWS.',
  'RRWWWRR.',
  'RRRRRRR.',
  'KKKYKKK.',
  '.RRRRR..',
];
const SANTA_INK = { R: '#D4141C', W: '#F4F6FA', S: '#F2B999', K: '#111015', Y: '#F5B800', G: '#1F8A4C', B: '#2F6BFF' };

function startSky() {
  const cv = $('#snow'), ctx = cv.getContext('2d');
  const P = TOUCH ? 3 : 4;                    // css px per art pixel
  const lo = document.createElement('canvas'), lx = lo.getContext('2d');
  const back = document.createElement('canvas'), front = document.createElement('canvas');
  let SW = 0, SH = 0, stars = [], flakes = [], cityWins = [], lights = [], santas = [];
  let tick = 0, sleigh = null, nextSleigh = 120, shoots = [], bursts = [], street = 0, tree = null;
  const rnd = (a, b) => a + Math.random() * (b - a);
  const FIRE = ['#E5161B', '#F5B800', '#3FD69A', '#6FC8FF', '#FF8AD8', '#F8FAFD'];

  function layout() {
    cv.width = Math.round(innerWidth * DPR); cv.height = Math.round(innerHeight * DPR);
    SW = Math.ceil(innerWidth / P); SH = Math.ceil(innerHeight / P);
    for (const c of [lo, back, front]) { c.width = SW; c.height = SH; }
    const st = $('.stage-wrap')?.getBoundingClientRect();
    const sL = st && st.width ? Math.floor(st.left / P) : 0;
    const sT = st && st.width ? Math.floor(st.top / P) : 0;
    const sB = st && st.width ? Math.floor(st.bottom / P) : SH;
    street = sB - Math.round(16 / P);           // where the Santas' feet are
    const wallTop = street - Math.round(56 / P);

    // --- back layer: sky, city, wall (drawn once)
    const g = back.getContext('2d');
    const fill = (x, y, w, h, c) => { g.fillStyle = c; g.fillRect(x, y, w, h); };
    const bands = ['#05060D', '#080A14', '#0B0E1B'];
    const bh = Math.ceil(wallTop / bands.length);
    for (let k = 0; k < bands.length; k++) {
      fill(0, k * bh, SW, bh, bands[k]);
      if (k) for (let x = 0; x < SW; x += 2) fill(x + (k % 2), k * bh, 1, 1, bands[k - 1]); // dithered seam
    }
    // far city: dark blocks with windows
    cityWins = [];
    for (let x = 0; x < SW;) {
      const w = Math.floor(rnd(6, 16)), h = Math.floor(rnd(8, 26));
      fill(x, wallTop - h, w, h, x % 3 ? '#0E1122' : '#11152A');
      for (let wy = wallTop - h + 2; wy < wallTop - 1; wy += 3) for (let wx = x + 1; wx < x + w - 1; wx += 2) {
        if (Math.random() < .3) cityWins.push({ x: wx, y: wy, c: Math.random() < .8 ? '#C98A10' : '#5FA8D8', on: Math.random() < .8 });
      }
      x += w + Math.floor(rnd(0, 3));
    }
    // brick wall with a snow cap and icicles
    for (let y = wallTop; y < street; y++) for (let x = 0; x < SW; x++) {
      const row = Math.floor((y - wallTop) / 3), mortar = (y - wallTop) % 3 === 2 || (x + (row % 2) * 3) % 6 === 0;
      fill(x, y, 1, 1, mortar ? '#2A120C' : (row + Math.floor(x / 6)) % 3 ? '#5A2216' : '#68281A');
    }
    for (let x = 0; x < SW; x++) {
      fill(x, wallTop - 2, 1, 2, '#E9EEF6'); fill(x, wallTop, 1, 1, '#B8C4D8');
      if ((x * 13) % 7 === 0) fill(x, wallTop + 1, 1, 1 + (x % 3), '#CFE6F5');      // icicles
    }

    // --- front layer: pavement and the tree (drawn once, over the snow)
    const f = front.getContext('2d');
    f.clearRect(0, 0, SW, SH);
    const ff = (x, y, w, h, c) => { f.fillStyle = c; f.fillRect(x, y, w, h); };
    ff(0, street, SW, 2, '#F4F6FA');                       // snow on the pavement
    ff(0, street + 2, SW, 1, '#C9D3E3');
    for (let x = 0; x < SW; x += 5) ff(x, street + 1, 2, 1, '#DDE5F0');
    for (let y = street + 3; y < SH; y++) for (let x = 0; x < SW; x++) {
      const kerb = (x + Math.floor((y - street) / 4) * 4) % 8 === 0 || (y - street) % 4 === 0;
      ff(x, y, 1, 1, kerb ? '#0C0A10' : '#17141C');
    }
    // the tree: tiers of green, garland swags, ornaments and a star
    const tx = sL + Math.round(70 / P), th = Math.max(30, Math.min(100, Math.round((street - sT) * .7)));
    const ty = street - th;
    lights = [];
    ff(tx - 2, street - 5, 5, 5, '#4A2A16');                // trunk
    const tiers = 5;
    for (let y = 0; y < th - 5; y++) {
      const tier = Math.floor(y / ((th - 5) / tiers)), inTier = y - tier * (th - 5) / tiers;
      const half = Math.round(1 + tier * (th / 26) + inTier * .45);
      for (let x = -half; x <= half; x++) {
        const edge = Math.abs(x) >= half - 1 && (x + y) % 2;
        ff(tx + x, ty + y, 1, 1, edge ? '#0B4A2C' : (x * 3 + y) % 7 === 0 ? '#1F7A46' : '#155E36');
      }
      if (tier > 0 && inTier < 1) for (let x = -half; x <= half; x += 2) ff(tx + x, ty + y, 1, 1, '#E9EEF6'); // snow on each tier
      // garland: a swag across each tier
      const sw = (y - tier * (th - 5) / tiers) / ((th - 5) / tiers);
      if (Math.abs(sw - .7) < .04) for (let x = -half + 1; x < half; x += 3) {
        const sag = Math.round(Math.sin((x + half) / (2 * half) * Math.PI) * 2);
        lights.push({ x: tx + x, y: ty + y + sag, ph: Math.floor(rnd(0, 8)) });
      }
    }
    for (let k = 0; k < th / 3; k++) {                       // ornaments
      const y = Math.floor(rnd(6, th - 7)), half = Math.round(1 + (y / (th - 5)) * tiers * (th / 26) * .9);
      ff(tx + Math.round(rnd(-half + 1, half - 1)), ty + y, 1, 1, ['#E5161B', '#2F6BFF', '#F5B800', '#E9EEF6'][k % 4]);
    }
    // presents under the tree
    [[-9, 4, '#E5161B'], [5, 3, '#2F6BFF'], [-3, 3, '#1F8A4C']].forEach(([dx, s, c]) => {
      ff(tx + dx, street - s, s + 1, s, c); ff(tx + dx + Math.floor(s / 2), street - s, 1, s, '#F5B800');
    });
    tree = { x: tx, y: ty };

    stars = Array.from({ length: Math.round(SW * wallTop / 110) }, () => ({ x: Math.floor(rnd(0, SW)), y: Math.floor(rnd(0, wallTop * .8)), ph: rnd(0, 40), big: Math.random() < .1 }));
    flakes = Array.from({ length: Math.round(SW * SH / 70) }, () => ({ x: rnd(0, SW), y: rnd(0, SH), z: Math.random() < .5 ? 0 : Math.random() < .6 ? 1 : 2, sway: rnd(0, 6) }));
    const n = Math.max(3, Math.min(9, Math.round(SW / 55)));
    santas = Array.from({ length: n }, (_, i) => ({
      x: rnd(4, SW - 12), dir: Math.random() < .5 ? 1 : -1, walk: 0, idle: Math.floor(rnd(0, 30)),
      gift: i % 3 === 1 ? ['#1F8A4C', '#2F6BFF', '#E5161B'][i % 3] : null, wave: 0,
    }));
  }

  function px(x, y, c) { lx.fillStyle = c; lx.fillRect(x, y, 1, 1); }

  function drawSanta(s) {
    const x0 = Math.round(s.x), y0 = street - 11, f = s.dir > 0;
    const put = (x, y, c) => px(f ? x0 + x : x0 + 7 - x, y0 + y, c);
    const bob = s.idle > 0 || s.walk % 2 ? 0 : -1;
    SANTA.forEach((row, y) => [...row].forEach((ch, x) => { if (ch !== '.') put(x, y + bob + 1, SANTA_INK[ch]); }));
    // legs: two frames of walking, or standing still
    const legs = s.idle > 0 ? '.KK.KK..' : s.walk % 2 ? '.KK..KK.' : '..KKK...';
    [...legs].forEach((ch, x) => { if (ch === 'K') put(x, 10, '#111015'); });
    if (s.wave > 0) { put(7, 3 + (s.wave % 4 < 2 ? 0 : 1), '#F4F6FA'); put(7, 4, '#D4141C'); }
    if (s.gift) { for (let y = 5; y < 8; y++) for (let x = 6; x < 9; x++) put(x, y + bob, x === 7 ? '#F5B800' : s.gift); }
  }

  function step() {
    tick++;
    lx.drawImage(back, 0, 0);
    for (const s of stars) {
      const k = Math.floor((tick + s.ph) / 6) % 7;
      if (k === 0) continue;
      px(s.x, s.y, k > 4 ? '#FFFFFF' : k > 2 ? '#C9CEE0' : '#4A4F66');
      if (s.big && k > 4) { px(s.x - 1, s.y, '#8A8FA6'); px(s.x + 1, s.y, '#8A8FA6'); px(s.x, s.y - 1, '#8A8FA6'); px(s.x, s.y + 1, '#8A8FA6'); }
    }
    if (tick % 30 === 0) for (const w of cityWins) if (Math.random() < .04) w.on = !w.on;
    for (const w of cityWins) if (w.on) px(w.x, w.y, w.c);
    // shooting stars
    if (Math.random() < .008) shoots.push({ x: rnd(SW * .1, SW * .7), y: rnd(2, SH * .25), age: 0 });
    shoots = shoots.filter(s => {
      for (let k = 0; k < 5; k++) px(Math.round(s.x - k), Math.round(s.y - k / 2), ['#FFFFFF', '#FFE38A', '#F5B800', '#8A6A1E', '#4A3A10'][k]);
      s.x += 2; s.y += 1; return ++s.age < 14;
    });
    // Santa's sleigh crosses the sky every minute or two
    if (--nextSleigh <= 0 && !sleigh) { sleigh = { x: -26, y: Math.round(rnd(SH * .08, SH * .22)) }; nextSleigh = Math.round(rnd(600, 1200)); }
    if (sleigh) {
      const leg = tick % 4 < 2, sil = '#1A1C2E', S = (x, y) => px(Math.round(sleigh.x) + x, sleigh.y + y, sil);
      for (const ox of [12, 18]) {
        S(ox, 1); S(ox + 1, 1); S(ox + 2, 1); S(ox + 3, 1); S(ox + 3, 0); S(ox + 4, -1); S(ox + 3, -2); S(ox + 5, -2);
        S(ox + (leg ? 0 : 1), 2); S(ox + (leg ? 3 : 2), 2);
      }
      px(Math.round(sleigh.x) + 23, sleigh.y - 1, '#E5161B');
      for (let x = 4; x < 12; x++) S(x, 1);
      S(0, 0); S(1, 1); S(2, 1); S(3, 1); S(4, 1); S(1, 0); S(2, 0); S(3, 0); S(2, -1); S(2, -2); S(1, -1); S(0, 2); S(1, 2); S(2, 2); S(3, 2); S(4, 2);
      sleigh.x += .7;
      if (sleigh.x > SW + 4) sleigh = null;
    }
    // fireworks on New Year's Eve evening and after midnight
    if (now() >= NEW_YEAR - 6 * 3600e3 && Math.random() < .06) {
      bursts.push({ x: Math.round(rnd(SW * .1, SW * .9)), y: Math.round(rnd(SH * .08, SH * .35)), age: 0, c: FIRE[Math.floor(Math.random() * FIRE.length)] });
    }
    bursts = bursts.filter(b => {
      const r = b.age;
      for (let k = 0; k < 12; k++) {
        const a = k * Math.PI / 6;
        px(b.x + Math.round(Math.cos(a) * r), b.y + Math.round(Math.sin(a) * r * .8) + Math.floor(r * r / 30), r > 5 ? '#8A6A1E' : b.c);
      }
      if (r < 2) px(b.x, b.y, '#FFFFFF');
      return ++b.age < 9;
    });
    lx.drawImage(front, 0, 0);
    // garland lights chase along the swags; the star shines
    for (const l of lights) { const on = (Math.floor(tick / 3) + l.ph) % 4; px(l.x, l.y, on === 0 ? '#7A5A10' : on === 1 ? '#FFE38A' : '#F5B800'); }
    if (tree) {
      const big = Math.floor(tick / 5) % 2;
      px(tree.x, tree.y - 2, '#FFF4C2'); px(tree.x - 1, tree.y - 2, '#F5B800'); px(tree.x + 1, tree.y - 2, '#F5B800');
      px(tree.x, tree.y - 3, '#F5B800'); px(tree.x, tree.y - 1, '#F5B800');
      if (big) { px(tree.x - 2, tree.y - 2, '#B37A00'); px(tree.x + 2, tree.y - 2, '#B37A00'); px(tree.x, tree.y - 4, '#B37A00'); }
    }
    // little Santas: stroll, stop for a bit, sometimes wave, turn at the edges
    for (const s of santas) {
      if (!REDUCED) {
        if (s.idle > 0) { s.idle--; if (s.wave > 0) s.wave--; }
        else {
          if (tick % 2 === 0) { s.x += s.dir; s.walk++; }
          if (s.x < 2 || s.x > SW - 10) s.dir *= -1;
          if (Math.random() < .01) { s.idle = Math.floor(rnd(15, 50)); if (Math.random() < .4) s.wave = s.idle; }
          else if (Math.random() < .004) s.dir *= -1;
        }
      }
      drawSanta(s);
    }
    // snow in front of everything: far flakes slow and grey, near ones white
    for (const f of flakes) {
      if (!REDUCED) { f.y += [.2, .35, .6][f.z]; f.sway += .08; if (f.y > SH) { f.y = -1; f.x = rnd(0, SW); } }
      px(Math.round(f.x + Math.sin(f.sway) * (f.z + 1) * .5), Math.floor(f.y), ['#3A4260', '#8E9AB8', '#F4F6FA'][f.z]);
    }
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(lo, 0, 0, Math.round(SW * P * DPR), Math.round(SH * P * DPR));
  }

  layout(); step();
  let rt = 0;
  addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => { layout(); step(); }, 120); });
  if (REDUCED) return;
  setInterval(() => { if (!document.hidden) step(); }, 100);
}

/* ============================================================= backends */

function refillState(bank, bankAt) {
  const gained = Math.floor((now() - bankAt) / (S.refill * 1000));
  if (bank + gained >= S.bankMax) return { bank: S.bankMax, bankAt: now(), nextIn: 0 };
  const at = bankAt + gained * S.refill * 1000;
  return { bank: bank + gained, bankAt: at, nextIn: (S.refill * 1000 - (now() - at)) / 1000 };
}

async function liveBackend() {
  const { createClient } = await import('https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.120.0/+esm');
  const sb = createClient(CONFIG.supabaseUrl, CONFIG.supabaseAnonKey);
  const rpc = async (fn, args) => {
    const { data, error } = await sb.rpc(fn, args);
    if (error) throw new Error(error.message);
    return data;
  };
  let session = (await sb.auth.getSession()).data.session;
  const handlers = { pixel: [], message: [], remove: [], online: [], resync: [], vote: [], lock: [], status: [], looks: [], people: [], walk: [], newer: [] };
  const emit = (ev, v) => handlers[ev].forEach(cb => cb(v));
  let meta = { at: now(), v: BUILD }, subscribed = false, useLocked = true;

  // if the live connection drops, reload the board every 10 s until it's back
  let dropped = false, poll = 0;
  // The live channel is private when the database allows it: visitors can
  // listen and share who's online, but only the database can send pixels.
  // Until the database is set up for that, fall back to the open channel.
  const presenceKey = crypto.randomUUID();
  let ch = null, everJoined = false;
  function openChannel(locked) {
    const c = sb.channel('party', { config: { private: locked, presence: { key: presenceKey } } });
    // Pixels arrive as one batch every 2 s (only when something changed). If the
    // database isn't set up for batches, they come one by one instead: listen
    // for both, so the board is live either way. Applying a pixel twice is harmless.
    c.on('broadcast', { event: 'px' }, ({ payload }) => {
        if (!payload) return;
        if (payload.resync) return emit('resync');
        for (const [x, y, color, username] of payload.c || []) emit('pixel', { x, y, color, username });
      })
      .on('postgres_changes', { event: '*', schema: 'public', table: 'pixels' }, p => {
        if (p.new && p.new.x != null) emit('pixel', p.new);
        else if (p.eventType === 'DELETE' && p.old && p.old.x != null) emit('pixel', { x: p.old.x, y: p.old.y, color: -1, username: null });
      })
      .on('postgres_changes', { event: 'UPDATE', schema: 'public', table: 'board_meta' }, () => emit('resync'))
      .on('postgres_changes', { event: 'INSERT', schema: 'public', table: 'messages' }, p => emit('message', p.new))
      .on('postgres_changes', { event: 'DELETE', schema: 'public', table: 'messages' }, p => emit('remove', p.old.id))
      .on('postgres_changes', { event: 'INSERT', schema: 'public', table: 'votes' }, p => emit('vote', p.new))
      .on('postgres_changes', { event: '*', schema: 'public', table: 'cell_locks' }, p => { if (p.new && p.new.x != null) emit('lock', p.new); })
      .on('presence', { event: 'sync' }, () => {
        const st = c.presenceState();
        emit('online', Object.keys(st).length);
        const looks = {}, people = [];
        let newest = 0;
        for (const metas of Object.values(st)) for (const m of metas) {
          if (m.v > newest) newest = m.v;
          if (m.name && m.look) looks[m.name] = m.look;
          if (m.name) people.push({ name: m.name, look: m.look, x: m.x, y: m.y });
        }
        emit('looks', looks);
        emit('people', people);
        if (newest > BUILD) emit('newer', newest);
      })
      .subscribe(async (status, err) => {
        if (status === 'SUBSCRIBED') {
          everJoined = true;
          clearInterval(poll); poll = 0;
          emit('status', true);
          subscribed = true;
          await c.track(meta);
          if (dropped) { dropped = false; emit('resync'); }
        } else if (locked && !everJoined && status === 'CHANNEL_ERROR' && /permission|unauthori/i.test(err?.message || '')) {
          sb.removeChannel(c);           // database not set up for the private channel yet
          useLocked = false;
          ch = openChannel(false);
        } else if (status === 'CHANNEL_ERROR' || status === 'TIMED_OUT' || status === 'CLOSED') {
          emit('status', false);
          subscribed = false;
          dropped = true;
          if (!poll) poll = setInterval(() => emit('resync'), 10000);
        }
      });
    return c;
  }
  ch = openChannel(true);

  // Avatar walks travel on their own open channel, straight from player to
  // player (no database), so they show up in well under a second.
  let walkCh = null;
  function openWalk() {
    const c = sb.channel('party-walk', { config: { broadcast: { self: false } } });
    c.on('broadcast', { event: 'mv' }, ({ payload }) => { if (payload && payload.n) emit('walk', payload); }).subscribe();
    return c;
  }
  walkCh = openWalk();

  // Phones put background tabs to sleep and the connection quietly dies.
  // Coming back: if it was away a while (or the channel isn't joined), join again.
  function wake(awayMs) {
    if (awayMs > 15000 || ch.state !== 'joined') {
      sb.removeChannel(ch); subscribed = false; dropped = true;
      ch = openChannel(useLocked);
    }
    if (awayMs > 15000 || walkCh.state !== 'joined') { sb.removeChannel(walkCh); walkCh = openWalk(); }
  }

  return {
    live: true,
    board: () => rpc('get_board'),
    me: async () => (session ? rpc('my_state') : null),
    async join(name, captchaToken) {
      if (!session) {
        const { data, error } = await sb.auth.signInAnonymously(captchaToken ? { options: { captchaToken } } : undefined);
        if (error) throw new Error(error.message);
        session = data.session;
      }
      return rpc('claim_username', { p_name: name });
    },
    place: (x, y, c) => rpc('place_pixel', { p_x: x, p_y: y, p_color: c }),
    // who's online carries your name and avatar, so others can draw you
    presence(name, look, pos) { meta = { at: now(), v: BUILD, name, look, ...(pos ? { x: pos.x, y: pos.y } : {}) }; if (subscribed) ch.track(meta).catch(() => {}); },
    walk(m) { if (walkCh?.state === 'joined') walkCh.send({ type: 'broadcast', event: 'mv', payload: m }).catch(() => {}); },
    wake,
    undo: (x, y) => rpc('undo_pixel', { p_x: x, p_y: y }),
    savePush: sub => rpc('save_push', { p_endpoint: sub.endpoint, p_p256dh: sub.keys.p256dh, p_auth: sub.keys.auth }),
    vote: b => rpc('vote_area', { p_x0: b.x0, p_y0: b.y0, p_x1: b.x1, p_y1: b.y1 }),
    credits: () => rpc('get_credits'),
    send: body => rpc('send_message', { p_body: body }),
    async messages() {
      const { data, error } = await sb.from('messages').select('id,username,body,created_at').order('id', { ascending: false }).limit(80);
      if (error) throw new Error(error.message);
      return data.reverse();
    },
    remove: id => rpc('delete_message', { p_id: id }),
    ban: name => rpc('ban_player', { p_username: name }),
    on: (ev, cb) => handlers[ev].push(cb),
  };
}

// Same rules as the database, kept in localStorage. Other tabs see changes.
function demoBackend() {
  const KEY = 'tandem-party-demo-v2';
  const bc = 'BroadcastChannel' in window ? new BroadcastChannel(KEY) : null;
  const handlers = { pixel: [], message: [], remove: [], online: [], resync: [], vote: [], lock: [], status: [], looks: [], people: [], walk: [], newer: [] };
  const emit = (ev, v) => handlers[ev].forEach(cb => cb(v));
  // The demo has one player, so each demo vote counts as a different voter
  // and 3 votes lock (the real server needs 20 different people).
  const DEMO_LOCK_VOTES = 3;
  const today = () => new Date(now() + 5.5 * 3600e3).toISOString().slice(0, 10);
  const read = () => {
    const d = JSON.parse(localStorage.getItem(KEY) || '{"pixels":{},"messages":[],"player":null,"seq":0}');
    d.votes ||= []; d.locks ||= {};
    return d;
  };
  const write = d => localStorage.setItem(KEY, JSON.stringify(d));
  bc && (bc.onmessage = e => emit(e.data.ev, e.data.v));
  const fire = (ev, v) => { emit(ev, v); bc && bc.postMessage({ ev, v }); };
  const state = p => {
    const r = refillState(p.bank, p.bankAt);
    const same = p.day === today();
    return { username: p.username, bank: r.bank, next_in: r.nextIn, is_admin: true, banned: false, pixels_placed: p.placed,
             day_pixels: same ? p.dayPixels : 0, day_votes: same ? p.dayVotes : 0, daily_cap: 250, votes_per_day: 5 };
  };
  setTimeout(() => emit('online', 1));
  return {
    live: false,
    async board() {
      const d = read();
      const win = now() - 180 * 60e3;
      return { w: 192, h: 108, bank_max: 10, refill_seconds: 25, frozen_at: '2027-01-01T00:00:00+05:30',
               daily_cap: 250, lock_votes: DEMO_LOCK_VOTES, lock_minutes: 60, vote_window_minutes: 180,
               votes_per_day: 5, vote_box_max: 12,
               pixels: Object.entries(d.pixels).map(([k, v]) => [...k.split(',').map(Number), v[0], v[1]]),
               locks: Object.entries(d.locks).map(([k, v]) => [...k.split(',').map(Number), v[0], v[1]]),
               votes: d.votes.filter(v => Date.parse(v[5]) > win) };
    },
    async me() { const d = read(); return d.player ? state(d.player) : null; },
    async join(name) {
      if (!/^[A-Za-z0-9_]{3,16}$/.test(name)) throw new Error('Names are 3 to 16 letters, numbers or _.');
      const d = read();
      d.player = d.player ? { ...d.player, username: name } : { username: name, bank: 10, bankAt: now(), placed: 0, lastMsg: 0 };
      write(d); return state(d.player);
    },
    async place(x, y, c) {
      const d = read(), p = d.player;
      if (!p) throw new Error('Pick a name first.');
      if (now() >= S.frozenAt) throw new Error('The canvas is frozen. Happy new year!');
      const lk = d.locks[`${x},${y}`];
      if (lk && Date.parse(lk[1]) > now()) throw new Error(`Locked by votes for ${Math.ceil((Date.parse(lk[1]) - now()) / 60e3)} more min.`);
      if (p.day !== today()) { p.day = today(); p.dayPixels = 0; p.dayVotes = 0; }
      if (p.dayPixels >= 250) throw new Error("That's your 250 pixels for today. Back after midnight IST!");
      const r = refillState(p.bank, p.bankAt);
      if (r.bank < 1) throw new Error(`Out of pixels. Next one in ${Math.ceil(r.nextIn)} s.`);
      p.bankAt = r.bank === S.bankMax ? now() : r.bankAt;
      p.bank = r.bank - 1; p.placed++; p.dayPixels++;
      d.pixels[`${x},${y}`] = [c, p.username];
      (d.hist ||= []).push([x, y, c, p.username, now()]);
      if (d.hist.length > 4000) d.hist.splice(0, 1000);
      write(d); fire('pixel', { x, y, color: c, username: p.username });
      return state(p);
    },
    async undo(x, y) {
      const d = read(), p = d.player;
      if (!p) throw new Error('Pick a name first.');
      const h = d.hist || [];
      let k = h.length - 1;
      while (k >= 0 && (h[k][0] !== x || h[k][1] !== y)) k--;
      if (k < 0 || h[k][3] !== p.username) throw new Error("Someone painted over it, so it can't be undone.");
      if (now() - h[k][4] > 120e3) throw new Error('Too late to undo that one.');
      h.splice(k, 1);
      let j = k - 1;
      while (j >= 0 && (h[j][0] !== x || h[j][1] !== y)) j--;
      if (j >= 0) d.pixels[`${x},${y}`] = [h[j][2], h[j][3]]; else delete d.pixels[`${x},${y}`];
      const r = refillState(p.bank, p.bankAt);
      p.bank = Math.min(S.bankMax, r.bank + 1); p.bankAt = p.bank >= S.bankMax ? now() : r.bankAt;
      p.placed = Math.max(0, p.placed - 1); p.dayPixels = Math.max(0, (p.dayPixels || 0) - 1);
      write(d);
      fire('pixel', j >= 0 ? { x, y, color: h[j][2], username: h[j][3] } : { x, y, color: -1, username: null });
      return state(p);
    },
    async savePush() {},
    async send(body) {
      const d = read(), p = d.player;
      if (!p) throw new Error('Pick a name first.');
      body = body.trim().replace(/\s+/g, ' ');
      if (!body) return;
      if (/(https?:|www\.)/i.test(body)) throw new Error('Links are turned off in this chat.');
      if (now() - (p.lastMsg || 0) < 3000) throw new Error('Slow down a little.');
      p.lastMsg = now();
      const m = { id: ++d.seq, username: p.username, body, created_at: new Date().toISOString() };
      d.messages = [...d.messages, m].slice(-80);
      write(d); fire('message', m);
    },
    async vote(b) {
      const d = read(), p = d.player;
      if (!p) throw new Error('Pick a name first.');
      if (p.day !== today()) { p.day = today(); p.dayPixels = 0; p.dayVotes = 0; }
      if (p.dayVotes >= 5) throw new Error("You've used your 5 votes for today.");
      const cells = Object.keys(d.pixels).map(k => k.split(',').map(Number))
        .filter(([x, y]) => x >= b.x0 && x <= b.x1 && y >= b.y0 && y <= b.y1);
      if (!cells.length) throw new Error('That area is empty. Paint something worth saving first.');
      p.dayVotes++;
      const v = [b.x0, b.y0, b.x1, b.y1, 'demo' + (++d.seq), new Date().toISOString()];
      d.votes.push(v);
      fire('vote', { x0: v[0], y0: v[1], x1: v[2], y1: v[3], voter: v[4], created_at: v[5] });
      let locked = 0, most = 0;
      for (const [x, y] of cells) {
        const lk = d.locks[`${x},${y}`];
        if (lk && Date.parse(lk[1]) > now()) continue;
        const after = lk ? Date.parse(lk[0]) : 0;
        const n = d.votes.filter(w => Date.parse(w[5]) > Math.max(after, now() - 180 * 60e3)
          && x >= w[0] && x <= w[2] && y >= w[1] && y <= w[3]).length;
        most = Math.max(most, n);
        if (n >= DEMO_LOCK_VOTES) {
          const at = new Date().toISOString(), until = new Date(now() + 60 * 60e3).toISOString();
          d.locks[`${x},${y}`] = [at, until]; locked++;
          fire('lock', { x, y, locked_at: at, until });
        }
      }
      write(d);
      return { locked, votes: most, needed: DEMO_LOCK_VOTES, me: state(p) };
    },
    async credits() {
      const n = {};
      Object.values(read().pixels).forEach(([, u]) => { n[u] = (n[u] || 0) + 1; });
      return Object.entries(n).sort((a, b) => b[1] - a[1]);
    },
    async messages() { return read().messages; },
    async remove(id) { const d = read(); d.messages = d.messages.filter(m => m.id !== id); write(d); fire('remove', id); },
    async ban() {},
    on: (ev, cb) => handlers[ev].push(cb),
    presence() {},
    emit,
  };
}

/* ================================================================ board */

const board = $('#board'), bctx = board.getContext('2d');
const stage = $('#stage'), reticle = $('#reticle');

function emptyColor(x, y) { return (x + y) & 1 ? EMPTY_B : EMPTY_A; }

function drawCell(x, y) {
  const c = S.cells[y * S.w + x];
  bctx.fillStyle = c < 0 ? emptyColor(x, y) : PALETTE[c][0];
  bctx.fillRect(x, y, 1, 1);
}

function setCell(x, y, color, owner) {
  if (x < 0 || y < 0 || x >= S.w || y >= S.h) return;
  const i = y * S.w + x;
  S.cells[i] = color; S.owners[i] = owner;
  drawCell(x, y);
}

function loadBoard(b) {
  S.w = b.w; S.h = b.h; S.bankMax = b.bank_max; S.refill = b.refill_seconds;
  S.frozenAt = new Date(b.frozen_at);
  if (b.daily_cap) S.dailyCap = b.daily_cap;
  if (b.lock_votes) {
    S.lockVotes = b.lock_votes; S.lockMinutes = b.lock_minutes; S.voteWindow = b.vote_window_minutes;
    S.votesPerDay = b.votes_per_day; S.voteBoxMax = b.vote_box_max;
  }
  S.locks = new Map((b.locks || []).map(([x, y, at, until]) => [y * b.w + x, { lockedAt: Date.parse(at), until: Date.parse(until) }]));
  S.votes = (b.votes || []).map(([x0, y0, x1, y1, voter, t]) => ({ x0, y0, x1, y1, voter, t: Date.parse(t) }));
  S.cells = new Int16Array(S.w * S.h).fill(-1);
  S.owners = new Array(S.w * S.h);
  board.width = S.w; board.height = S.h;
  board.style.width = S.w + 'px'; board.style.height = S.h + 'px';
  for (let y = 0; y < S.h; y++) for (let x = 0; x < S.w; x++) drawCell(x, y);
  b.pixels.forEach(([x, y, c, u]) => setCell(x, y, c, u));
  marks.width = S.w * MARK; marks.height = S.h * MARK;
  marks.style.width = S.w * MARK + 'px'; marks.style.height = S.h * MARK + 'px';
  computeHeat();
}

/* ------------------------------------------------------- locks + votes */

const marks = $('#marks'), mctx = marks.getContext('2d');
const MARK = 4; // overlay units per square, so outlines can be thinner than a square

function lockedNow(i) { const l = S.locks.get(i); return !!l && l.until > now(); }
function lockLeftMin(i) { const l = S.locks.get(i); return l ? Math.ceil((l.until - now()) / 60e3) : 0; }

// Distinct voters per square that still count towards a lock: inside the
// vote window and cast after the square's last lock started.
function computeHeat() {
  const sets = new Map(), win = now() - S.voteWindow * 60e3;
  for (const v of S.votes) {
    if (v.t <= win) continue;
    for (let y = v.y0; y <= v.y1; y++) for (let x = v.x0; x <= v.x1; x++) {
      const i = y * S.w + x, l = S.locks.get(i);
      if (l && v.t <= l.lockedAt) continue;
      let set = sets.get(i); if (!set) sets.set(i, set = new Set());
      set.add(v.voter);
    }
  }
  S.heat = new Map([...sets].map(([i, set]) => [i, set.size]));
  drawMarks();
}

function drawMarks() {
  mctx.clearRect(0, 0, marks.width, marks.height);
  // vote heat while choosing what to protect
  if (S.voteMode) {
    for (const [i, n] of S.heat) {
      if (lockedNow(i) || S.cells[i] < 0) continue;
      mctx.globalAlpha = .25 + .55 * Math.min(1, n / S.lockVotes);
      mctx.fillStyle = '#F5B800';
      mctx.fillRect((i % S.w) * MARK, Math.floor(i / S.w) * MARK, MARK, MARK);
    }
    mctx.globalAlpha = 1;
  }
  // choosing a card area: a dot on each of your squares, so you can find your art
  if (S.cardMode && S.me) {
    for (let i = 0; i < S.owners.length; i++) {
      if (S.owners[i] !== S.me.username) continue;
      const v = S.cells[i], light = v >= 0 && (v >> 5) + ((v >> 2) & 7) * 2 + (v & 3) > 12;
      mctx.fillStyle = light ? '#000000' : '#FFFFFF';
      mctx.fillRect((i % S.w) * MARK + 1, Math.floor(i / S.w) * MARK + 1, 2, 2);
    }
  }
  // locked squares: an ice outline around each locked region
  mctx.fillStyle = LOCK_INK;
  for (const [i, l] of S.locks) {
    if (l.until <= now()) continue;
    const x = i % S.w, y = Math.floor(i / S.w), px = x * MARK, py = y * MARK;
    if (x === 0 || !lockedNow(i - 1)) mctx.fillRect(px, py, 1, MARK);
    if (x === S.w - 1 || !lockedNow(i + 1)) mctx.fillRect(px + MARK - 1, py, 1, MARK);
    if (y === 0 || !lockedNow(i - S.w)) mctx.fillRect(px, py, MARK, 1);
    if (y === S.h - 1 || !lockedNow(i + S.w)) mctx.fillRect(px, py + MARK - 1, MARK, 1);
  }
}

/* ----------------------------------------------------------- view math */

function stageSize() { return { W: stage.clientWidth, H: stage.clientHeight }; }

// On wider screens a strip of street stays visible under the board, so the
// little Santas have somewhere to walk.
const STREET = () => stage.clientWidth >= 700 ? 64 : 0;
function fitScale() {
  const { W, H } = stageSize();
  // leave room for the zoom buttons on the right and the street below
  return Math.max(1, Math.min((W - 112) / S.w, (H - 24 - STREET()) / S.h));
}
const MIN_SCALE = () => Math.min(fitScale(), 2);
const MAX_SCALE = 48;

function clampView() {
  const { W, H } = stageSize();
  const bw = S.w * S.scale, bh = S.h * S.scale;
  // when the board fits, keep it centred; otherwise allow a quarter screen of slack
  if (bw <= W) S.tx = (W - bw) / 2; else S.tx = clamp(S.tx, W - bw - W * .25, W * .25);
  if (bh <= H - STREET()) S.ty = (H - STREET() - bh) / 2; else S.ty = clamp(S.ty, H - bh - H * .25, H * .25);
}

function applyView() {
  clampView();
  board.style.transform = `translate(${S.tx}px, ${S.ty}px) scale(${S.scale})`;
  const f = $('#frame');
  f.style.transform = `translate(${S.tx - 2}px, ${S.ty - 2}px)`;
  f.style.width = S.w * S.scale + 4 + 'px'; f.style.height = S.h * S.scale + 4 + 'px';
  marks.style.transform = `translate(${S.tx}px, ${S.ty}px) scale(${S.scale / MARK})`;
  drawReticle();
  drawBox();
}

function zoomAt(sx, sy, scale) {
  const s = clamp(scale, MIN_SCALE(), MAX_SCALE);
  const bx = (sx - S.tx) / S.scale, by = (sy - S.ty) / S.scale;
  S.scale = s; S.tx = sx - bx * s; S.ty = sy - by * s;
  applyView();
}

function centerOn(x, y, scale) {
  const { W, H } = stageSize();
  S.scale = clamp(scale, MIN_SCALE(), MAX_SCALE);
  S.tx = W / 2 - (x + .5) * S.scale; S.ty = H / 2 - (y + .5) * S.scale;
  applyView();
}

function initialView() {
  const { W } = stageSize();
  // phones: big enough squares to tap (about 13 css px); desktop: whole board
  if (W < 700) centerOn(S.w / 2, S.h / 2, Math.max(fitScale(), W / 30));
  else centerOn(S.w / 2, S.h / 2, fitScale());
}

function cellAt(sx, sy) {
  const x = Math.floor((sx - S.tx) / S.scale), y = Math.floor((sy - S.ty) / S.scale);
  return x >= 0 && y >= 0 && x < S.w && y < S.h ? { x, y } : null;
}

let avSel = '';
function drawReticle() {
  // your avatar walks to wherever the cursor goes (arrows, D-pad, taps)
  if (S.sel && AV && `${S.sel.x},${S.sel.y}` !== avSel) { avSel = `${S.sel.x},${S.sel.y}`; AV.mine(S.sel.x, S.sel.y); shareSpot(S.sel); }
  const c = S.hover || S.sel;
  if (!c) { reticle.hidden = true; return; }
  reticle.hidden = false;
  const s = Math.max(S.scale, 4);
  const off = (s - S.scale) / 2;
  reticle.style.width = reticle.style.height = s + 4 + 'px';
  reticle.style.transform = `translate(${S.tx + c.x * S.scale - off - 2}px, ${S.ty + c.y * S.scale - off - 2}px)`;
  reticle.classList.toggle('pick', !S.hover && !!S.sel);
  $('#coords').textContent = `${c.x}, ${c.y}`;
  const i = c.y * S.w + c.x, o = S.owners[i];
  $('#owner').hidden = !o;
  if (o) $('#owner').textContent = `by ${o}`;
  const info = $('#lockInfo'), n = S.heat.get(i) || 0;
  if (lockedNow(i)) { info.hidden = false; info.textContent = `locked ${lockLeftMin(i)}m`; }
  else if (n && S.cells[i] >= 0) { info.hidden = false; info.textContent = `votes ${n}/${S.lockVotes}`; }
  else info.hidden = true;
}

/* ------------------------------------------------------------ vote mode */

function boxing() { return S.voteMode || S.cardMode; }
function normBox(ax, ay, bx, by) {
  const m = S.cardMode ? Math.max(S.w, S.h) : S.voteBoxMax - 1;
  bx = clamp(bx, ax - m, ax + m); by = clamp(by, ay - m, ay + m);
  return { x0: Math.min(ax, bx), y0: Math.min(ay, by), x1: Math.max(ax, bx), y1: Math.max(ay, by) };
}

function drawBox() {
  const el = $('#voteBox'), b = S.box;
  if (!b) { el.hidden = true; return; }
  el.hidden = false;
  el.style.transform = `translate(${S.tx + b.x0 * S.scale - 2}px, ${S.ty + b.y0 * S.scale - 2}px)`;
  el.style.width = (b.x1 - b.x0 + 1) * S.scale + 4 + 'px';
  el.style.height = (b.y1 - b.y0 + 1) * S.scale + 4 + 'px';
  const dims = `${b.x1 - b.x0 + 1}×${b.y1 - b.y0 + 1}`;
  if (S.cardMode) {
    const mine = countMine(b), ok = mine >= CARD_MIN_MINE;
    el.classList.toggle('short', !ok);
    el.innerHTML = `<span class="dims">${dims} · ${mine} YOURS${ok ? '' : ` (NEED ${CARD_MIN_MINE})`}</span>`;
  } else {
    el.classList.remove('short');
    el.innerHTML = `<span class="dims">${dims}</span>`;
  }
}

function votesLeft() { return Math.max(0, S.votesPerDay - S.dayVotes); }

function setVoteMode(on) {
  if (on && !S.me) return openJoin();
  if (on && votesLeft() < 1) return toast(`You've used your ${S.votesPerDay} votes for today.`);
  if (on && S.cardMode) setCardMode(false);
  S.voteMode = on; S.box = null; S.boxAnchor = null;
  document.body.classList.toggle('voting', on);
  $('#voteBtn').setAttribute('aria-pressed', String(on));
  $('#voteHint').hidden = !on;
  $('#voteHint').textContent = TOUCH
    ? `Middle button at two corners, or drag. Max ${S.voteBoxMax}×${S.voteBoxMax}.`
    : `Drag a box over the art you want to protect. Max ${S.voteBoxMax}×${S.voteBoxMax}. Esc to cancel.`;
  closeVoteBar();
  renderVoteBtn();
  drawMarks(); drawBox();
}

function renderVoteBtn() {
  $('#voteBtnText').textContent = S.voteMode ? 'CANCEL' : `PROTECT ART · ${S.me ? votesLeft() : S.votesPerDay}`;
}

let voteBar = null;
function closeVoteBar() { if (voteBar) { dismiss(voteBar); voteBar = null; } }

function askVote() {
  const b = S.box;
  if (!b) return;
  closeVoteBar();
  const painted = countPainted(b);
  const t = document.createElement('div');
  t.className = 'toast vote-bar';
  t.innerHTML = `<b>Protect this ${b.x1 - b.x0 + 1}×${b.y1 - b.y0 + 1} area?</b><br>`
    + `When ${S.lockVotes} people vote on the same art, its ${painted} painted squares lock for ${S.lockMinutes} min. Empty squares stay open.`
    + `<div class="vb-actions"><button type="button" class="btn gold small" data-v>VOTE (${votesLeft()} LEFT)</button><button type="button" class="btn small" data-c>CANCEL</button></div>`;
  $('[data-v]', t).onclick = () => castVote(b);
  $('[data-c]', t).onclick = () => { S.box = null; S.boxAnchor = null; drawBox(); closeVoteBar(); };
  $('#toasts').append(t);
  voteBar = t;
}

function countPainted(b) {
  let n = 0;
  for (let y = b.y0; y <= b.y1; y++) for (let x = b.x0; x <= b.x1; x++) if (S.cells[y * S.w + x] >= 0) n++;
  return n;
}

async function castVote(b) {
  closeVoteBar();
  try {
    const r = await api.vote(b);
    syncMe(r.me);
    buzz(25);
    sfx(r.locked ? 'lock' : 'vote');
    if (r.locked) toast(`Locked ${r.locked} squares for ${S.lockMinutes} min. Nice teamwork!`);
    else toast(`Vote counted: ${r.votes}/${r.needed}. Get friends to vote on it too.`);
    setVoteMode(false);
  } catch (err) {
    toast(err.message, 'err');
  }
}

/* ----------------------------------------------------------- share card */
// Pick an area of the board with at least CARD_MIN_MINE of your own pixels in
// it and get a 1080 x 1920 story card of it (card.js draws it), with your
// name, avatar and a QR code back to the party.

const CARD_MIN_MINE = 5;
let cardBox = null;

function countMine(b) {
  if (!S.me) return 0;
  let n = 0;
  for (let y = b.y0; y <= b.y1; y++) for (let x = b.x0; x <= b.x1; x++) if (S.owners[y * S.w + x] === S.me.username) n++;
  return n;
}
function myPixelCount() { return S.me ? S.owners.reduce((n, o) => n + (o === S.me.username), 0) : 0; }

function setCardMode(on) {
  if (on && !S.me) return openJoin();
  if (on && myPixelCount() < CARD_MIN_MINE) return toast(`Paint at least ${CARD_MIN_MINE} pixels first, then make a card of your art.`);
  if (on && S.voteMode) setVoteMode(false);
  S.cardMode = on; S.box = null; S.boxAnchor = null;
  document.body.classList.toggle('carding', on);
  $('#cardBtn').setAttribute('aria-pressed', String(on));
  $('#cardBtnText').textContent = on ? 'CANCEL' : 'SHARE CARD';
  $('#voteHint').hidden = !on;
  if (on) $('#voteHint').textContent = TOUCH
    ? `Middle button at two corners, or drag. At least ${CARD_MIN_MINE} of your pixels inside.`
    : `Drag a box over your art. At least ${CARD_MIN_MINE} of your pixels inside. Esc to cancel.`;
  drawMarks(); drawBox();
}

function askCard() {
  const b = S.box;
  if (!b) return;
  if (countMine(b) < CARD_MIN_MINE) {
    toast(`Only ${countMine(b)} of your pixels in there. Include at least ${CARD_MIN_MINE}.`, 'err');
    S.boxAnchor = null;
    return;
  }
  cardBox = b;
  setCardMode(false);
  openCard();
}

// What goes on the card, from the board as it is now.
function cardData(b) {
  const counts = new Map(), byIndex = new Map(), painters = new Set();
  let mine = 0;
  for (let y = b.y0; y <= b.y1; y++) for (let x = b.x0; x <= b.x1; x++) {
    const i = y * S.w + x, v = S.cells[i];
    if (v < 0) continue;
    counts.set(PALETTE[v][0], (counts.get(PALETTE[v][0]) || 0) + 1);
    byIndex.set(v, (byIndex.get(v) || 0) + 1);
    if (S.owners[i]) painters.add(S.owners[i]);
    if (S.owners[i] === S.me.username) mine++;
  }
  const top = [...byIndex].sort((p, q) => q[1] - p[1])[0][0];
  const name = ($('#cardName').value.trim() || S.me.username).slice(0, 24);
  return {
    name, handle: name.toLowerCase() === S.me.username.toLowerCase() ? '' : S.me.username,
    avatar: avatarSprite(myLook()),
    art: {
      x: b.x0, y: b.y0, w: b.x1 - b.x0 + 1, h: b.y1 - b.y0 + 1,
      color: (gx, gy) => { const v = S.cells[(b.y0 + gy) * S.w + b.x0 + gx]; return v < 0 ? emptyColor(b.x0 + gx, b.y0 + gy) : PALETTE[v][0]; },
    },
    counts,
    stats: {
      mine, total: S.me.pixels_placed ?? myPixelCount(), colours: byIndex.size, painters: painters.size,
      top: { hex: PALETTE[top][0], name: PALETTE[top][1] },
    },
    theme: localStorage.getItem('tpp-card-theme') || 'art',
    style: cardStyle(),
    logo: { grid: SPRITES.tandem, ink: INK },
  };
}

// Saved style, or the first one (also for a style that no longer exists).
function cardStyle() {
  const st = localStorage.getItem('tpp-card-style');
  return STYLES.some(x => x.id === st) ? st : STYLES[0].id;
}

function setCardStyle(id) {
  localStorage.setItem('tpp-card-style', id);
  sfx('pick');
  showCardStyle();
  renderCard();
}
function flipStyle(step) {
  const i = STYLES.findIndex(x => x.id === cardStyle());
  setCardStyle(STYLES[(i + step + STYLES.length) % STYLES.length].id);
}
// Mark the current design in the buttons and under the preview.
function showCardStyle() {
  const id = cardStyle(), i = STYLES.findIndex(x => x.id === id);
  $$('#cardStyles button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.style === id)));
  $('#cardWhich').textContent = `${i + 1}/${STYLES.length} · ${STYLES[i].name.toUpperCase()}`;
}

function renderCard() {
  if (!cardBox || !S.me) return;
  drawCard($('#cardCanvas'), cardData(cardBox));
}

async function openCard() {
  const dlg = $('#cardDlg');
  if (!$('#cardName').value) $('#cardName').value = localStorage.getItem('tpp-card-name') || S.me.username;
  const theme = localStorage.getItem('tpp-card-theme') || 'art';
  showCardStyle();
  $$('#cardThemes button').forEach(btn => btn.setAttribute('aria-pressed', String(btn.dataset.theme === theme)));
  dlg.showModal();
  await loadCardFonts();
  renderCard();
}

function cardBlob() { return new Promise(res => $('#cardCanvas').toBlob(res, 'image/png')); }

async function shareCard() {
  const blob = await cardBlob();
  const file = new File([blob], 'tandem-pixel-party-card.png', { type: 'image/png' });
  const text = `My art on the Tandem Pixel Party ${HASHTAG}\n${PARTY_URL}`;
  if (navigator.canShare?.({ files: [file] })) {
    try { await navigator.share({ files: [file], text }); sfx('vote'); return; }
    catch (err) { if (err.name === 'AbortError') return; }
  }
  downloadCard(blob);
}
async function downloadCard(blob) {
  blob ||= await cardBlob();
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'tandem-pixel-party-card.png';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  toast(`Card saved. Post it with ${HASHTAG}`);
}

function setupCard() {
  $('#cardBtn').onclick = () => setCardMode(!S.cardMode);
  const styles = $('#cardStyles');
  STYLES.forEach(st => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'btn small'; b.dataset.style = st.id; b.textContent = st.name.toUpperCase();
    b.onclick = () => setCardStyle(st.id);
    styles.append(b);
  });
  // side arrows, arrow keys and a swipe on the preview flip through the designs
  $('#cardPrev').onclick = () => flipStyle(-1);
  $('#cardNext').onclick = () => flipStyle(1);
  $('#cardDlg').addEventListener('keydown', e => {
    if (e.target.closest('input')) return;
    if (e.key === 'ArrowLeft') { e.preventDefault(); flipStyle(-1); }
    if (e.key === 'ArrowRight') { e.preventDefault(); flipStyle(1); }
  });
  let swipe = null;
  const prev = $('.card-preview');
  prev.addEventListener('pointerdown', e => { swipe = { x: e.clientX, y: e.clientY }; });
  prev.addEventListener('pointerup', e => {
    if (!swipe) return;
    const dx = e.clientX - swipe.x, dy = e.clientY - swipe.y;
    swipe = null;
    if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy)) flipStyle(dx < 0 ? 1 : -1);
  });
  prev.style.touchAction = 'pan-y';
  const themes = $('#cardThemes');
  THEMES.forEach(t => {
    const b = document.createElement('button');
    b.type = 'button'; b.dataset.theme = t.id; b.title = t.name; b.setAttribute('aria-label', t.name);
    if (t.accent) b.style.background = t.accent; else b.classList.add('from-art');
    b.onclick = () => {
      localStorage.setItem('tpp-card-theme', t.id);
      $$('button', themes).forEach(x => x.setAttribute('aria-pressed', String(x === b)));
      sfx('pick'); renderCard();
    };
    themes.append(b);
  });
  let typing = 0;
  $('#cardName').addEventListener('input', () => {
    clearTimeout(typing);
    typing = setTimeout(() => { localStorage.setItem('tpp-card-name', $('#cardName').value.trim()); renderCard(); }, 120);
  });
  // Web Share with files works on phones; desktops get the download only.
  const probe = new File([''], 'x.png', { type: 'image/png' });
  $('#cardShare').hidden = !navigator.canShare?.({ files: [probe] });
  $('#cardShare').onclick = shareCard;
  $('#cardSave').onclick = () => downloadCard();
  $('#cardAgain').onclick = () => { $('#cardDlg').close(); setCardMode(true); };
  $('#cardClose').onclick = () => $('#cardDlg').close();
}

/* --------------------------------------------------------------- input */

const pointers = new Map();
// Position inside the stage. (offsetX is relative to whatever child was hit,
// e.g. the scaled board canvas, so it can't be used here.)
function pt(e) { const r = stage.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }
let drag = null, pinch = null, gestureHadPinch = false;

stage.addEventListener('pointerdown', e => {
  stage.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId, { x: pt(e).x, y: pt(e).y });
  if (pointers.size === 1) {
    gestureHadPinch = false;
    drag = { x: pt(e).x, y: pt(e).y, tx: S.tx, ty: S.ty, moved: false };
    const c = boxing() && e.button === 0 ? cellAt(pt(e).x, pt(e).y) : null;
    if (c) { drag.anchor = c; closeVoteBar(); }
  } else if (pointers.size === 2) {
    gestureHadPinch = true;
    if (drag?.anchor) { drag.anchor = null; S.box = null; drawBox(); }
    const [a, b] = [...pointers.values()];
    pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2, s: S.scale, tx: S.tx, ty: S.ty };
  }
});

stage.addEventListener('pointermove', e => {
  if (pointers.has(e.pointerId)) pointers.set(e.pointerId, { x: pt(e).x, y: pt(e).y });
  if (pinch && pointers.size >= 2) {
    const [a, b] = [...pointers.values()];
    const d = Math.hypot(a.x - b.x, a.y - b.y) || 1, mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
    const s = clamp(pinch.s * d / pinch.d, MIN_SCALE(), MAX_SCALE);
    const bx = (pinch.mx - pinch.tx) / pinch.s, by = (pinch.my - pinch.ty) / pinch.s;
    S.scale = s; S.tx = mx - bx * s; S.ty = my - by * s;
    applyView();
    return;
  }
  if (drag?.anchor && pointers.size === 1) {
    const c = cellAt(clamp(pt(e).x, S.tx, S.tx + S.w * S.scale - 1), clamp(pt(e).y, S.ty, S.ty + S.h * S.scale - 1));
    if (c) { S.box = normBox(drag.anchor.x, drag.anchor.y, c.x, c.y); drawBox(); }
    return;
  }
  if (drag && pointers.size === 1) {
    const dx = pt(e).x - drag.x, dy = pt(e).y - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) > (e.pointerType === 'mouse' ? 4 : 8)) {
      drag.moved = true; stage.classList.add('panning');
    }
    if (drag.moved) { S.tx = drag.tx + dx; S.ty = drag.ty + dy; applyView(); }
    return;
  }
  if (e.pointerType === 'mouse') { S.hover = cellAt(pt(e).x, pt(e).y); drawReticle(); }
});

function endPointer(e) {
  if (!pointers.has(e.pointerId)) return;
  pointers.delete(e.pointerId);
  if (pointers.size < 2) pinch = null;
  if (pointers.size === 1) {
    const [p] = [...pointers.values()];
    drag = { x: p.x, y: p.y, tx: S.tx, ty: S.ty, moved: true };
  }
  if (pointers.size > 0) return;
  stage.classList.remove('panning');
  if (drag?.anchor) {
    if (!S.box) S.box = normBox(drag.anchor.x, drag.anchor.y, drag.anchor.x, drag.anchor.y);
    drag = null; drawBox();
    if (e.type === 'pointerup') S.cardMode ? askCard() : askVote();
    return;
  }
  const tapped = drag && !drag.moved && !gestureHadPinch && e.type === 'pointerup';
  drag = null;
  if (!tapped) return;
  const c = cellAt(pt(e).x, pt(e).y);
  if (!c) return;
  if (e.pointerType === 'mouse') {
    S.hover = c; drawReticle();
    if (e.button !== 0) return;
    AV?.mine(c.x, c.y);
    if (S.pickMode) { pickAt(c); setPickMode(false); }
    else place(c.x, c.y);
  }
  else { S.sel = c; S.hover = null; drawReticle(); updatePlaceBtn(); }
}
stage.addEventListener('pointerup', endPointer);
stage.addEventListener('pointercancel', endPointer);
stage.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse' && !pointers.size) { S.hover = null; drawReticle(); } });

stage.addEventListener('wheel', e => {
  e.preventDefault();
  const k = Math.exp(-e.deltaY * (e.ctrlKey ? .01 : .0018));
  zoomAt(pt(e).x, pt(e).y, S.scale * k);
}, { passive: false });

stage.addEventListener('keydown', e => {
  const c = S.sel || S.hover || { x: S.w >> 1, y: S.h >> 1 };
  const mv = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
  if (mv) {
    e.preventDefault();
    S.hover = null;
    S.sel = { x: clamp(c.x + mv[0], 0, S.w - 1), y: clamp(c.y + mv[1], 0, S.h - 1) };
    drawReticle(); updatePlaceBtn();
  } else if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault(); if (S.sel) place(S.sel.x, S.sel.y);
  }
});

addEventListener('keydown', e => {
  if (e.target.closest('input, textarea, dialog')) return;
  if (e.key === 'Escape' && S.voteMode) { setVoteMode(false); return; }
  if (e.key === 'Escape' && S.cardMode) { setCardMode(false); return; }
  if (e.key === 'Escape' && S.pickMode) { setPickMode(false); return; }
  const { W, H } = stageSize();
  if (e.key === '+' || e.key === '=') zoomAt(W / 2, H / 2, S.scale * 1.4);
  else if (e.key === '-') zoomAt(W / 2, H / 2, S.scale / 1.4);
  else if (e.key === '[' || e.key === ']') { const k = FESTIVE.indexOf(S.color); pickColor(FESTIVE[(Math.max(0, k) + (e.key === ']' ? 1 : FESTIVE.length - 1)) % FESTIVE.length]); }
  else if (e.key === 'i' || e.key === 'I') setPickMode(!S.pickMode);
});

$('#zoomIn').onclick = () => { const { W, H } = stageSize(); zoomAt(W / 2, H / 2, S.scale * 1.6); };
$('#zoomOut').onclick = () => { const { W, H } = stageSize(); zoomAt(W / 2, H / 2, S.scale / 1.6); };
$('#zoomFit').onclick = () => centerOn(S.w / 2, S.h / 2, fitScale());

new ResizeObserver(() => applyView()).observe(stage);

/* ============================================================== palette */
// Top row: your recent colours. Below: festive quick colours, then the
// eyedropper (take a colour from the canvas) and the full 256-colour picker.

let recent = (() => { try { return JSON.parse(localStorage.getItem('tpp-recent')) || []; } catch { return []; } })()
  .filter(i => i >= 0 && i < 256);

function paletteCols() { return matchMedia('(max-width: 959px)').matches && TOUCH ? 4 : 8; }

function swatch(i, cls = '') {
  const b = document.createElement('button');
  b.type = 'button'; b.className = cls;
  b.style.background = PALETTE[i][0];
  b.dataset.c = i;
  b.setAttribute('role', 'radio');
  b.setAttribute('aria-label', PALETTE[i][1]);
  b.title = PALETTE[i][1];
  b.onclick = () => pickColor(i);
  return b;
}

function toolBtn(id, label, svg, onclick) {
  const b = document.createElement('button');
  b.type = 'button'; b.className = 'tool'; b.id = id;
  b.setAttribute('aria-label', label); b.title = label;
  b.innerHTML = svg;
  b.onclick = onclick;
  return b;
}

function buildPalette() {
  const el = $('#palette'), cols = paletteCols();
  el.style.setProperty('--cols', cols);
  // recent row, topped up with festive colours until you've used some
  const top = [...recent, ...FESTIVE.filter(i => !recent.includes(i))].slice(0, cols);
  const quick = FESTIVE.filter(i => !top.includes(i)).slice(0, cols * (cols === 4 ? 3 : 2) - 2);
  el.replaceChildren(
    ...top.map(i => swatch(i, 'recent')),
    ...quick.map(i => swatch(i)),
    toolBtn('pickTool', 'Take a colour from the canvas (I)',
      '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M11 1l4 4-2 2-1-1-6 6H4v2H2v-2h2v-2l6-6-1-1z" fill="currentColor"/></svg>',
      () => TOUCH ? pickUnderCursor() : setPickMode(!S.pickMode)),
    toolBtn('moreTool', 'All 256 colours',
      '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1 1h4v4H1zM6 1h4v4H6zM11 1h4v4h-4zM1 6h4v4H1zM6 6h4v4H6zM11 6h4v4h-4zM1 11h4v4H1zM6 11h4v4H6zM11 11h4v4h-4z" fill="currentColor"/></svg>',
      openPicker),
  );
  markSelected();
}

function markSelected() {
  $$('#palette [data-c], #picker [data-c]').forEach(b => b.setAttribute('aria-checked', String(+b.dataset.c === S.color)));
  const more = $('#moreTool');
  // a colour that isn't in the quick rows shows on the picker button
  if (more) {
    const shown = $$('#palette [data-c]').some(b => +b.dataset.c === S.color);
    more.style.background = shown ? '' : PALETTE[S.color][0];
    more.classList.toggle('holding', !shown);
  }
}

function pickColor(i) {
  if (S.color !== i) sfx('pick');
  S.color = i;
  markSelected();
  updatePlaceBtn();
  try { localStorage.setItem('tpp-color', i); } catch {}
}

function rememberColor(i) {
  recent = [i, ...recent.filter(c => c !== i)].slice(0, 8);
  try { localStorage.setItem('tpp-recent', JSON.stringify(recent)); } catch {}
  buildPalette();
}

// Eyedropper. Desktop: a mode, the next click on the board takes that colour.
// Touch: takes the colour under the controller cursor straight away.
function setPickMode(on) {
  S.pickMode = on;
  document.body.classList.toggle('picking', on);
  $('#pickTool')?.setAttribute('aria-pressed', String(on));
  if (on) toast('Click any square to take its colour.');
}
function pickAt(c) {
  const v = S.cells[c.y * S.w + c.x];
  if (v >= 0) { pickColor(v); buzz(30); toast(`Picked ${PALETTE[v][1]}`); }
  else toast('That square is empty. Nothing to pick up.');
}
function pickUnderCursor() { pickAt(cursor()); drawReticle(); }

// The full 8-bit palette: four 8x8 panels (one per blue level), red down, green across.
function openPicker() {
  const dlg = $('#picker'), grid = $('#pickerGrid');
  if (!grid.children.length) {
    for (let panel = 0; panel < 4; panel++) {
      const p = document.createElement('div');
      p.className = 'picker-panel';
      for (let r = 0; r < 8; r++) for (let g = 0; g < 8; g++) {
        const i = (r << 5) | (g << 2) | panel;
        const b = swatch(i);
        b.onclick = () => { pickColor(i); dlg.close(); };
        p.append(b);
      }
      grid.append(p);
    }
  }
  markSelected();
  dlg.showModal();
}

/* ================================================================= bank */

function syncMe(me) {
  if (!me) return;
  try { localStorage.setItem('tpp-name', me.username); } catch {}
  const before = S.me?.pixels_placed ?? me.pixels_placed;
  S.me = me;
  S.bank = me.bank;
  S.nextAt = me.bank < S.bankMax ? now() + me.next_in * 1000 : 0;
  if (me.daily_cap != null) {
    S.dailyCap = me.daily_cap; S.dayPixels = me.day_pixels; S.dayVotes = me.day_votes; S.votesPerDay = me.votes_per_day;
  }
  $('#youName').textContent = me.username;
  if (AV) { AV.setMe(me.username, cursor()); AV.setLook(me.username, myLook()); api.presence?.(me.username, myLook(), cursor()); }
  renderVoteBtn();
  document.body.classList.toggle('is-admin', !!me.is_admin);
  milestones(before, me.pixels_placed);
  renderBank();
}

function tickBank() {
  if (!S.me) return;
  while (S.bank < S.bankMax && S.nextAt && now() >= S.nextAt) {
    S.bank++;
    S.nextAt = S.bank < S.bankMax ? S.nextAt + S.refill * 1000 : 0;
  }
}

function renderBank() {
  const el = $('#bank');
  if (el.children.length !== S.bankMax) {
    el.style.setProperty('--n', S.bankMax);
    el.replaceChildren(...Array.from({ length: S.bankMax }, () => document.createElement('span')));
  }
  const left = S.nextAt ? Math.max(0, (S.nextAt - now()) / 1000) : 0;
  [...el.children].forEach((s, i) => {
    s.className = i < S.bank ? 'on' : (i === S.bank && S.bank < S.bankMax ? 'charging' : '');
    if (s.className === 'charging') s.style.setProperty('--p', (1 - left / S.refill).toFixed(3));
  });
  $('#bankText').textContent = S.me ? `${S.bank}/${S.bankMax}` : `0/${S.bankMax}`;
  $('#bankNext').textContent = !S.me ? 'Join to start painting'
    : S.frozen ? 'The canvas is frozen'
    : S.bank >= S.bankMax ? 'Full. Go paint something!'
    : `Next pixel in ${Math.ceil(left)}s`;
  const day = $('#dayLine');
  day.hidden = !S.me;
  if (S.me) day.innerHTML = `Today <b>${S.dayPixels}/${S.dailyCap}</b> pixels · <b>${votesLeft()}</b> votes left`;
  updatePlaceBtn(left);
}

// The paint button wears the selected colour; when you're out it shows the wait.
function updatePlaceBtn(left) {
  const btn = $('#paintBtn');
  if (left == null) left = S.nextAt ? Math.max(0, (S.nextAt - now()) / 1000) : 0;
  btn.style.setProperty('--paint', PALETTE[S.color][0]);
  const out = S.frozen || (S.me && S.bank < 1);
  btn.classList.toggle('empty', !!out);
  $('#paintLabel').textContent = S.frozen ? 'ICE' : !S.me ? 'JOIN' : S.bank < 1 ? `${Math.ceil(left)}S` : '';
  btn.setAttribute('aria-label', !S.me ? 'Join to paint' : out ? `Next pixel in ${Math.ceil(left)} seconds` : `Paint ${PALETTE[S.color][1]}`);
}

/* =========================================================== controller */

const buzz = ms => { try { navigator.vibrate?.(ms); } catch {} };

function cursor() {
  if (!S.sel) {
    const { W, H } = stageSize();
    const c = cellAt(W / 2, H / 2) || { x: S.w >> 1, y: S.h >> 1 };
    S.sel = c;
  }
  return S.sel;
}

// Keep the cursor a couple of squares inside the view; scroll the board if not.
function keepInView(c) {
  const { W, H } = stageSize();
  const m = Math.max(S.scale * 2, 28);
  const sx = S.tx + c.x * S.scale, sy = S.ty + c.y * S.scale;
  if (sx < m) S.tx += m - sx;
  else if (sx + S.scale > W - m - 46) S.tx -= sx + S.scale - (W - m - 46); // zoom buttons live on the right
  if (sy < m) S.ty += m - sy;
  else if (sy + S.scale > H - m) S.ty -= sy + S.scale - (H - m);
  applyView();
}

function moveCursor(dx, dy) {
  sfx('tick');
  const c = cursor();
  S.hover = null;
  S.sel = { x: clamp(c.x + dx, 0, S.w - 1), y: clamp(c.y + dy, 0, S.h - 1) };
  if (boxing() && S.boxAnchor) {
    S.box = normBox(S.boxAnchor.x, S.boxAnchor.y, S.sel.x, S.sel.y);
    S.sel = { x: S.box.x0 === S.boxAnchor.x ? S.box.x1 : S.box.x0, y: S.box.y0 === S.boxAnchor.y ? S.box.y1 : S.box.y0 };
  }
  keepInView(S.sel);
  drawReticle(); drawBox();
}

function setupPad() {
  // arrows: one square per press, then repeat while held, speeding up
  $$('.dp[data-dir]').forEach(btn => {
    const [dx, dy] = btn.dataset.dir.split(',').map(Number);
    let timer = 0, held = 0;
    const stop = () => { clearTimeout(timer); timer = 0; btn.classList.remove('pressed'); };
    const tick = () => {
      moveCursor(dx, dy);
      held++;
      timer = setTimeout(tick, held < 6 ? 110 : held < 20 ? 60 : 30);
    };
    btn.addEventListener('pointerdown', e => {
      e.preventDefault();
      btn.setPointerCapture(e.pointerId);
      btn.classList.add('pressed');
      held = 0; moveCursor(dx, dy);
      timer = setTimeout(tick, 320);
    });
    ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(ev => btn.addEventListener(ev, stop));
  });

  // centre: tap paints; long-press copies the colour under the cursor
  const a = $('#paintBtn');
  let longT = 0, longFired = false;
  a.addEventListener('pointerdown', e => {
    e.preventDefault();
    a.setPointerCapture(e.pointerId);
    a.classList.add('pressed');
    longFired = false;
    longT = setTimeout(() => {
      longFired = true;
      const c = cursor(), v = S.cells[c.y * S.w + c.x];
      pickAt(c);
    }, 500);
  });
  a.addEventListener('pointerup', () => {
    clearTimeout(longT); a.classList.remove('pressed');
    if (longFired) return;
    if (!S.me) return openJoin();
    const c = cursor();
    drawReticle();
    if (boxing()) { votePress(); return; }
    place(c.x, c.y);
  });
  a.addEventListener('pointercancel', () => { clearTimeout(longT); a.classList.remove('pressed'); });
  $$('.dpad, .dp').forEach(el => el.addEventListener('contextmenu', e => e.preventDefault()));
}

// In protect mode the middle button marks corners: 1st press one corner,
// moving the cursor stretches the box, 2nd press the other corner.
function votePress() {
  const c = cursor();
  buzz(10);
  if (!S.boxAnchor) {
    S.boxAnchor = c; S.box = normBox(c.x, c.y, c.x, c.y); drawBox();
    toast('First corner set. Move to the opposite corner and press the middle button again.');
  } else {
    S.box = normBox(S.boxAnchor.x, S.boxAnchor.y, c.x, c.y); drawBox();
    S.cardMode ? askCard() : askVote();
  }
}

/* ================================================================= undo */
// Take back your own pixels, newest first, within 2 minutes and only while
// nobody has painted over them. The server checks the same rules.

const UNDO_MS = 120e3;
function renderUndo() {
  S.undo = S.undo.filter(u => now() - u.t < UNDO_MS);
  $('#undoBtn').disabled = !S.undo.length;
}

async function undo() {
  renderUndo();
  const u = S.undo.pop();
  if (!u) { toast('Nothing to undo.'); return; }
  const i = u.y * S.w + u.x;
  if (S.cells[i] !== u.color || S.owners[i] !== S.me?.username) { renderUndo(); toast("Someone painted over it, so it can't be undone."); return; }
  setCell(u.x, u.y, u.prev[0], u.prev[1]);
  buzz(10);
  try {
    sfx('undo');
    syncMe(await api.undo(u.x, u.y));
    S.dayPixels = Math.max(0, S.dayPixels);
  } catch (err) {
    if (S.cells[i] === u.prev[0]) setCell(u.x, u.y, u.color, S.me.username);
    toast(err.message, 'err');
  }
  renderUndo(); drawReticle();
}
$('#undoBtn').onclick = undo;
addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z' && !e.target.closest?.('input, textarea')) {
    e.preventDefault(); undo();
  }
});

/* ================================================================ place */

let api;

async function place(x, y) {
  if (!S.me) return openJoin();
  if (S.frozen) return toast('The canvas is frozen. Happy 2027!');
  tickBank();
  if (S.bank < 1) {
    const s = Math.ceil((S.nextAt - now()) / 1000);
    toast(`Out of pixels. Next one in ${s}s.`);
    maybePromo('OUT OF PIXELS FOR A MOMENT');
    return;
  }
  const i = y * S.w + x;
  const prev = [S.cells[i], S.owners[i]];
  if (prev[0] === S.color) { toast('That square is already this colour.'); return; }
  if (lockedNow(i)) { toast(`Locked by votes for ${lockLeftMin(i)} more min.`); return; }
  if (S.dayPixels >= S.dailyCap) {
    toast(`That's your ${S.dailyCap} pixels for today. Back after midnight IST!`);
    maybePromo("YOU'VE PAINTED A LOT TODAY", true);
    return;
  }
  S.dayPixels++;
  setCell(x, y, S.color, S.me.username);
  if (S.bank === S.bankMax) S.nextAt = now() + S.refill * 1000;
  S.bank--;
  renderBank();
  spark(x, y);
  AV?.painted(x, y, PALETTE[S.color]?.[0]);
  shareSpot({ x, y });
  sfx('place', S.color);
  buzz(15);
  try {
    const me = await api.place(x, y, S.color);
    syncMe(me);
    if (recent[0] !== S.color) rememberColor(S.color);
    S.undo.push({ x, y, color: S.color, prev, t: now() });
    if (S.undo.length > 50) S.undo.shift();
    renderUndo();
    maybeAskPush();
    S.placedThisVisit++;
    if (S.me.pixels_placed === 1) maybePromo('YOUR FIRST PIXEL IS LIVE', true);
    else if (S.bank === 0) maybePromo('OUT OF PIXELS FOR A MOMENT');
  } catch (err) {
    if (S.cells[i] === S.color) setCell(x, y, prev[0], prev[1]);
    S.dayPixels = Math.max(0, S.dayPixels - 1);
    toast(err.message, 'err');
    api.me().then(syncMe).catch(() => {});
  }
}

function spark(x, y) {
  if (REDUCED) return;
  const cx = S.tx + (x + .5) * S.scale, cy = S.ty + (y + .5) * S.scale;
  for (let k = 0; k < 8; k++) {
    const d = document.createElement('i');
    d.className = 'spark';
    const a = k * Math.PI / 4, r = 14 + S.scale;
    d.style.left = cx - 2 + 'px'; d.style.top = cy - 2 + 'px';
    d.style.background = k % 2 ? '#F5B800' : PALETTE[S.color][0];
    d.style.setProperty('--dx', Math.round(Math.cos(a) * r) + 'px');
    d.style.setProperty('--dy', Math.round(Math.sin(a) * r) + 'px');
    stage.append(d);
    setTimeout(() => d.remove(), 520);
  }
}

function milestones(before, after) {
  for (const m of [10, 25, 50, 100, 250, 500]) {
    if (before < m && after >= m) toast(`${m} pixels placed. You're a legend.`);
  }
}

/* ================================================================= chat */

const msgs = $('#msgs');
let unread = 0;

function nameColor(name) {
  if (S.me && name.toLowerCase() === S.me.username.toLowerCase()) return '#F5B800';
  let h = 0; for (const ch of name.toLowerCase()) h = (h * 31 + ch.charCodeAt(0)) | 0;
  return NAME_COLORS[Math.abs(h) % NAME_COLORS.length];
}

function addMessage(m, quiet) {
  if (msgs.querySelector(`[data-id="${m.id}"]`)) return;
  if (!quiet && m.username !== S.me?.username && !mentionsMe(m.body)) sfx('msg');
  const nearBottom = msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 60;
  const li = document.createElement('li');
  li.dataset.id = m.id;
  const who = document.createElement('span');
  who.className = 'who'; who.textContent = m.username; who.style.color = nameColor(m.username);
  who.onclick = () => mentionInsert(m.username);
  const body = document.createElement('span');
  const pinged = renderBody(body, m.body) && S.me && m.username.toLowerCase() !== S.me.username.toLowerCase();
  if (pinged) li.classList.add('pinged');
  li.title = new Date(m.created_at).toLocaleString();
  li.append(who, body);
  seenNames.add(m.username);
  if (pinged && !quiet) pingMe(m);
  if (S.me?.is_admin && api.live) {
    const del = document.createElement('button');
    del.className = 'del'; del.type = 'button'; del.textContent = 'delete';
    del.onclick = () => api.remove(m.id).catch(e => toast(e.message, 'err'));
    const ban = document.createElement('button');
    ban.className = 'ban'; ban.type = 'button'; ban.textContent = 'ban';
    ban.onclick = () => { if (confirmBan(m.username)) api.ban(m.username).then(() => toast(`${m.username} banned.`)).catch(e => toast(e.message, 'err')); };
    li.prepend(ban, del);
  }
  msgs.append(li);
  while (msgs.children.length > 150) msgs.firstElementChild.remove();
  if (nearBottom || quiet) msgs.scrollTop = msgs.scrollHeight;
  if (!quiet && !isChatVisible()) { unread++; $('#chatBadge').hidden = false; $('#chatBadge').textContent = unread > 99 ? '99+' : unread; }
}

// Two clicks within 3 s instead of a blocking confirm() dialog.
let banArm = null;
function confirmBan(name) {
  if (banArm && banArm.name === name && now() - banArm.at < 3000) { banArm = null; return true; }
  banArm = { name, at: now() };
  toast(`Press ban again to ban ${name}.`);
  return false;
}

/* ---------------------------------------------------------- @mentions */
// "@name" in a message pings that player: highlighted, a ping sound, the
// Chat tab badge, and a notification if the tab is in the background.

const MENTION = /@([A-Za-z0-9_]{3,16})(?![A-Za-z0-9_])/g;
const seenNames = new Set();
const mentionsMe = text => !!S.me && [...text.matchAll(MENTION)].some(x => x[1].toLowerCase() === S.me.username.toLowerCase());

// Writes the text with @names styled; returns whether it mentions me.
function renderBody(el, text) {
  let last = 0, me = false;
  for (const x of text.matchAll(MENTION)) {
    el.append(text.slice(last, x.index));
    const s = document.createElement('span');
    s.className = 'mention'; s.textContent = x[0];
    if (S.me && x[1].toLowerCase() === S.me.username.toLowerCase()) { s.classList.add('me'); me = true; }
    el.append(s);
    last = x.index + x[0].length;
  }
  el.append(text.slice(last));
  return me;
}

const lastPingFrom = new Map();
let pingsWhileHidden = 0;
const baseTitle = document.title;
function pingMe(m) {
  const t = now();
  if (t - (lastPingFrom.get(m.username) || 0) < 10000) return;   // one ping per sender per 10 s
  lastPingFrom.set(m.username, t);
  sfx('ping');
  if (!isChatVisible()) { $('#chatBadge').hidden = false; $('#chatBadge').textContent = '@'; $('#chatBadge').classList.add('ping'); }
  if (document.hidden) {
    pingsWhileHidden++;
    document.title = `(${pingsWhileHidden}) @${m.username} pinged you · ${baseTitle}`;
    if ('Notification' in window && Notification.permission === 'granted') {
      const opts = { body: `${m.username}: ${m.body}`.slice(0, 140), tag: 'ping', data: { url: location.href }, icon: '../favicon.png' };
      navigator.serviceWorker?.getRegistration().then(r => r ? r.showNotification('You were pinged in Pixel Party', opts) : new Notification('You were pinged in Pixel Party', opts)).catch(() => {});
    }
  }
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) { pingsWhileHidden = 0; document.title = baseTitle; } });

// Tap a name in the chat to ping them back
function mentionInsert(name) {
  if (S.me && name.toLowerCase() === S.me.username.toLowerCase()) return;
  const input = $('#sayInput');
  const pre = input.value && !input.value.endsWith(' ') ? input.value + ' ' : input.value;
  input.value = `${pre}@${name} `;
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
}

// Autocomplete after typing "@"
let painterNames = null, mentionPick = 0;
const mentionList = $('#mentionList');
async function knownNames() {
  if (!painterNames) {
    painterNames = [];
    try { painterNames = (await api.credits()).map(([u]) => u); } catch {}
    setTimeout(() => { painterNames = null; }, 60000);
  }
  return [...new Set([...seenNames, ...painterNames])];
}
function mentionToken() {
  const input = $('#sayInput'), upto = input.value.slice(0, input.selectionStart);
  const m = /(?:^|\s)@([A-Za-z0-9_]{0,16})$/.exec(upto);
  return m ? { q: m[1], start: upto.length - m[1].length - 1 } : null;
}
async function updateMentions() {
  const tok = mentionToken();
  if (!tok) return closeMentions();
  const q = tok.q.toLowerCase(), me = S.me?.username.toLowerCase();
  const names = (await knownNames()).filter(n => n.toLowerCase() !== me && n.toLowerCase().startsWith(q))
    .sort((a, b) => a.length - b.length || a.localeCompare(b)).slice(0, 5);
  if (!names.length || mentionToken()?.q !== tok.q) return closeMentions();
  mentionPick = Math.min(mentionPick, names.length - 1);
  mentionList.replaceChildren(...names.map((n, i) => {
    const li = document.createElement('li');
    li.textContent = '@' + n; li.style.color = nameColor(n);
    li.setAttribute('role', 'option'); li.setAttribute('aria-selected', i === mentionPick);
    li.addEventListener('pointerdown', e => { e.preventDefault(); chooseMention(n); });
    return li;
  }));
  mentionList.hidden = false;
}
function closeMentions() { mentionList.hidden = true; mentionPick = 0; }
function chooseMention(name) {
  const input = $('#sayInput'), tok = mentionToken();
  if (!tok) return;
  const after = input.value.slice(input.selectionStart).replace(/^[A-Za-z0-9_]*/, '');
  input.value = input.value.slice(0, tok.start) + '@' + name + ' ' + after.replace(/^\s/, '');
  const at = tok.start + name.length + 2;
  input.setSelectionRange(at, at);
  closeMentions();
}
$('#sayInput').addEventListener('input', () => { mentionPick = 0; updateMentions(); });
$('#sayInput').addEventListener('blur', () => setTimeout(closeMentions, 100));
$('#sayInput').addEventListener('keydown', e => {
  if (mentionList.hidden) return;
  const items = [...mentionList.children];
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    mentionPick = (mentionPick + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length;
    items.forEach((li, i) => li.setAttribute('aria-selected', i === mentionPick));
  } else if (e.key === 'Enter' || e.key === 'Tab') {
    e.preventDefault(); e.stopPropagation();
    chooseMention(items[mentionPick].textContent.slice(1));
  } else if (e.key === 'Escape') { e.preventDefault(); closeMentions(); }
});

function isChatVisible() {
  return matchMedia('(min-width: 960px)').matches || $('#chatSheet').classList.contains('open');
}

$('#sayForm').addEventListener('submit', async e => {
  e.preventDefault();
  if (!S.me) return openJoin();
  const input = $('#sayInput'), body = input.value.trim();
  if (!body) return;
  input.disabled = true;
  try { await api.send(body); input.value = ''; sfx('send'); }
  catch (err) { toast(err.message, 'err'); }
  finally { input.disabled = false; input.focus(); }
});

/* =============================================================== sheets */

function openSheet(id) {
  $$('.sheet').forEach(s => s.classList.toggle('open', s.dataset.sheetId === id));
  $('#scrim').hidden = !id || matchMedia('(min-width: 960px)').matches;
  if (id === 'chat') { unread = 0; $('#chatBadge').hidden = true; $('#chatBadge').classList.remove('ping'); msgs.scrollTop = msgs.scrollHeight; }
}
$$('.tab').forEach(t => t.onclick = () => openSheet(t.dataset.sheet));
$$('[data-close-sheet]').forEach(b => b.onclick = () => openSheet(null));
$('#scrim').onclick = () => openSheet(null);

/* ========================================================= join + fullscreen */

const FS_OK = !!(document.fullscreenEnabled || document.webkitFullscreenEnabled);
function enterFullscreen() {
  const el = document.documentElement;
  const req = el.requestFullscreen || el.webkitRequestFullscreen;
  if (req && !document.fullscreenElement) return Promise.resolve(req.call(el, { navigationUI: 'hide' })).catch(() => {});
}
function toggleFullscreen() {
  if (document.fullscreenElement || document.webkitFullscreenElement) (document.exitFullscreen || document.webkitExitFullscreen).call(document);
  else enterFullscreen();
}
if (FS_OK) {
  $('#fsBtn').hidden = false;
  $('#fsBtn').onclick = toggleFullscreen;
  $('#fsOpt').hidden = !TOUCH;
}

const join = $('#join');
function openJoin() {
  if (join.open) return;
  const saved = localStorage.getItem('tpp-name');
  if (saved && !$('#joinName').value) $('#joinName').value = saved;
  join.showModal();
  setTimeout(() => $('#joinName').focus({ preventScroll: true }), 50);
}
join.addEventListener('cancel', e => e.preventDefault());
$('#joinWatch').onclick = () => { join.close(); toast('Just looking. Tap JOIN or any square when you want to paint.'); };

$('#joinName').addEventListener('input', e => {
  e.target.value = e.target.value.replace(/[^A-Za-z0-9_]/g, '').slice(0, 16);
  $('#joinErr').hidden = true;
});

$('#joinForm').addEventListener('submit', async e => {
  e.preventDefault();
  const name = $('#joinName').value.trim();
  const err = $('#joinErr');
  if (!/^[A-Za-z0-9_]{3,16}$/.test(name)) {
    err.textContent = 'Names are 3 to 16 letters, numbers or _.'; err.hidden = false; return;
  }
  // fullscreen has to start inside the click, before any await
  if (FS_OK && TOUCH && $('#joinFs').checked) enterFullscreen();
  const btn = $('#joinBtn');
  btn.disabled = true; btn.textContent = 'JOINING...';
  try {
    syncMe(await api.join(name, captcha.token));
    sfx('join');
    join.close();
    refreshChatAdmin();
    setTimeout(() => { if (!localStorage.getItem('tpp-tour')) startTour(); else toast(`Welcome back, ${name}!`); }, 250);
  } catch (ex) {
    err.textContent = ex.message; err.hidden = false;
    captcha.reset();
  } finally {
    btn.disabled = false; btn.textContent = 'JOIN THE PARTY';
  }
});

// Optional Cloudflare Turnstile check before sign-in (set CONFIG.turnstileSiteKey
// and turn on captcha in Supabase Auth). Stops scripts from minting accounts.
const captcha = { token: null, id: null, reset() { this.token = null; if (this.id != null) window.turnstile?.reset(this.id); } };
function setupCaptcha() {
  if (!CONFIG.turnstileSiteKey) return;
  const box = $('#captcha'); box.hidden = false;
  const s = document.createElement('script');
  s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
  s.onload = () => {
    captcha.id = window.turnstile.render(box, {
      sitekey: CONFIG.turnstileSiteKey, theme: 'dark',
      callback: t => { captcha.token = t; },
      'expired-callback': () => { captcha.token = null; },
    });
  };
  document.head.append(s);
}

/* ============================================================== avatars */

let AV = null, onlineNow = 1, spotSentAt = 0, spotSent = '', spotTimer = 0, mySpot = null;
let walkSentAt = 0, walkSent = '', walkTimer = 0;
// Your avatar's moves go to everyone right away on the walk channel. Every
// move reaches every player, so in a big crowd each player sends a bit less
// often (always the latest spot): 0.4 s alone, ~0.8 s at 10, ~3 s at 20.
function shareWalk() {
  if (!S.me || !AV || !api.walk || !mySpot) return;
  const key = `${mySpot.x},${mySpot.y}`;
  if (key === walkSent) return;
  const gap = Math.max(400, onlineNow * onlineNow * 8), wait = walkSentAt + gap - now();
  clearTimeout(walkTimer);
  if (wait > 0) { walkTimer = setTimeout(shareWalk, wait + 20); return; }
  walkSentAt = now(); walkSent = key;
  api.walk({ n: S.me.username, x: mySpot.x, y: mySpot.y, l: myLook() });
}
// And, slowly, through "who's online", so people who join later find you
// where you are: at most every 15 s, less often in a big crowd.
function shareSpot(at) {
  if (at) mySpot = at;
  shareWalk();
  if (!S.me || !AV || !api.presence) return;
  const c = mySpot || cursor(), key = `${c.x},${c.y}`;
  if (key === spotSent) return;
  const gap = Math.max(15000, onlineNow * 2000), wait = spotSentAt + gap - now();
  if (wait > 0) { clearTimeout(spotTimer); spotTimer = setTimeout(shareSpot, wait + 50); return; }
  spotSentAt = now(); spotSent = key;
  api.presence(S.me.username, myLook(), c);
}
function myLook() {
  let l = localStorage.getItem('tpp-look');
  if (!l) { l = defaultLook(S.me?.username || localStorage.getItem('tpp-name') || String(Math.random())); localStorage.setItem('tpp-look', l); }
  return l;
}
function setMyLook(look) {
  localStorage.setItem('tpp-look', look);
  renderAvatarBits();
  if (S.me && AV) { AV.setLook(S.me.username, look); api.presence?.(S.me.username, look, S.sel || cursor()); }
}
function renderAvatarBits() {
  $$('canvas[data-my-avatar]').forEach(c => drawAvatarPreview(c, myLook(), +c.dataset.px || 2));
  $$('.av-picker').forEach(fillPicker);
}
// preset buttons + outfit colours; used in the join box and the avatar dialog
function fillPicker(box) {
  const [cur, tint] = myLook().split(':');
  const presets = box.querySelector('.av-presets'), tints = box.querySelector('.av-tints');
  if (!presets.children.length) {
    AVATAR_PRESETS.forEach(p => {
      const b = document.createElement('button');
      b.type = 'button'; b.dataset.preset = p.id; b.title = p.name; b.setAttribute('aria-label', p.name);
      b.append(document.createElement('canvas'));
      b.onclick = () => { setMyLook(`${p.id}:${myLook().split(':')[1]}`); sfx('pick'); };
      presets.append(b);
    });
    AVATAR_TINTS.forEach((c, i) => {
      const b = document.createElement('button');
      b.type = 'button'; b.dataset.tint = i; b.style.background = c; b.setAttribute('aria-label', 'Outfit colour ' + (i + 1));
      b.onclick = () => { setMyLook(`${myLook().split(':')[0]}:${i}`); sfx('pick'); };
      tints.append(b);
    });
  }
  [...presets.children].forEach(b => { drawAvatarPreview(b.firstChild, `${b.dataset.preset}:${tint}`, 3); b.setAttribute('aria-pressed', b.dataset.preset === cur); });
  [...tints.children].forEach(b => b.setAttribute('aria-pressed', b.dataset.tint === tint));
}
function setupAvatars() {
  if (AV) return;
  AV = createAvatars({ stage, view: () => ({ tx: S.tx, ty: S.ty, scale: S.scale, w: S.w, h: S.h }) });
  if (S.me) { AV.setMe(S.me.username, cursor()); AV.setLook(S.me.username, myLook()); api.presence?.(S.me.username, myLook(), cursor()); }
  renderAvatarBits();
  $('#avatarBtn').onclick = () => { renderAvatarBits(); $('#avShowOthers').checked = AV.enabled; $('#avatarDlg').showModal(); };
  $('#avShowOthers').onchange = e => AV.setEnabled(e.target.checked);
  if (!api.live || location.hostname === '127.0.0.1') window.__av = AV;   // demo or local copy only: lets a preview be inspected
  if (!api.live && new URLSearchParams(location.search).has('bots')) startBots();
}

// Local preview only (demo board, ?bots): a few pretend players paint, walk
// and chat so the avatars can be seen without anyone else online.
function startBots() {
  const bots = [
    ['pine_fan', 'elf:1'], ['snowy', 'snowman:2'], ['rudolph_7', 'reindeer:0'], ['ice_cold', 'penguin:6'],
    ['ginger_snap', 'ginger:4'], ['ho_ho_ho', 'santa:0'], ['frosty_k', 'elf:3'], ['kochi_kid', 'santa:5'],
  ];
  const looks = Object.fromEntries(bots);
  AV.setLooks({ ...looks, ...(S.me ? { [S.me.username]: myLook() } : {}) });
  const lines = ['who is doing the tree?', 'nice!!', '@snowy want help with the hat?', 'brb painting the moon', '2027 lets gooo',
    'someone is griefing the corner', 'vote to protect the snowman', 'this is so fun', 'adding more ornaments', 'gg everyone'];
  const homes = bots.map((_, i) => ({ x: 20 + (i % 4) * 44, y: 30 + Math.floor(i / 4) * 40 }));
  let id = 1e6;
  bots.forEach(([name], i) => {
    const h = homes[i];
    let x = h.x, y = h.y;
    const tick = () => {
      // mostly short hops near home, sometimes a long trip across the board
      if (Math.random() < .08) { x = 4 + Math.floor(Math.random() * (S.w - 8)); y = 4 + Math.floor(Math.random() * (S.h - 8)); }
      else { x = clamp(x + Math.round((Math.random() - .5) * 10), 0, S.w - 1); y = clamp(y + Math.round((Math.random() - .5) * 8), 0, S.h - 1); }
      api.emit('pixel', { x, y, color: Math.floor(Math.random() * 256), username: name });
      if (Math.random() < .12) api.emit('message', { id: id++, username: name, body: lines[Math.floor(Math.random() * lines.length)], created_at: new Date().toISOString() });
      setTimeout(tick, 1500 + Math.random() * 3500);
    };
    setTimeout(tick, 300 + i * 400);
  });
  setTimeout(() => api.emit('online', bots.length + 1), 600);
}

/* ================================================================ sound */

const SOUND_ICON = {
  all: '<path d="M1 5h3l4-4v14l-4-4H1z" fill="currentColor"/><path d="M11 3h1v1h1v8h-1v1h-1z M13 1h2v1h-1v2h1v5h-2z" fill="currentColor" transform="translate(0 1) scale(.9)"/>',
  sfx: '<path d="M1 5h3l4-4v14l-4-4H1z" fill="currentColor"/><path d="M10 5h1v6h-1zM12 3h1v10h-1z" fill="currentColor"/>',
  off: '<path d="M1 5h3l4-4v14l-4-4H1z" fill="currentColor"/><path d="M10 5h1v1h1v1h1V6h1V5h1v1h-1v1h-1v2h1v1h1v1h-1v-1h-1V9h-1v1h-1v1h-1v-1h1V9h1V7h-1V6h-1z" fill="currentColor"/>',
};
function renderSound() {
  const b = $('#soundBtn'), m = soundMode();
  b.querySelector('svg').innerHTML = SOUND_ICON[m];
  b.title = { all: 'Music and sounds (tap for sounds only)', sfx: 'Sounds only (tap for music)', off: 'Muted (tap for sounds)' }[m];
  b.setAttribute('aria-label', b.title);
}
function setupSound() {
  renderSound();
  $('#soundBtn').onclick = () => { toast(cycleSound()); renderSound(); };
  resumeOnGesture();
  // a soft click on every other button
  document.addEventListener('pointerdown', e => {
    const b = e.target.closest('button, .btn, a.icon-btn');
    if (!b || b.disabled || b.closest('.dpad, #palette, #soundBtn, #undoBtn, .say')) return;
    sfx('click');
  });
}

/* ============================================== loading and buffering */
// First load: a full-screen card with the knit band, the spiral tree, a
// candy-cane bar and a few festive lines. Later reloads and dropped
// connections: a small chip with a stepping snowflake over the board.

const LOAD_LINES = ['Untangling the fairy lights...', 'Waking up the reindeer...', 'Counting every pixel...',
  'Warming up the cocoa...', 'Knitting the sweater...', 'Polishing the star on top...'];
function candyCane() {
  const c = document.createElement('canvas'); c.width = 16; c.height = 8;
  const g = c.getContext('2d');
  for (let y = 0; y < 8; y++) for (let x = 0; x < 16; x++) {
    g.fillStyle = ((x + y) % 16) < 8 ? '#E5161B' : '#F8FAFD'; g.fillRect(x, y, 1, 1);
  }
  document.documentElement.style.setProperty('--cane', `url(${c.toDataURL()})`);
}
let loaderT = 0, loaderShowT = 0;
function startLoader() {
  candyCane();
  const el = $('#loader'), line = $('#loaderLine');
  let k = Math.floor(Math.random() * LOAD_LINES.length);
  line.textContent = LOAD_LINES[k];
  loaderT = setInterval(() => { k = (k + 1) % LOAD_LINES.length; line.textContent = LOAD_LINES[k]; }, 1400);
  // the cover is up from the first frame; CSS reveals the card after 250 ms
}
function endLoader() {
  clearInterval(loaderT); clearTimeout(loaderShowT);
  const el = $('#loader');
  el.classList.add('done');
  setTimeout(() => { el.hidden = true; }, 360);
}
function setBuffering(on, text) {
  const b = $('#buffering');
  if (on) $('#bufferText').textContent = text;
  b.hidden = !on;
}

/* ===================================================== New Year wish */
// After your first pixel we ask (once) whether you'd like a New Year wish.
// The browser's own permission prompt only appears after you tap yes.

const PUSH_OK = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const IOS_TAB = /iP(hone|ad|od)/.test(navigator.userAgent) && !navigator.standalone;
let swReg = null;
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').then(r => { swReg = r; }).catch(() => {});

function b64ToBytes(s) {
  const b = atob((s + '='.repeat((4 - s.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(b, ch => ch.charCodeAt(0));
}

function maybeAskPush() {
  if (S.frozen || localStorage.getItem('tpp-push')) return;
  if (PUSH_OK && Notification.permission === 'granted') { subscribePush(true); return; }
  if (PUSH_OK && Notification.permission === 'denied') return;
  if (!PUSH_OK && !IOS_TAB) return;
  if ((S.me?.pixels_placed || 0) < 1) return;
  localStorage.setItem('tpp-push', 'asked');
  const card = $('#pushCard').content.firstElementChild.cloneNode(true);
  if (!PUSH_OK) {
    card.querySelector('.push-text').textContent = 'On iPhone, tap Share then Add to Home Screen, and open the party from there to get a New Year wish with your wallpaper.';
    card.querySelector('[data-yes]').textContent = 'GOT IT';
  }
  const close = () => { card.remove(); };
  card.querySelector('[data-no]').onclick = close;
  card.querySelector('[data-yes]').onclick = () => { close(); if (PUSH_OK) subscribePush(false); };
  $('#toasts').prepend(card);
}

async function subscribePush(quiet) {
  try {
    if (Notification.permission !== 'granted' && await Notification.requestPermission() !== 'granted') {
      if (!quiet) toast('No problem. Notifications are off.');
      return;
    }
    const reg = swReg || await navigator.serviceWorker.ready;
    if (api.live && CONFIG.vapidPublicKey) {
      const sub = await reg.pushManager.getSubscription() ||
        await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(CONFIG.vapidPublicKey) });
      await api.savePush(sub.toJSON());
      localStorage.setItem('tpp-push', 'on');
      if (!quiet) toast("You're on the list. See you at midnight!");
    } else if (!quiet) {
      localStorage.setItem('tpp-push', 'on');
      reg.showNotification('Happy New Year, ' + (S.me?.username || 'painter') + '!', {
        body: 'This is a preview. The real one arrives at midnight with your 4K wallpaper.',
        icon: '../assets/apple-touch-icon.png', tag: 'wish', data: { url: location.href },
      });
      toast("Demo: here's a preview of the wish.");
    }
  } catch (e) { if (!quiet) toast('Could not turn on notifications here.', 'err'); }
}

function showWish() {
  const d = $('#wish');
  if (d.open) return;
  sfx('fanfare');
  const name = S.me?.username;
  const mine = name ? S.owners.filter(o => o === name).length : 0;
  $('#wishTitle').textContent = name ? `HAPPY 2027, ${name.toUpperCase()}!` : 'HAPPY 2027!';
  $('#wishText').textContent = mine
    ? `${mine} of your pixels made the final canvas. Take it home as a 4K wallpaper.`
    : 'The canvas is finished. Take it home as a 4K wallpaper.';
  d.showModal();
}

/* ========================================================= contributors */

async function openPainters() {
  const dlg = $('#painters'), list = $('#paintersList'), q = $('#paintersSearch');
  list.replaceChildren(Object.assign(document.createElement('li'), { className: 'muted', textContent: 'Loading...' }));
  dlg.showModal();
  let all = [];
  try { all = await api.credits(); } catch { list.firstChild.textContent = 'Could not load the list. Try again.'; return; }
  const total = all.reduce((n, [, c]) => n + c, 0);
  $('#paintersCount').textContent = `${all.length.toLocaleString()} people · ${total.toLocaleString()} pixels`;
  const render = () => {
    const f = q.value.trim().toLowerCase();
    const rows = all.map(([u, c], k) => [k + 1, u, c]).filter(([, u]) => !f || u.toLowerCase().includes(f)).slice(0, 500);
    list.replaceChildren(...rows.map(([rank, u, c]) => {
      const li = document.createElement('li');
      if (S.me && u.toLowerCase() === S.me.username.toLowerCase()) li.className = 'me';
      const r = document.createElement('span'); r.className = 'rank'; r.textContent = `#${rank}`;
      const n = document.createElement('span'); n.className = 'name'; n.textContent = u; n.style.color = nameColor(u);
      const px = document.createElement('span'); px.className = 'px-count'; px.textContent = c.toLocaleString();
      li.append(r, n, px);
      return li;
    }));
    if (!rows.length) list.append(Object.assign(document.createElement('li'), { className: 'muted', textContent: f ? 'Nobody by that name yet.' : 'Nobody has painted yet. Be the first!' }));
  };
  q.value = ''; q.oninput = render; render();
}

async function refreshChatAdmin() {
  // re-render once so admin buttons appear after joining
  if (!S.me?.is_admin) return;
  msgs.replaceChildren();
  (await api.messages()).forEach(m => addMessage(m, true));
}

/* ================================================================= tour */

const ALL_STEPS = [
  {
    target: () => $('#stageWrap'), title: 'THE BOARD',
    text: () => TOUCH
      ? "Everyone shares this one canvas in real time: what others paint appears here instantly, and yours appears for them. Drag to look around, pinch to zoom, tap a square to move the cursor."
      : "Everyone shares this one canvas in real time: what others paint appears here instantly, and yours appears for them. Drag to look around, scroll to zoom, click a square to paint it.",
  },
  {
    target: () => $('#padCard'), title: 'THE CONTROLLER', touchOnly: true,
    text: () => 'Arrows move your cursor, corners move diagonally. Hold to speed up. The middle button paints; long-press it to copy a colour.',
  },
  {
    target: () => $('#colorsCard'), title: 'PICK A COLOUR',
    text: () => TOUCH ? 'Top row: your recent colours. The dropper takes a colour from the canvas, the grid opens all 256 8-bit colours.' : 'Top row: your recent colours. The dropper (or I) takes a colour from the canvas, the grid opens all 256 8-bit colours.',
  },
  {
    target: () => $('#voteBtn'), title: 'PROTECT GOOD ART',
    text: () => `Love something on the board? Vote to protect it. When ${S.lockVotes} people vote on the same art, its painted squares lock for ${S.lockMinutes} min. Empty squares stay open. You get ${S.votesPerDay} votes a day.`,
  },
  {
    target: () => $('#youCard'), title: 'YOUR PIXELS',
    text: () => `You hold ${S.bankMax}. Each one comes back after ${S.refill} seconds. Everyone also has a daily limit that shrinks as more people join, so come back every day.`,
  },
  {
    target: () => matchMedia('(min-width: 960px)').matches ? $('#chatSheet') : $('#chatTab'), title: 'SAY HI',
    text: () => 'Everyone here is painting with you. Team up and make something big before 2027.',
  },
  {
    target: () => matchMedia('(min-width: 960px)').matches ? $('#tandemSheet') : $('#tandemTab'), title: 'WHO MADE THIS',
    text: () => 'Tandem: turn your Android phone into a second monitor for Linux. If you like this, a GitHub star helps a lot.',
    last: true,
  },
];
const STEPS = ALL_STEPS.filter(s => !s.touchOnly || TOUCH);
let step = -1;

function startTour() { openSheet(null); step = 0; $('#tour').hidden = false; showStep(); }
function endTour() {
  $('#tour').hidden = true; step = -1;
  try { localStorage.setItem('tpp-tour', '1'); } catch {}
  if (TOUCH && FS_OK && !document.fullscreenElement) fullscreenNudge();
}

function showStep() {
  const s = STEPS[step], el = s.target();
  const r = el.getBoundingClientRect(), pad = 4;
  const hole = $('#tourHole'), pop = $('#tourPop');
  const hx = clamp(r.left - pad, 2, innerWidth - 6), hy = clamp(r.top - pad, 2, innerHeight - 6);
  const hw = Math.min(r.width + pad * 2, innerWidth - hx - 2), hh = Math.min(r.height + pad * 2, innerHeight - hy - 2);
  Object.assign(hole.style, { left: hx + 'px', top: hy + 'px', width: hw + 'px', height: hh + 'px' });
  $('#tourStep').textContent = `${step + 1}/${STEPS.length}`;
  $('#tourTitle').textContent = s.title;
  $('#tourText').textContent = s.text();
  $('#tourNext').textContent = s.last ? "LET'S PAINT" : 'NEXT';
  // place the card below, above, left of, or inside the target, whichever fits
  const pw = pop.offsetWidth, ph = pop.offsetHeight, m = 12;
  let x, y;
  if (hy + hh + m + ph < innerHeight) { y = hy + hh + m; x = hx + hw / 2 - pw / 2; }
  else if (hy - m - ph > 0) { y = hy - m - ph; x = hx + hw / 2 - pw / 2; }
  else if (hx - m - pw > 0) { x = hx - m - pw; y = hy + hh / 2 - ph / 2; }
  else { x = hx + hw / 2 - pw / 2; y = hy + hh / 2 - ph / 2; }
  pop.style.left = clamp(x, m, innerWidth - pw - m) + 'px';
  pop.style.top = clamp(y, m, innerHeight - ph - m) + 'px';
  $('#tourNext').focus({ preventScroll: true });
}
$('#tourNext').onclick = () => { if (STEPS[step].last) endTour(); else { step++; showStep(); } };
$('#tourSkip').onclick = endTour;
$('#helpBtn').onclick = startTour;
addEventListener('resize', () => { if (step >= 0) showStep(); });

function fullscreenNudge() {
  const t = toast('Full screen gives you the most canvas.', 'info', 7000);
  const b = document.createElement('button');
  b.className = 'btn gold small'; b.type = 'button'; b.textContent = 'GO FULL SCREEN';
  b.style.marginTop = '8px'; b.style.display = 'flex';
  b.onclick = () => { enterFullscreen(); dismiss(t); };
  t.append(b);
}

/* ================================================ buy me a chai / coffee */
// Same behaviour as the Tandem site: card options first, UPI folded until asked.
// Phones copy the UPI ID or save the QR (UPI apps refuse upi:// links from pages).
function setupChai() {
  const dialog = $('#chai');
  const onPhone = document.documentElement.classList.contains('is-phone');
  if (onPhone) {
    $$('[data-chai-desk]', dialog).forEach(el => { el.hidden = true; });
    $$('[data-chai-phone]', dialog).forEach(el => { el.hidden = false; });
    $$('.chai-btn').forEach(a => a.setAttribute('aria-label', 'Buy me a chai'));
  }
  const upiButton = $('[data-upi]', dialog), upi = $('#chaiUpi');
  const showUpi = open => { upi.hidden = !open; upiButton.setAttribute('aria-expanded', String(open)); };
  upiButton.addEventListener('click', () => showUpi(true));
  $$('[data-chai]').forEach(a => a.addEventListener('click', e => {
    e.preventDefault(); openSheet(null); showUpi(false); dialog.showModal();
  }));
  $('[data-close]', dialog).addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', e => { if (e.target === dialog) dialog.close(); });
  $$('[data-copy]', dialog).forEach(b => b.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = 'Copied'; }
    catch { b.textContent = 'Press and hold to copy'; }
    setTimeout(() => { b.textContent = 'Copy'; }, 1800);
  }));
}

/* =============================================================== toasts */

function toast(text, kind = 'info', ms = 2800) {
  if (kind === 'err') sfx('error');
  const t = document.createElement('div');
  t.className = 'toast' + (kind === 'err' ? ' err' : '');
  t.textContent = text;
  $('#toasts').append(t);
  while ($('#toasts').children.length > 3) $('#toasts').firstElementChild.remove();
  setTimeout(() => dismiss(t), ms);
  return t;
}
function dismiss(t) {
  if (!t.isConnected) return;
  t.classList.add('out');
  setTimeout(() => t.remove(), 160);
}

function maybePromo(title, force) {
  if (!force && now() - S.lastPromo < 3 * 60 * 1000) return;
  S.lastPromo = now();
  const t = $('#promoToast').content.firstElementChild.cloneNode(true);
  $('.toast-title', t).textContent = title;
  $$('canvas.sprite', t).forEach(paintSprite);
  fillStars(t);
  $('.toast-x', t).onclick = () => dismiss(t);
  $$('[data-chai]', t).forEach(a => a.addEventListener('click', e => { e.preventDefault(); dismiss(t); $('#chai').showModal(); }));
  $('#toasts').append(t);
  setTimeout(() => dismiss(t), 10000);
}

/* ================================================================ stars */

let stars = null;
async function loadStars() {
  try {
    const cached = JSON.parse(sessionStorage.getItem('tpp-stars') || 'null');
    if (cached && now() - cached.at < 10 * 60 * 1000) stars = cached.n;
    else {
      const r = await fetch(`https://api.github.com/repos/${CONFIG.repo}`);
      if (!r.ok) return;
      stars = (await r.json()).stargazers_count;
      sessionStorage.setItem('tpp-stars', JSON.stringify({ n: stars, at: now() }));
    }
    fillStars(document);
  } catch {}
}
function fillStars(root) {
  if (stars == null) return;
  $$('[data-stars]', root).forEach(el => { el.textContent = stars.toLocaleString(); el.hidden = false; });
}

/* ============================================================ wallpaper */
// 96 x 54 cells at 40 px = 3840 x 2160, a 4K 16:9 wallpaper, with a small Tandem tag.
async function downloadWallpaper() {
  const cell = Math.max(1, Math.floor(3840 / S.w));
  const c = document.createElement('canvas');
  c.width = S.w * cell; c.height = S.h * cell;
  const ctx = c.getContext('2d');
  ctx.fillStyle = EMPTY_A; ctx.fillRect(0, 0, c.width, c.height);
  for (let y = 0; y < S.h; y++) for (let x = 0; x < S.w; x++) {
    const v = S.cells[y * S.w + x];
    if (v >= 0) { ctx.fillStyle = PALETTE[v][0]; ctx.fillRect(x * cell, y * cell, cell, cell); }
  }
  try { await document.fonts.load('20px "Press Start 2P"'); } catch {}
  const credits = await api.credits().catch(() => []);
  const people = credits.length;
  const tag = people > 1 ? `TANDEM PIXEL PARTY 2027 · PAINTED BY ${people} PEOPLE` : 'TANDEM PIXEL PARTY 2027';
  const fs = Math.round(cell * .5);
  ctx.font = `${fs}px "Press Start 2P"`;
  const tw = Math.ceil(ctx.measureText(tag).width), pad = Math.round(fs * .8);
  const bx = c.width - tw - pad * 3, by = c.height - fs - pad * 3;
  ctx.fillStyle = '#000'; ctx.fillRect(bx, by, tw + pad * 2, fs + pad * 2);
  ctx.fillStyle = '#F5B800'; ctx.textBaseline = 'top'; ctx.fillText(tag, bx + pad, by + pad + 1);
  const png = await new Promise(res => c.toBlob(res, 'image/png'));
  const blob = await withPngText(png, {
    'Title': 'Tandem Pixel Party 2027',
    'Author': credits.map(([u]) => u).join(', ') || 'Tandem Pixel Party',
    'Description': `A ${S.w}x${S.h} canvas painted live by ${people} people over the 2026 holidays. `
      + 'Made with Tandem: use your Android phone as a second monitor on Linux.',
    'Source': `https://github.com/${CONFIG.repo}`,
    'Creation Time': new Date().toUTCString(),
    'Comment': 'Credits (pixels placed): ' + credits.map(([u, n]) => `${u} ${n}`).join(', '),
  });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'tandem-pixel-party-4k.png';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  const mine = S.me ? S.owners.filter(o => o === S.me.username).length : 0;
  maybePromo(mine ? `${mine} OF YOUR PIXELS ARE IN IT` : 'WALLPAPER SAVED', true);
}

// Adds tEXt chunks (PNG's own metadata) right after the IHDR header. Image
// viewers, exiftool and most editors show them; usernames are plain ASCII.
async function withPngText(blob, fields) {
  const src = new Uint8Array(await blob.arrayBuffer());
  const ihdrEnd = 8 + 4 + 4 + 13 + 4;
  const enc = s => Uint8Array.from([...s].map(ch => { const k = ch.charCodeAt(0); return k < 256 ? k : 63; }));
  const chunks = Object.entries(fields).map(([k, v]) => {
    const data = new Uint8Array([...enc(k), 0, ...enc(v)]);
    const out = new Uint8Array(12 + data.length), dv = new DataView(out.buffer);
    dv.setUint32(0, data.length);
    out.set(enc('tEXt'), 4); out.set(data, 8);
    dv.setUint32(8 + data.length, crc32(out.subarray(4, 8 + data.length)));
    return out;
  });
  return new Blob([src.subarray(0, ihdrEnd), ...chunks, src.subarray(ihdrEnd)], { type: 'image/png' });
}

let CRC_TABLE;
function crc32(bytes) {
  CRC_TABLE ||= Array.from({ length: 256 }, (_, n) => {
    let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; return c >>> 0;
  });
  let c = 0xFFFFFFFF;
  for (const b of bytes) c = CRC_TABLE[(c ^ b) & 0xFF] ^ (c >>> 8);
  return (c ^ 0xFFFFFFFF) >>> 0;
}
$('#wallBtn').onclick = downloadWallpaper;
$('#frozenWall').onclick = downloadWallpaper;

/* ============================================================ countdown */

function tickClock() {
  const ms = NEW_YEAR - now();
  const cd = $('#countdown');
  if (ms <= 0) cd.textContent = 'HAPPY 2027!';
  else {
    const s = Math.floor(ms / 1000), d = Math.floor(s / 86400);
    const p = n => String(n).padStart(2, '0');
    // seconds sit in their own span so narrow phones can hide them
    cd.innerHTML = `${d}D ${p(Math.floor(s / 3600) % 24)}:${p(Math.floor(s / 60) % 60)}<span class="sec">:${p(s % 60)}</span>`;
  }
  const frozen = now() >= S.frozenAt;
  if (frozen !== S.frozen) {
    const wasLive = S.frozen === false && S.ready;
    S.frozen = frozen; $('#frozen').hidden = !frozen;
    // the page was open at midnight, or this is your first visit since
    if (frozen && S.ready && (wasLive || !localStorage.getItem('tpp-wished'))) {
      localStorage.setItem('tpp-wished', '1'); showWish();
    }
  }
}

/* ================================================================= boot */

async function boot() {
  knitBand();
  startLoader();
  $$('canvas.sprite').forEach(paintSprite);
  startSky();
  buildPalette();
  setupChai();
  setupPad();
  setupCaptcha();
  setupSound();
  S.undo = []; renderUndo(); setInterval(renderUndo, 5000);
  // close the wish first, so the "wallpaper saved" card isn't stuck behind it
  $('#wishWall').onclick = () => { $('#wish').close(); downloadWallpaper(); };
  $('#wish [data-painters]').addEventListener('click', () => $('#wish').close());
  $('#wishClose').onclick = () => $('#wish').close();
  $('#wish').addEventListener('click', e => { if (e.target.id === 'wish') e.target.close(); });
  $$('[data-painters]').forEach(b => b.onclick = () => { openSheet(null); openPainters(); });
  $('#paintersClose').onclick = () => $('#painters').close();
  $('#painters').addEventListener('click', e => { if (e.target.id === 'painters') e.target.close(); });
  try { const c = localStorage.getItem('tpp-color'); if (c !== null && +c >= 0 && +c < 256) pickColor(+c); } catch {}
  matchMedia('(max-width: 959px)').addEventListener('change', buildPalette);
  $('#pickerClose').onclick = () => $('#picker').close();
  $('#picker').addEventListener('click', e => { if (e.target.id === 'picker') e.target.close(); });
  renderBank();
  tickClock();
  setInterval(() => { tickClock(); tickBank(); renderBank(); }, 250);
  loadStars();

  const configured = CONFIG.supabaseUrl && CONFIG.supabaseAnonKey;
  try { api = configured ? await liveBackend() : demoBackend(); }
  catch (e) { console.error(e); api = demoBackend(); toast('Could not reach the server. Showing a local demo.', 'err', 6000); }
  $('#demoRibbon').hidden = api.live;

  api.on('pixel', p => {
    if (!S.ready) S.queue.push(p);
    else if (p.x >= S.w || p.y >= S.h) reloadSoon();      // the board just grew
    else { setCell(p.x, p.y, p.color, p.username); if (p.color >= 0) AV?.remote(p.username, p.x, p.y, PALETTE[p.color]?.[0]); }
    drawReticle();
  });
  api.on('message', m => { addMessage(m); AV?.say(m.username, m.body); });
  api.on('looks', map => AV?.setLooks({ ...map, ...(S.me ? { [S.me.username]: myLook() } : {}) }));
  api.on('people', list => AV?.present(list));
  api.on('walk', m => { if (S.me && m.n === S.me.username) return; AV?.walk(m.n, m.x, m.y, m.l); });
  let newerShown = false;
  api.on('newer', () => {
    if (newerShown) return; newerShown = true;
    const t = toast('A newer version of the party is out. Tap here to reload.', 'info', 60000);
    t.style.cursor = 'pointer'; t.onclick = () => location.reload();
  });
  api.on('online', n => { onlineNow = n; });
  api.on('remove', id => msgs.querySelector(`[data-id="${id}"]`)?.remove());
  api.on('online', n => { $$('[data-online]').forEach(el => { el.textContent = Math.max(1, n); }); });
  api.on('resync', () => reloadSoon());
  let wasDown = false;
  api.on('status', ok => {
    setBuffering(!ok, 'RECONNECTING');
    if (!ok) { wasDown = true; return; }
    if (wasDown) {                 // catch up on chat sent while we were away
      wasDown = false;
      api.messages().then(list => list.forEach(m => addMessage(m, true))).catch(() => {});
    }
    if (S.me) { spotSent = ''; spotSentAt = 0; shareSpot(); }   // tell everyone where we are again
  });
  api.on('vote', v => { S.votes.push({ x0: v.x0, y0: v.y0, x1: v.x1, y1: v.y1, voter: v.voter, t: Date.parse(v.created_at) }); computeHeat(); drawReticle(); });
  api.on('lock', l => { S.locks.set(l.y * S.w + l.x, { lockedAt: Date.parse(l.locked_at), until: Date.parse(l.until) }); computeHeat(); drawReticle(); });
  $('#voteBtn').onclick = () => setVoteMode(!S.voteMode);
  setupCard();
  setInterval(() => { computeHeat(); drawReticle(); }, 20000); // locks run out, old votes age away

  await reloadBoard();
  initialView();
  if (TOUCH) { cursor(); drawReticle(); }
  (await api.messages().catch(() => [])).forEach(m => addMessage(m, true));

  const me = await api.me().catch(() => null);
  if (new URLSearchParams(location.search).has('wish')) {
    if (me) syncMe(me);
    history.replaceState(null, '', location.pathname);
    showWish();
  }
  if (me) {
    syncMe(me); refreshChatAdmin();
    if (!localStorage.getItem('tpp-tour')) startTour();
    else if (TOUCH && FS_OK) fullscreenNudge();
  } else if (!$('#wish').open) openJoin();

  let hiddenAt = 0;
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { hiddenAt = now(); return; }
    const away = hiddenAt ? now() - hiddenAt : 0;
    api.wake?.(away);
    if (away > 30000) reloadBoard();
    api.me().then(syncMe).catch(() => {});
  });
}

let reloadT = 0;
function reloadSoon() { clearTimeout(reloadT); reloadT = setTimeout(reloadBoard, 400 + Math.random() * 2000); } // spread the load

async function reloadBoard() {
  const oldW = S.w, oldH = S.h, first = !S.loadedOnce;
  if (!first) setBuffering(true, 'REFRESHING');
  S.ready = false; S.queue = [];
  try { loadBoard(await api.board()); }
  catch (e) {
    if (first) $('#loaderLine').textContent = 'The North Pole is busy. Trying again...';
    else setBuffering(true, 'RECONNECTING');
    setTimeout(reloadBoard, 4000); return;
  }
  S.ready = true;
  setupAvatars();
  setBuffering(false);
  if (first) { S.loadedOnce = true; endLoader(); }
  S.queue.forEach(p => setCell(p.x, p.y, p.color, p.username));
  S.queue = [];
  if (oldW && (S.w !== oldW || S.h !== oldH)) {
    centerOn(S.w / 2, S.h / 2, fitScale());
    toast(`The board just grew to ${S.w} × ${S.h}. More room to paint!`, '', 6000);
  }
  applyView();
}

boot();
