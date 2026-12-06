// Service worker for the Pixel Party: shows the New Year wish (and the odd
// reminder) even when the page is closed, and opens the page when tapped.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { body: e.data && e.data.text() }; }
  const base = self.registration.scope;
  // only ever open our own page, whatever the message says
  const url = typeof d.url === 'string' && d.url.startsWith(base) ? d.url : base;
  e.waitUntil(self.registration.showNotification(String(d.title || 'Tandem Pixel Party').slice(0, 80), {
    body: String(d.body || '').slice(0, 200),
    icon: '../assets/apple-touch-icon.png',
    badge: '../favicon.png',
    tag: ['nudge', 'announce'].includes(d.tag) ? d.tag : 'wish',
    data: { url },
  }));
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || self.registration.scope;
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const open = wins.find(w => w.url.startsWith(self.registration.scope));
    if (open) { await open.focus(); return open.navigate(url); }
    return self.clients.openWindow(url);
  })());
});
