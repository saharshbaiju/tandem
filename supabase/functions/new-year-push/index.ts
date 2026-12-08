// Sends pings to people who said yes on the Pixel Party page.
//   {"kind": "wish"}  the New Year wish, to everyone (default)
//   {"kind": "announce", "title": "...", "body": "..."}  your own message, to everyone
//   {"kind": "nudge", "title": "...", "body": "..."}  a "come back" ping; the
//      database only returns people idle for 2 days, max 3 nudges, 3 days apart
//   {"only": "name"}  limit any kind to one person, for testing
// Deploy:  supabase functions deploy new-year-push --no-verify-jwt
// Secrets: VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY, PUSH_SECRET
// Call:    POST with header x-push-secret; body {"only": "name"} sends to one person.
import webpush from 'npm:web-push@4.0.0';
import { createClient } from 'npm:@supabase/supabase-js@2.120.0';

const PAGE = 'https://saharshbaiju.github.io/tandem/easteregg/';

// The local admin dashboard calls this from the browser, so answer CORS.
const CORS = { 'access-control-allow-origin': '*', 'access-control-allow-headers': 'x-push-secret, content-type', 'access-control-allow-methods': 'POST' };

Deno.serve(async (req) => {
  if (req.method === 'OPTIONS') return new Response(null, { headers: CORS });
  const secret = Deno.env.get('PUSH_SECRET');
  if (req.method !== 'POST' || !secret || req.headers.get('x-push-secret') !== secret) {
    return new Response('Not allowed', { status: 403, headers: CORS });
  }
  const body = await req.json().catch(() => ({}));
  const only = typeof body.only === 'string' ? body.only.toLowerCase() : null;
  const kind = body.kind === 'nudge' || body.kind === 'announce' ? body.kind : 'wish';
  const clip = (v: unknown, n: number) => typeof v === 'string' ? v.trim().slice(0, n) : '';
  const nudgeTitle = clip(body.title, 60), nudgeBody = clip(body.body, 160);
  if (kind !== 'wish' && (!nudgeTitle || !nudgeBody)) return new Response('A message needs a title and a body', { status: 400, headers: CORS });

  webpush.setVapidDetails(
    'https://github.com/saharshbaiju/tandem',
    Deno.env.get('VAPID_PUBLIC_KEY')!,
    Deno.env.get('VAPID_PRIVATE_KEY')!,
  );
  const db = createClient(Deno.env.get('SUPABASE_URL')!, Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!);
  const { data, error } = await db.rpc('push_targets', { p_kind: kind });
  if (error) return new Response(error.message, { status: 500, headers: CORS });

  const targets = (data as { endpoint: string; p256dh: string; auth: string; username: string; pixels: number }[])
    .filter(t => !only || t.username.toLowerCase() === only);
  let sent = 0, gone = 0, failed = 0;

  // a few at a time so a big list doesn't hit the function's time limit
  for (let i = 0; i < targets.length; i += 50) {
    await Promise.all(targets.slice(i, i + 50).map(async t => {
      const n = Number(t.pixels);
      const payload = JSON.stringify(kind !== 'wish'
        ? { title: nudgeTitle.replaceAll('{name}', t.username), body: nudgeBody.replaceAll('{name}', t.username), url: PAGE, tag: kind }
        : {
          title: `Happy New Year, ${t.username}!`,
          body: n > 0
            ? `${n} of your pixels made the final canvas. Tap to get the 4K wallpaper.`
            : 'The Pixel Party canvas is finished. Tap to get the 4K wallpaper.',
          url: PAGE + '?wish=1', tag: 'wish',
        });
      try {
        await webpush.sendNotification({ endpoint: t.endpoint, keys: { p256dh: t.p256dh, auth: t.auth } }, payload, { TTL: 60 * 60 * 24 * 3, urgency: 'high' });
        sent++;
        await db.rpc('mark_push_sent', { p_endpoint: t.endpoint, p_kind: kind });
      } catch (e) {
        const code = (e as { statusCode?: number }).statusCode;
        if (code === 404 || code === 410) { gone++; await db.rpc('drop_push', { p_endpoint: t.endpoint }); }
        else failed++;
      }
    }));
  }
  return Response.json({ kind, targets: targets.length, sent, gone, failed }, { headers: CORS });
});
