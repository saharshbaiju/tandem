// Little pixel avatars that walk around the board.
//
// Everyone is drawn by every visitor's own browser: an avatar walks to each
// square its player paints (from the pixel updates that already arrive), so
// showing people costs no extra realtime messages. Your own avatar follows
// your cursor: one square per arrow press, or a walk to the square you click.
// Walks find a path around other avatars; very long trips vanish in a puff
// and reappear at the destination. Chat pops up as a bubble over the speaker.

// 7 x 9 sprites. o = outfit colour (the tint you pick), w white, s skin,
// e eye, k black, g gold, d boots, a antler, t gingerbread brown, n orange,
// R red nose. The last row is the feet; it alternates while walking.
const PRESETS = {
  elf:      { name: 'Elf',      rows: ['....w..', '...oo..', '..ooo..', '.sssss.', '.seses.', '.sssss.', '.ooooo.', '.kkgkk.'], feet: ['.d...d.', '..d.d..'] },
  santa:    { name: 'Santa',    rows: ['....w..', '...oo..', '.wwwww.', '.seses.', '.wwwww.', '.owwwo.', '.ooooo.', '.kkgkk.'], feet: ['.k...k.', '..k.k..'] },
  snowman:  { name: 'Snowman',  rows: ['..kkk..', '..kkk..', '.kkkkk.', '.wewew.', '.wwnww.', '.ooooo.', '.wwkww.', '.wwwww.'], feet: ['.wwwww.', '..www..'] },
  reindeer: { name: 'Reindeer', rows: ['.a...a.', '.aa.aa.', '..ttt..', '.tetet.', '..tRt..', '.ooooo.', '.ttttt.', '.ttttt.'], feet: ['.d...d.', '..d.d..'] },
  penguin:  { name: 'Penguin',  rows: ['..kkk..', '.kkkkk.', '.kwkwk.', '.kwnwk.', '.ooooo.', 'kwwwwwk', 'kwwwwwk', '.kwwwk.'], feet: ['.n...n.', '..n.n..'] },
  ginger:   { name: 'Gingerbread', rows: ['..ttt..', '.ttttt.', '.tetet.', '.twwwt.', 'tttottt', '..tgt..', '.ttgtt.', '.tt.tt.'], feet: ['.t...t.', '..t.t..'] },
};
const TINTS = ['#E5161B', '#1F8A4C', '#1E5EFF', '#9B5CFF', '#F5B800', '#FF8FA3', '#5FD3F3'];
const FIXED = { w: '#F8FAFD', s: '#FFC9A0', e: '#111111', k: '#111111', g: '#F5B800', d: '#3A2A1A', a: '#C8A060', t: '#9A5A2C', n: '#FF7A1A', R: '#E5161B' };
const PRESET_IDS = Object.keys(PRESETS);

const hash = s => { let h = 0; for (const c of s.toLowerCase()) h = (h * 31 + c.charCodeAt(0)) | 0; return Math.abs(h); };
export function defaultLook(name) { const h = hash(name || 'x'); return `${PRESET_IDS[h % PRESET_IDS.length]}:${(h >> 3) % TINTS.length}`; }
function parseLook(look, name) {
  const [p, t] = String(look || '').split(':');
  if (PRESETS[p] && TINTS[+t]) return { preset: p, tint: +t };
  return parseLook(defaultLook(name));
}
export const AVATAR_PRESETS = PRESET_IDS.map(id => ({ id, name: PRESETS[id].name }));
export const AVATAR_TINTS = TINTS;

// Sprites are cached as small canvases with a 1-pixel dark outline, so they
// read on any colour of the board. frame 0/1 = feet, blink = eyes shut.
const spriteCache = new Map();
function sprite(look, frame, blink) {
  const key = `${look.preset}:${look.tint}:${frame}:${blink ? 1 : 0}`;
  if (spriteCache.has(key)) return spriteCache.get(key);
  const P = PRESETS[look.preset];
  const rows = [...P.rows, P.feet[frame]];
  const W = 9, H = rows.length + 2;
  const c = document.createElement('canvas'); c.width = W; c.height = H;
  const g = c.getContext('2d');
  const col = ch => ch === 'o' ? TINTS[look.tint] : ch === 'e' && blink ? null : FIXED[ch];
  const filled = (x, y) => y >= 0 && y < rows.length && x >= 0 && x < 7 && rows[y][x] !== '.';
  // outline first
  g.fillStyle = 'rgba(0,0,0,.85)';
  for (let y = -1; y <= rows.length; y++) for (let x = -1; x <= 7; x++) {
    if (filled(x, y)) continue;
    if (filled(x - 1, y) || filled(x + 1, y) || filled(x, y - 1) || filled(x, y + 1)) g.fillRect(x + 1, y + 1, 1, 1);
  }
  rows.forEach((r, y) => [...r].forEach((ch, x) => {
    if (ch === '.') return;
    const fc = col(ch) || (look.preset === 'snowman' ? FIXED.w : look.preset === 'reindeer' || look.preset === 'ginger' ? FIXED.t : FIXED.s);
    g.fillStyle = fc; g.fillRect(x + 1, y + 1, 1, 1);
  }));
  spriteCache.set(key, c);
  return c;
}

// The sprite itself, one canvas pixel per art pixel (for the share card,
// which scales it up in whole pixels).
export function avatarSprite(look) { return sprite(parseLook(look), 0, false); }

// For the avatar picker: draw a look into a canvas, px css pixels per art pixel.
export function drawAvatarPreview(canvas, look, px = 4) {
  const DPR = Math.max(1, Math.min(3, devicePixelRatio || 1));
  const s = sprite(parseLook(look), 0, false);
  canvas.width = s.width * px * DPR; canvas.height = s.height * px * DPR;
  canvas.style.width = s.width * px + 'px'; canvas.style.height = s.height * px + 'px';
  const g = canvas.getContext('2d'); g.imageSmoothingEnabled = false;
  g.drawImage(s, 0, 0, canvas.width, canvas.height);
}

/* ------------------------------------------------------------ pathfinding */
// A* on the board grid, 8 directions, other avatars block their squares.
// Searches a box around the trip so it stays cheap.
function findPath(sx, sy, tx, ty, blocked, W, H) {
  if (sx === tx && sy === ty) return [];
  const M = 6;
  const x0 = Math.max(0, Math.min(sx, tx) - M), x1 = Math.min(W - 1, Math.max(sx, tx) + M);
  const y0 = Math.max(0, Math.min(sy, ty) - M), y1 = Math.min(H - 1, Math.max(sy, ty) + M);
  const bw = x1 - x0 + 1, bh = y1 - y0 + 1, N = bw * bh;
  const id = (x, y) => (y - y0) * bw + (x - x0);
  const g = new Float32Array(N).fill(Infinity), from = new Int32Array(N).fill(-1), closed = new Uint8Array(N);
  const isBlocked = (x, y) => blocked.has(y * W + x) && !(x === tx && y === ty);
  const h = (x, y) => { const dx = Math.abs(x - tx), dy = Math.abs(y - ty); return dx + dy - .586 * Math.min(dx, dy); };
  const heap = [];   // [f, x, y]
  const push = n => { heap.push(n); let i = heap.length - 1; while (i) { const p = (i - 1) >> 1; if (heap[p][0] <= heap[i][0]) break; [heap[p], heap[i]] = [heap[i], heap[p]]; i = p; } };
  const pop = () => { const top = heap[0], last = heap.pop(); if (heap.length) { heap[0] = last; let i = 0; for (;;) { const l = 2 * i + 1, r = l + 1; let m = i; if (l < heap.length && heap[l][0] < heap[m][0]) m = l; if (r < heap.length && heap[r][0] < heap[m][0]) m = r; if (m === i) break; [heap[m], heap[i]] = [heap[i], heap[m]]; i = m; } } return top; };
  g[id(sx, sy)] = 0; push([h(sx, sy), sx, sy]);
  while (heap.length) {
    const [, x, y] = pop(), i = id(x, y);
    if (closed[i]) continue;
    closed[i] = 1;
    if (x === tx && y === ty) {
      const path = []; let k = i;
      while (k !== id(sx, sy)) { path.push([k % bw + x0, Math.floor(k / bw) + y0]); k = from[k]; }
      return path.reverse();
    }
    for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
      if (!dx && !dy) continue;
      const nx = x + dx, ny = y + dy;
      if (nx < x0 || nx > x1 || ny < y0 || ny > y1 || isBlocked(nx, ny)) continue;
      if (dx && dy && (isBlocked(x + dx, y) || isBlocked(x, y + dy))) continue;   // no squeezing past corners
      const j = id(nx, ny), ng = g[i] + (dx && dy ? 1.414 : 1);
      if (ng < g[j]) { g[j] = ng; from[j] = i; push([ng + h(nx, ny), nx, ny]); }
    }
  }
  return null;
}

/* ----------------------------------------------------------------- world */

export function createAvatars({ stage, view, onDraw }) {
  const DPR = Math.max(1, Math.min(3, devicePixelRatio || 1));
  const cv = document.createElement('canvas');
  cv.className = 'avatars'; cv.setAttribute('aria-hidden', 'true');
  stage.querySelector('#reticle')?.after(cv);
  const ctx = cv.getContext('2d');

  const people = new Map();       // name -> avatar
  const looks = new Map();        // name -> look string (from "who's online")
  const puffs = [];
  let myName = null, enabled = localStorage.getItem('tpp-avatars') !== 'off', lastT = performance.now();
  const MAX_OTHERS = 40, WALK_MAX = 36, IDLE_GONE = 90e3;

  function avatar(name) {
    let a = people.get(name);
    if (!a) {
      a = { name, x: 0, y: 0, fx: 0, fy: 0, path: [], target: null, face: 1, walked: 0, active: performance.now(),
            seen: false, bubble: null, wait: 0, blinkAt: performance.now() + 1500 + Math.random() * 3000, alpha: 1 };
      people.set(name, a);
    }
    return a;
  }
  const lookOf = name => parseLook(looks.get(name) || (name === myName ? localStorage.getItem('tpp-look') : null), name);

  // squares other avatars stand on or are heading to
  function blockedFor(me) {
    const { w } = view(), set = new Set();
    for (const a of people.values()) {
      if (a === me || !a.seen) continue;
      set.add(Math.round(a.fy) * w + Math.round(a.fx));
      if (a.target) set.add(a.target[1] * w + a.target[0]);
    }
    return set;
  }
  // nearest free square to (x, y)
  function freeNear(x, y, blocked) {
    const { w, h } = view();
    if (!blocked.has(y * w + x)) return [x, y];
    for (let r = 1; r <= 3; r++) for (let dy = -r; dy <= r; dy++) for (let dx = -r; dx <= r; dx++) {
      if (Math.max(Math.abs(dx), Math.abs(dy)) !== r) continue;
      const nx = x + dx, ny = y + dy;
      if (nx >= 0 && ny >= 0 && nx < w && ny < h && !blocked.has(ny * w + nx)) return [nx, ny];
    }
    return [x, y];
  }
  function puff(x, y, color) {
    for (let i = 0; i < 8; i++) puffs.push({ x: x + .5, y: y + .5, a: i / 8 * Math.PI * 2, t0: performance.now(), color });
  }
  function teleport(a, x, y) {
    if (a.seen) puff(a.fx, a.fy, '#F8FAFD');
    a.fx = a.x = x; a.fy = a.y = y; a.path = []; a.target = null; a.seen = true;
    puff(x, y, '#F5B800');
  }
  function goTo(a, tx, ty) {
    const { w, h } = view();
    a.active = performance.now(); a.alpha = 1;
    const blocked = blockedFor(a);
    [tx, ty] = freeNear(tx, ty, blocked);
    if (!a.seen) return teleport(a, tx, ty);
    const sx = Math.round(a.fx), sy = Math.round(a.fy);
    if (Math.max(Math.abs(tx - sx), Math.abs(ty - sy)) > WALK_MAX) return teleport(a, tx, ty);
    const path = findPath(sx, sy, tx, ty, blocked, w, h);
    if (!path) return teleport(a, tx, ty);
    a.path = path; a.target = [tx, ty]; a.wait = 0;
  }

  // Others: walk to each square they paint
  function remote(name, x, y, color) {
    if (!name || name === myName) return;
    const a = avatar(name);
    goTo(a, x, y);
    paint(a, x, y, color);
    if (people.size > MAX_OTHERS + 1) {
      const oldest = [...people.values()].filter(a => a.name !== myName).sort((a, b) => a.active - b.active)[0];
      if (oldest) { puff(oldest.fx, oldest.fy, '#F8FAFD'); people.delete(oldest.name); }
    }
  }
  // You: one step per arrow press, or a walk to the clicked square
  function mine(x, y) {
    if (!myName) return;
    const a = avatar(myName);
    if (a.target ? a.target[0] === x && a.target[1] === y : a.seen && Math.round(a.fx) === x && Math.round(a.fy) === y) return;
    goTo(a, x, y);
  }
  function setMe(name, at) {
    if (myName && myName !== name) people.delete(myName);
    myName = name;
    if (name && at) { const a = avatar(name); if (!a.seen) teleport(a, at.x, at.y); }
  }
  // the brush swing: starts now, or when they arrive if they're walking
  const PAINT_MS = 480;
  function paint(a, x, y, color) {
    a.paint = { x, y, color: color || '#F5B800', t: a.path.length ? 0 : performance.now() };
  }
  function painted(x, y, color) {
    if (!myName) return;
    const a = avatar(myName);
    paint(a, x, y, color);
  }

  // Everyone in "who's online": show them where they last stood, even if
  // they haven't painted yet; people who left fade out.
  function present(list) {
    const here = new Set();
    for (const p of list || []) {
      if (!p.name || p.name === myName) continue;
      here.add(p.name);
      if (p.look) looks.set(p.name, p.look);
      const a = avatar(p.name);
      a.present = true;
      if (p.x == null) continue;
      if (!a.seen) { teleport(a, p.x, p.y); a.active = performance.now(); }
      else if (performance.now() - a.active > 8000 && !a.path.length && (Math.round(a.fx) !== p.x || Math.round(a.fy) !== p.y)) goTo(a, p.x, p.y);
    }
    for (const a of people.values()) if (a.name !== myName && a.present && !here.has(a.name)) { a.present = false; a.active = performance.now() - IDLE_GONE + 1500; }
  }

  // Someone's live move (walk channel): walk there, appear if new.
  function walk(name, x, y, look) {
    if (!name || name === myName || x == null || y == null) return;
    if (look) looks.set(name, look);
    const a = avatar(name);
    a.present = true; a.active = performance.now();
    goTo(a, x, y);
  }

  function say(name, text) {
    const a = people.get(name);
    if (!a || !a.seen) return;
    a.bubble = { text, until: performance.now() + Math.min(9000, 3500 + text.length * 60) };
    a.active = performance.now(); a.alpha = 1;
  }

  /* ---------------------------------------------------------- animation */
  function step(dt) {
    const t = performance.now();
    for (const a of people.values()) {
      if (a.path.length) {
        const [nx, ny] = a.path[0];
        // someone stepped into our next square: wait a moment, then go around
        const blocked = blockedFor(a);
        if (blocked.has(ny * view().w + nx) && !(a.target && nx === a.target[0] && ny === a.target[1])) {
          a.wait += dt;
          if (a.wait > 2500) teleport(a, a.target[0], a.target[1]);
          else if (a.wait > 350 && t > (a.replanAt || 0)) {
            const tg = a.target, waited = a.wait;
            a.replanAt = t + 400; a.path = []; a.target = null; goTo(a, tg[0], tg[1]); a.wait = waited;
          }
          continue;
        }
        a.wait = 0;
        const speed = (a.name === myName ? 16 : 9) * dt / 1000;
        const dx = nx - a.fx, dy = ny - a.fy, d = Math.hypot(dx, dy);
        if (dx) a.face = Math.sign(dx);
        if (d <= speed) {
          a.fx = nx; a.fy = ny; a.path.shift();
          if (!a.path.length) { a.target = null; if (a.paint && !a.paint.t) a.paint.t = performance.now(); }
        }
        else { a.fx += dx / d * speed; a.fy += dy / d * speed; }
        a.walked += speed;
      }
      if (a.name !== myName && !a.present && t - a.active > IDLE_GONE) {
        a.alpha -= dt / 1000;
        if (a.alpha <= 0) people.delete(a.name);
      }
      if (t > a.blinkAt + 140) a.blinkAt = t + 2000 + Math.random() * 4000;
    }
    for (let i = puffs.length - 1; i >= 0; i--) if (t - puffs[i].t0 > 420) puffs.splice(i, 1);
  }

  function wrap(text, max) {
    const words = text.split(/\s+/), lines = [''];
    for (const w of words) {
      const cur = lines[lines.length - 1];
      if ((cur + ' ' + w).trim().length <= max) lines[lines.length - 1] = (cur + ' ' + w).trim();
      else if (lines.length < 2) lines.push(w.slice(0, max));
      else { lines[1] = (lines[1].slice(0, max - 1)) + '…'; break; }
    }
    return lines;
  }

  function draw() {
    const W = stage.clientWidth, H = stage.clientHeight;
    if (cv.width !== W * DPR || cv.height !== H * DPR) { cv.width = W * DPR; cv.height = H * DPR; cv.style.width = W + 'px'; cv.style.height = H + 'px'; }
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, cv.width, cv.height);
    if (!enabled && !myName) return;
    const { tx, ty, scale } = view();
    const t = performance.now();
    ctx.imageSmoothingEnabled = false;
    const p = Math.max(1, Math.min(3, Math.round(scale / 6)));       // css px per art pixel: small
    const list = [...people.values()].filter(a => a.seen && (enabled || a.name === myName)).sort((a, b) => a.fy - b.fy);
    const showAllTags = scale >= 9;
    for (const a of list) {
      const look = lookOf(a.name);
      // stand just beside the square (bottom-right), like an artist next to
      // their pixel, so the square itself stays visible
      const cx = tx + (a.fx + 1) * scale + 2, feet = ty + (a.fy + 1) * scale + Math.min(6, scale * .35);
      if (cx < -40 || cx > W + 40 || feet < -40 || feet > H + 60) continue;
      ctx.globalAlpha = Math.max(0, Math.min(1, a.alpha));
      if (scale < 2.5) {     // zoomed far out: just a dot
        ctx.fillStyle = TINTS[look.tint];
        ctx.fillRect(Math.round((cx - 2) * DPR), Math.round((feet - 4) * DPR), 4 * DPR, 4 * DPR);
        continue;
      }
      const moving = a.path.length > 0;
      const frame = moving ? Math.floor(a.walked * 3) % 2 : 0;
      const blink = !moving && t > a.blinkAt && t < a.blinkAt + 140;
      const s = sprite(look, frame, blink);
      const sw = s.width * p, sh = s.height * p;
      // painting: face the square, crouch, hop, swing the brush
      const pk = a.paint && a.paint.t ? (t - a.paint.t) / PAINT_MS : -1;
      if (pk >= 1) a.paint = null;
      const painting = pk >= 0 && pk < 1;
      const face = painting ? -1 : a.face;
      const bob = painting ? (pk < .25 ? p : pk < .55 ? -2 * p : 0) : moving && frame ? -p : 0;
      const x = Math.round((cx - sw / 2) * DPR), y = Math.round((feet - sh + bob) * DPR);
      ctx.save();
      if (face < 0) { ctx.translate(x + sw * DPR, y); ctx.scale(-1, 1); ctx.drawImage(s, 0, 0, sw * DPR, sh * DPR); }
      else ctx.drawImage(s, x, y, sw * DPR, sh * DPR);
      ctx.restore();
      if (painting) {
        // a little brush in the left hand: raised, then a swing down onto the square
        const up = pk < .45;
        const hx = x - p * DPR, hy = y + Math.round(sh * .45 * DPR);
        const q = p * DPR;
        ctx.fillStyle = '#8B4A20';                                    // handle
        if (up) { ctx.fillRect(hx, hy - q, q, q); ctx.fillRect(hx - q, hy - 2 * q, q, q); }
        else { ctx.fillRect(hx, hy + q, q, q); ctx.fillRect(hx - q, hy + 2 * q, q, q); }
        ctx.fillStyle = '#000';                                       // bristles, in the paint colour
        const bx = hx - 3 * q, by = up ? hy - 4 * q : hy + 3 * q;
        ctx.fillRect(bx - DPR, by - DPR, 2 * q + 2 * DPR, 2 * q + 2 * DPR);
        ctx.fillStyle = a.paint.color; ctx.fillRect(bx, by, 2 * q, 2 * q);
        // sparkles off the square as the brush lands
        if (pk > .45) {
          const k2 = (pk - .45) / .55, r = (scale * .5 + 3) + k2 * Math.max(6, scale * .6);
          const sx = tx + (a.paint.x + .5) * scale, sy = ty + (a.paint.y + .5) * scale;
          ctx.globalAlpha = Math.max(0, Math.min(1, a.alpha)) * (1 - k2);
          for (let i = 0; i < 6; i++) {
            const ang = i / 6 * Math.PI * 2 + .4;
            const px2 = Math.round((sx + Math.cos(ang) * r) * DPR), py2 = Math.round((sy + Math.sin(ang) * r) * DPR);
            ctx.fillStyle = '#000'; ctx.fillRect(px2 - DPR, py2 - DPR, 4 * DPR, 4 * DPR);
            ctx.fillStyle = i % 2 ? '#F8FAFD' : a.paint.color; ctx.fillRect(px2, py2, 2 * DPR, 2 * DPR);
          }
          ctx.globalAlpha = Math.max(0, Math.min(1, a.alpha));
        }
      }
      // name tag
      const recent = t - a.active < 6000;
      let top = feet - sh - 3;
      if (showAllTags || recent || a.name === myName || a.bubble) {
        ctx.font = `600 ${9 * DPR}px "Geist Mono", ui-monospace, monospace`;
        const tw = ctx.measureText(a.name).width;
        const bx = Math.round(cx * DPR - tw / 2 - 3 * DPR), by = Math.round((top - 11) * DPR);
        ctx.fillStyle = 'rgba(0,0,0,.78)'; ctx.fillRect(bx, by, tw + 6 * DPR, 11 * DPR);
        ctx.fillStyle = a.name === myName ? '#F5B800' : TINTS[look.tint] === '#1E5EFF' ? '#7FA4FF' : TINTS[look.tint];
        ctx.textBaseline = 'middle'; ctx.fillText(a.name, bx + 3 * DPR, by + 5.5 * DPR + 1);
        top -= 13;
      }
      // chat bubble
      if (a.bubble) {
        if (t > a.bubble.until) a.bubble = null;
        else {
          ctx.font = `500 ${10 * DPR}px "Geist Mono", ui-monospace, monospace`;
          const lines = wrap(a.bubble.text, 22);
          const lw = Math.max(...lines.map(l => ctx.measureText(l).width));
          const pad = 5 * DPR, lh = 12 * DPR;
          const bw = lw + pad * 2, bh = lines.length * lh + pad * 2 - 2 * DPR;
          let bx = Math.round(cx * DPR - bw / 2); bx = Math.max(2 * DPR, Math.min(cv.width - bw - 2 * DPR, bx));
          const by = Math.round((top - 6) * DPR - bh);
          ctx.fillStyle = '#000'; ctx.fillRect(bx - DPR, by - DPR, bw + 2 * DPR, bh + 2 * DPR);
          ctx.fillStyle = '#F8FAFD'; ctx.fillRect(bx, by, bw, bh);
          // pixel tail
          const tx0 = Math.round(cx * DPR);
          ctx.fillRect(tx0 - 3 * DPR, by + bh, 6 * DPR, 2 * DPR); ctx.fillRect(tx0 - DPR, by + bh + 2 * DPR, 2 * DPR, 2 * DPR);
          ctx.fillStyle = '#000'; ctx.textBaseline = 'top';
          lines.forEach((l, i) => ctx.fillText(l, bx + pad, by + pad + i * lh));
        }
      }
    }
    ctx.globalAlpha = 1;
    // puffs of snow when someone vanishes or appears
    for (const f of puffs) {
      const k = (t - f.t0) / 420, r = (3 + k * 10);
      const x = tx + f.x * scale + Math.cos(f.a) * r * Math.max(1, scale / 8), y = ty + f.y * scale + Math.sin(f.a) * r * Math.max(1, scale / 8);
      ctx.globalAlpha = 1 - k; ctx.fillStyle = f.color;
      ctx.fillRect(Math.round(x * DPR), Math.round(y * DPR), 2 * DPR, 2 * DPR);
    }
    ctx.globalAlpha = 1;
    onDraw && onDraw();
  }

  let raf = 0;
  function loop() {
    const t = performance.now(), dt = Math.min(100, t - lastT); lastT = t;
    step(dt); draw();
    raf = requestAnimationFrame(loop);
  }
  raf = requestAnimationFrame(loop);

  return {
    remote, mine, painted, present, walk, say, setMe, draw,
    setLooks(map) { looks.clear(); for (const [n, l] of Object.entries(map || {})) looks.set(n, l); },
    setLook(name, look) { looks.set(name, look); },
    get enabled() { return enabled; },
    setEnabled(on) { enabled = on; localStorage.setItem('tpp-avatars', on ? 'on' : 'off'); },
    count: () => [...people.values()].filter(a => a.seen).length,
    debug: () => [...people.values()].map(a => ({ name: a.name, x: Math.round(a.fx), y: Math.round(a.fy), walking: a.path.length > 0 })),
  };
}
