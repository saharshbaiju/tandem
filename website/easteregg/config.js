// Supabase connection for the Pixel Party.
//
// Copy both values from the Supabase dashboard: Project Settings -> API.
// The anon key is meant to be public; the rules in supabase/easteregg.sql are
// what protect the data. While these are empty the page runs in demo mode:
// everything works, but only inside this browser.
export const CONFIG = {
  supabaseUrl: 'https://mfxsgjnwtjuhxmbjodkl.supabase.co',
  supabaseAnonKey: 'sb_publishable_w_otR2e6eHBB2bSljXh-yw_2TEOleoV',
  repo: 'saharshbaiju/tandem',
  // Optional: a Cloudflare Turnstile site key. Also turn on captcha in
  // Supabase (Authentication -> Attack Protection) with the matching secret.
  turnstileSiteKey: '',
  // Optional: the public VAPID key for the New Year wish (see the end of
  // supabase/easteregg.sql). The private key goes only in Supabase secrets.
  vapidPublicKey: '',
};
