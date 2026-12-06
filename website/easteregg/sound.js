// Sounds for the Pixel Party, all made in the browser with Web Audio: no
// audio files, nothing to download, nothing under copyright.
//
// Effects: short 8-bit blips for painting, undo, colours, votes, chat and
// buttons. Music: chiptune versions of five tunes that are long in the
// public domain (Jingle Bells, 1857; Deck the Halls, 1700s Welsh; We Wish You
// a Merry Christmas, 16th-century folk; Silent Night, 1818; Joy to the World,
// 1839), quiet, with soft
// sleigh bells. Music is off until the visitor turns it on.
//
// Modes, cycled by the speaker button: 'all' (music + effects), 'sfx', 'off'.

let ctx = null, master, sfxBus, musicBus, noiseBuf;
let mode = localStorage.getItem('tpp-sound') || 'sfx';
let musicTimer = 0, songIx = Math.floor(Math.random() * 5), lastTick = 0;

function audio() {
  if (ctx) { if (ctx.state !== 'running') ctx.resume(); return ctx; }
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return null;
  // iPhone: play through the silent switch, like a game would
  try { if (navigator.audioSession) navigator.audioSession.type = 'playback'; } catch {}
  ctx = new AC();
  master = ctx.createGain(); master.gain.value = 1; master.connect(ctx.destination);
  sfxBus = ctx.createGain(); sfxBus.gain.value = .5; sfxBus.connect(master);
  musicBus = ctx.createGain(); musicBus.gain.value = .1; musicBus.connect(master);
  // a soft echo on the music, like a snowy street
  const delay = ctx.createDelay(); delay.delayTime.value = .27;
  const fb = ctx.createGain(); fb.gain.value = .25;
  musicBus.connect(delay); delay.connect(fb); fb.connect(delay); delay.connect(master);
  noiseBuf = ctx.createBuffer(1, ctx.sampleRate * .5, ctx.sampleRate);
  const d = noiseBuf.getChannelData(0);
  for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
  return ctx;
}

const NOTE = { C: 0, 'C#': 1, D: 2, 'D#': 3, Eb: 3, E: 4, F: 5, 'F#': 6, G: 7, 'G#': 8, Ab: 8, A: 9, Bb: 10, B: 11 };
const hz = n => { const m = /^([A-G][#b]?)(\d)$/.exec(n); return 440 * 2 ** ((NOTE[m[1]] + (+m[2] + 1) * 12 - 69) / 12); };

function tone(freq, start, dur, { type = 'square', vol = 1, bus = sfxBus, slide = 0 } = {}) {
  const o = ctx.createOscillator(), g = ctx.createGain();
  o.type = type;
  o.frequency.setValueAtTime(freq, start);
  if (slide) o.frequency.exponentialRampToValueAtTime(freq * slide, start + dur);
  g.gain.setValueAtTime(0, start);
  g.gain.linearRampToValueAtTime(vol, start + .005);
  g.gain.setValueAtTime(vol, start + Math.max(.006, dur * .6));
  g.gain.linearRampToValueAtTime(0, start + dur);
  o.connect(g); g.connect(bus);
  o.start(start); o.stop(start + dur + .02);
}

function noise(start, dur, { vol = .5, bus = sfxBus, hp = 6000 } = {}) {
  const s = ctx.createBufferSource(), f = ctx.createBiquadFilter(), g = ctx.createGain();
  s.buffer = noiseBuf; f.type = 'highpass'; f.frequency.value = hp;
  g.gain.setValueAtTime(vol, start); g.gain.exponentialRampToValueAtTime(.001, start + dur);
  s.connect(f); f.connect(g); g.connect(bus);
  s.start(start); s.stop(start + dur + .02);
}

// pentatonic notes so painting sounds musical whatever colour you use
const PENTA = ['C5', 'D5', 'E5', 'G5', 'A5', 'C6', 'D6', 'E6'];

const EFFECTS = {
  click: t => { tone(880, t, .045, { vol: .5 }); tone(1320, t + .02, .04, { vol: .3 }); },
  tick: t => tone(660, t, .04, { type: 'square', vol: .45 }),
  place: (t, c = 0) => { const f = hz(PENTA[(c >> 2) % PENTA.length]); tone(f, t, .07); tone(f * 2, t + .03, .05, { vol: .4 }); },
  undo: t => { tone(hz('E5'), t, .06); tone(hz('B4'), t + .06, .09); },
  pick: t => tone(hz('A5'), t, .08, { type: 'triangle', slide: 1.5 }),
  vote: t => ['C5', 'E5', 'G5'].forEach((n, i) => tone(hz(n), t + i * .06, .08)),
  lock: t => { [1, 2.76, 5.4].forEach((m, i) => tone(hz('E6') * m, t, .9 - i * .25, { type: 'sine', vol: .5 / (i + 1) })); noise(t, .08, { vol: .2 }); },
  send: t => tone(hz('G5'), t, .05, { type: 'triangle', slide: 1.8 }),
  msg: t => tone(hz('E6'), t, .04, { type: 'sine', vol: .4 }),
  ping: t => { tone(hz('B5'), t, .07, { vol: .55 }); tone(hz('E6'), t + .08, .16, { vol: .55 }); noise(t + .08, .1, { vol: .15 }); },
  error: t => { tone(160, t, .09, { vol: .6 }); tone(120, t + .1, .14, { vol: .6 }); },
  join: t => { ['C5', 'E5', 'G5', 'C6'].forEach((n, i) => tone(hz(n), t + i * .07, .1)); [0, .14, .28].forEach(d => noise(t + d, .12, { vol: .25 })); },
  fanfare: t => { [['C5', 0], ['C5', .12], ['C5', .24], ['G5', .36], ['E5', .66], ['G5', .78], ['C6', .9]].forEach(([n, d]) => tone(hz(n), t + d, .14)); },
};

export function sfx(name, arg) {
  if (mode === 'off' || !EFFECTS[name]) return;
  if (name === 'tick') { const n = performance.now(); if (n - lastTick < 45) return; lastTick = n; }
  if (!audio()) return;
  const play = () => EFFECTS[name](ctx.currentTime + .01, arg);
  // a phone may still be waking the audio up on the first tap: play once it's ready
  if (ctx.state === 'running') play(); else ctx.resume().then(play, () => {});
}

// Unlock audio on the first touch, click or key. iPhones only allow it on a
// touchend or click, so listen for those too, and play a silent blip to wake it.
function unlock() {
  if (mode === 'off' || !audio()) return;
  const b = ctx.createBufferSource(); b.buffer = ctx.createBuffer(1, 1, 22050); b.connect(ctx.destination); b.start(0);
  if (ctx.state === 'running') ['pointerdown', 'touchend', 'click', 'keydown'].forEach(e => removeEventListener(e, unlock, true));
}
['pointerdown', 'touchend', 'click', 'keydown'].forEach(e => addEventListener(e, unlock, true));

/* ---------------------------------------------------------------- music */
// Melodies as "note:beats" with "-" for a rest. Public-domain tunes only.
const SONGS = [
  { name: 'Jingle Bells', bpm: 168, notes:
    'E5:1 E5:1 E5:2 E5:1 E5:1 E5:2 E5:1 G5:1 C5:1.5 D5:.5 E5:4 F5:1 F5:1 F5:1.5 F5:.5 F5:1 E5:1 E5:1 E5:.5 E5:.5 ' +
    'E5:1 D5:1 D5:1 E5:1 D5:2 G5:2 E5:1 E5:1 E5:2 E5:1 E5:1 E5:2 E5:1 G5:1 C5:1.5 D5:.5 E5:4 ' +
    'F5:1 F5:1 F5:1.5 F5:.5 F5:1 E5:1 E5:1 E5:.5 E5:.5 G5:1 G5:1 F5:1 D5:1 C5:4 -:2' },
  { name: 'Deck the Halls', bpm: 150, notes:
    'G5:1.5 F5:.5 E5:1 D5:1 C5:1 D5:1 E5:1 C5:1 D5:.5 E5:.5 F5:.5 D5:.5 E5:1.5 D5:.5 C5:1 B4:1 C5:2 ' +
    'G5:1.5 F5:.5 E5:1 D5:1 C5:1 D5:1 E5:1 C5:1 D5:.5 E5:.5 F5:.5 D5:.5 E5:1.5 D5:.5 C5:1 B4:1 C5:2 ' +
    'D5:1.5 E5:.5 F5:1 D5:1 E5:1.5 F5:.5 G5:1 D5:1 E5:.5 F#5:.5 G5:1 A5:.5 B5:.5 C6:1 B5:1 A5:1 G5:2 ' +
    'G5:1.5 F5:.5 E5:1 D5:1 C5:1 D5:1 E5:1 C5:1 A5:.5 A5:.5 A5:.5 A5:.5 G5:1.5 F5:.5 E5:1 D5:1 C5:2 -:2' },
  { name: 'We Wish You a Merry Christmas', bpm: 150, notes:
    'C5:1 F5:1 F5:.5 G5:.5 F5:.5 E5:.5 D5:1 D5:1 D5:1 G5:1 G5:.5 A5:.5 G5:.5 F5:.5 E5:1 C5:1 C5:1 ' +
    'A5:1 A5:.5 Bb5:.5 A5:.5 G5:.5 F5:1 D5:1 C5:.5 C5:.5 D5:1 G5:1 E5:1 F5:2 -:2' },
  { name: 'Silent Night', bpm: 96, notes:
    'G5:1.5 A5:.5 G5:1 E5:3 G5:1.5 A5:.5 G5:1 E5:3 D6:2 D6:1 B5:3 C6:2 C6:1 G5:3 ' +
    'A5:2 A5:1 C6:1.5 B5:.5 A5:1 G5:1.5 A5:.5 G5:1 E5:3 A5:2 A5:1 C6:1.5 B5:.5 A5:1 G5:1.5 A5:.5 G5:1 E5:3 ' +
    'D6:2 D6:1 F6:1.5 D6:.5 B5:1 C6:3 E6:3 C6:1 G5:1 E5:1 G5:1.5 F5:.5 D5:1 C5:6 -:3' },
  // 1719 words, 1839 tune: bright and bouncy
  { name: 'Joy to the World', bpm: 120, notes:
    'C6:1 B5:.75 A5:.25 G5:1.5 F5:.5 E5:1 D5:1 C5:1.5 G5:.5 A5:1.5 A5:.5 B5:1.5 B5:.5 C6:3 ' +
    'C6:.5 C6:.5 B5:.5 A5:.5 G5:.75 F5:.25 E5:.5 C6:.5 C6:.5 B5:.5 A5:.5 G5:.75 F5:.25 E5:.5 ' +
    'E5:.5 E5:.5 E5:.5 E5:.5 E5:.25 F5:.25 G5:1.5 F5:.25 E5:.25 D5:.5 D5:.5 D5:.5 D5:.25 E5:.25 F5:1.5 E5:.25 D5:.25 ' +
    'C5:.5 C6:1 A5:.5 G5:.75 F5:.25 E5:.5 F5:.5 E5:1 D5:1 C5:2 -:2' },
];

function playSong(song, at) {
  const beat = 60 / song.bpm;
  let t = at;
  for (const part of song.notes.trim().split(/\s+/)) {
    const [n, b] = part.split(':'); const dur = +b * beat;
    if (n !== '-') {
      tone(hz(n), t, dur * .9, { vol: .55, bus: musicBus });                                  // lead
      tone(hz(n) / 4, t, dur * .9, { type: 'triangle', vol: .9, bus: musicBus });             // soft bass, two octaves down
    }
    t += dur;
  }
  // sleigh bells on every beat
  for (let b = at; b < t - beat; b += beat) noise(b, .06, { vol: .12, bus: musicBus, hp: 8000 });
  return t;
}

function startMusic() {
  if (musicTimer || !audio()) return;
  let next = ctx.currentTime + .2;
  const queue = () => {
    // schedule the next song a little before the current one ends
    if (ctx.currentTime > next - 2) { next = playSong(SONGS[songIx], next) + 1.5; songIx = (songIx + 1) % SONGS.length; }
  };
  queue();
  musicTimer = setInterval(queue, 500);
}
function stopMusic() {
  clearInterval(musicTimer); musicTimer = 0;
  if (ctx) { musicBus.disconnect(); musicBus = ctx.createGain(); musicBus.gain.value = .1; musicBus.connect(master);
    const delay = ctx.createDelay(); delay.delayTime.value = .27; const fb = ctx.createGain(); fb.gain.value = .25;
    musicBus.connect(delay); delay.connect(fb); fb.connect(delay); delay.connect(master); }
}

// for the local listening page (music.html): play one song once
export const SONG_NAMES = SONGS.map(x => x.name);
export function previewSong(i) {
  stopMusic();
  if (!audio()) return 0;
  const t0 = ctx.currentTime + .15;
  return playSong(SONGS[i], t0) - t0;
}
export function stopPreview() { stopMusic(); }
export const EFFECT_NAMES = Object.keys(EFFECTS);
export function previewEffect(n) { if (!audio()) return; const go = () => EFFECTS[n](ctx.currentTime + .01, 37); ctx.state === 'running' ? go() : ctx.resume().then(go); }

const LABEL = { all: 'Music and sounds on', sfx: 'Sound effects only', off: 'Sound off' };
export function soundMode() { return mode; }
export function cycleSound() {
  mode = mode === 'sfx' ? 'all' : mode === 'all' ? 'off' : 'sfx';
  localStorage.setItem('tpp-sound', mode);
  if (mode === 'all') startMusic(); else stopMusic();
  if (mode !== 'off') sfx('click');
  return LABEL[mode];
}
// music remembered as on: resume on the first tap (browsers block autoplay)
export function resumeOnGesture() {
  if (mode !== 'all') return;
  const go = () => { startMusic(); removeEventListener('pointerdown', go); removeEventListener('keydown', go); };
  addEventListener('pointerdown', go); addEventListener('keydown', go);
}
// quiet when the tab is hidden
document.addEventListener('visibilitychange', () => {
  if (!ctx) return;
  if (document.hidden) ctx.suspend(); else if (mode !== 'off') ctx.resume();
});
