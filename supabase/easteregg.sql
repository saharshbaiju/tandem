-- Tandem Pixel Party (website/easteregg/)
--
-- Run this once in the Supabase dashboard: SQL Editor -> New query -> paste -> Run.
-- Then: Authentication -> Sign In / Providers -> enable "Anonymous sign-ins".
--
-- Everything a visitor can change goes through the functions below. The tables
-- themselves are read-only to the public (Row Level Security), so the limits
-- here (pixel allowance, chat cooldown, word filter, freeze time) cannot be
-- skipped from the browser console.
--
-- Rules, all enforced here:
--   * pixels refill one every 25 s, up to 10 held at once
--   * a daily cap per player (resets 00:00 IST) that shrinks as more people
--     paint: 2 x board size / painters in the last 24 h, between 25 and 250
--   * 20 different players voting on the same painted squares lock them for
--     1 hour; empty squares inside a voted area stay open
--
-- Make yourself admin after you have joined the page once with your name:
--   update public.players set is_admin = true where username = 'your_name';

create extension if not exists citext;

-- ---------------------------------------------------------------- settings --

create table if not exists public.party_settings (
  id                    int primary key default 1 check (id = 1),
  board_w               int not null default 96,   -- 96 x 54 is 16:9: a wallpaper
  board_h               int not null default 54,   -- at 20 px (1080p) or 40 px (4K)
  bank_max              int not null default 10,   -- pixels a player can hold
  refill_seconds        int not null default 25,   -- one pixel back every N s
  chat_cooldown_seconds int not null default 3,
  frozen_at             timestamptz not null default '2027-01-01 00:00:00+05:30'
);
insert into public.party_settings (id) values (1) on conflict do nothing;

-- ------------------------------------------------------------------ tables --

create table if not exists public.players (
  id            uuid primary key references auth.users (id) on delete cascade,
  username      citext not null unique check (username ~ '^[A-Za-z0-9_]{3,16}$'),
  bank          int not null default 10,
  bank_at       timestamptz not null default now(),
  last_msg_at   timestamptz,
  pixels_placed int not null default 0,
  is_admin      boolean not null default false,
  banned        boolean not null default false,
  created_at    timestamptz not null default now()
);

create table if not exists public.pixels (
  x          smallint not null,
  y          smallint not null,
  color      smallint not null,  -- 0..255, an 8-bit colour: rrrgggbb
  username   text not null,
  updated_at timestamptz not null default now(),
  primary key (x, y)
);

-- Every placement, kept so the board can be rolled back after vandalism.
create table if not exists public.pixel_log (
  id        bigserial primary key,
  x         smallint not null,
  y         smallint not null,
  color     smallint not null,
  user_id   uuid not null,
  username  text not null,
  placed_at timestamptz not null default now()
);
create index if not exists pixel_log_placed_at on public.pixel_log (placed_at);
create index if not exists pixel_log_cell on public.pixel_log (x, y, id);
create index if not exists pixel_log_user on public.pixel_log (user_id, placed_at);

-- 256 colours (8-bit, rrrgggbb). Replaces the first release's 16-colour rule.
alter table public.pixels drop constraint if exists pixels_color_check;
alter table public.pixels add constraint pixels_color_check check (color between 0 and 255);

create table if not exists public.messages (
  id         bigserial primary key,
  user_id    uuid,
  username   text not null,
  body       text not null check (char_length(body) between 1 and 200),
  created_at timestamptz not null default now()
);
create index if not exists messages_created_at on public.messages (created_at);

-- Words refused in names and chat. Add your own:
--   insert into public.blocked_words values ('word');
create table if not exists public.blocked_words (word text primary key);
insert into public.blocked_words (word) values
  ('fuck'), ('shit'), ('bitch'), ('cunt'), ('dick'), ('pussy'), ('whore'),
  ('slut'), ('nigger'), ('nigga'), ('faggot'), ('retard'), ('rape'), ('porn'),
  ('nazi'), ('hitler')
on conflict do nothing;

-- Columns added after the first release; safe to run again.
alter table public.party_settings
  add column if not exists cap_min             int not null default 25,
  add column if not exists cap_max             int not null default 250,
  add column if not exists cap_value           int not null default 250,  -- cached, refreshed each minute
  add column if not exists cap_at              timestamptz not null default '-infinity',
  add column if not exists lock_votes          int not null default 20,
  add column if not exists lock_minutes        int not null default 60,
  add column if not exists vote_window_minutes int not null default 180,
  add column if not exists votes_per_day       int not null default 5,
  add column if not exists vote_box_max        int not null default 12,
  add column if not exists lock_max_cells      int not null default 1555;  -- 30% of 96 x 54

alter table public.players
  add column if not exists day        date,           -- IST day the counters below belong to
  add column if not exists day_pixels int not null default 0,
  add column if not exists day_votes  int not null default 0;

-- Per-network counters. Anonymous sign-in means anyone can make another
-- account, so the busiest actions are also limited per IP address. The limits
-- are generous because a whole college can share one address.
create table if not exists public.ip_hits (
  ip           text not null,
  bucket       text not null,
  window_start timestamptz not null,
  n            int not null default 0,
  primary key (ip, bucket)
);

-- Web push subscriptions for the New Year wish (see supabase/functions/new-year-push).
create table if not exists public.push_subs (
  endpoint   text primary key,
  p256dh     text not null,
  auth       text not null,
  user_id    uuid not null references public.players (id) on delete cascade,
  created_at timestamptz not null default now(),
  nudges     int not null default 0,          -- "come back" pings sent (max 3)
  last_sent  timestamptz                       -- last ping of any kind
);

-- One public row the pages watch: when the admin grows the board or changes
-- the rules, version goes up and every open page reloads the board.
create table if not exists public.board_meta (
  id      int primary key default 1 check (id = 1),
  version int not null default 1
);
insert into public.board_meta (id) values (1) on conflict do nothing;

-- Names nobody can take (matched anywhere in the name, case ignored).
create table if not exists public.reserved_names (part text primary key);
insert into public.reserved_names (part) values
  ('admin'), ('moderator'), ('tandem'), ('official'), ('system'), ('support'),
  ('saharsh'), ('staff'), ('anthropic'), ('supabase')
on conflict do nothing;

-- One row per vote: a box of squares someone wants protected. "voter" is a
-- hash of the player id, so the page can count distinct voters per square
-- without seeing who anyone is.
create table if not exists public.votes (
  id         bigserial primary key,
  voter      text not null,
  username   text not null,
  x0 smallint not null, y0 smallint not null,
  x1 smallint not null, y1 smallint not null,
  created_at timestamptz not null default now(),
  check (x0 <= x1 and y0 <= y1)
);
create index if not exists votes_created_at on public.votes (created_at);

-- Locked squares. Rows stay after "until" passes: locked_at marks which votes
-- were spent on the lock, so the same votes cannot lock it again.
create table if not exists public.cell_locks (
  x         smallint not null,
  y         smallint not null,
  locked_at timestamptz not null,
  until     timestamptz not null,
  primary key (x, y)
);

-- ---------------------------------------------------------------- security --

alter table public.party_settings enable row level security;
alter table public.players        enable row level security;
alter table public.pixels         enable row level security;
alter table public.pixel_log      enable row level security;
alter table public.messages       enable row level security;
alter table public.blocked_words  enable row level security;
alter table public.votes          enable row level security;
alter table public.cell_locks     enable row level security;
alter table public.ip_hits        enable row level security;
alter table public.reserved_names enable row level security;
alter table public.push_subs      enable row level security;
alter table public.board_meta     enable row level security;
drop policy if exists "board meta is public" on public.board_meta;
create policy "board meta is public" on public.board_meta for select using (true);

drop policy if exists "board is public" on public.pixels;
create policy "board is public" on public.pixels for select using (true);

drop policy if exists "chat is public" on public.messages;
create policy "chat is public" on public.messages for select using (true);

drop policy if exists "votes are public" on public.votes;
create policy "votes are public" on public.votes for select using (true);

drop policy if exists "locks are public" on public.cell_locks;
create policy "locks are public" on public.cell_locks for select using (true);

-- No other policies: players, pixel_log and blocked_words are private, and
-- nobody can insert, update or delete rows directly.
revoke insert, update, delete, truncate on
  public.party_settings, public.players, public.pixels,
  public.pixel_log, public.messages, public.blocked_words,
  public.votes, public.cell_locks, public.ip_hits, public.reserved_names, public.push_subs,
  public.board_meta
from anon, authenticated;
revoke select on public.push_subs, public.ip_hits, public.reserved_names, public.pixel_log, public.players,
  public.party_settings, public.blocked_words from anon, authenticated;

-- Live updates for the chat, votes, locks and board resets. Pixels: see
-- "Batched pixel updates" at the end of this file.
do $$
begin
  if not exists (select 1 from pg_publication_tables
                 where pubname = 'supabase_realtime' and tablename = 'messages') then
    alter publication supabase_realtime add table public.messages;
  end if;
  if not exists (select 1 from pg_publication_tables
                 where pubname = 'supabase_realtime' and tablename = 'votes') then
    alter publication supabase_realtime add table public.votes;
  end if;
  if not exists (select 1 from pg_publication_tables
                 where pubname = 'supabase_realtime' and tablename = 'cell_locks') then
    alter publication supabase_realtime add table public.cell_locks;
  end if;
  if not exists (select 1 from pg_publication_tables
                 where pubname = 'supabase_realtime' and tablename = 'board_meta') then
    alter publication supabase_realtime add table public.board_meta;
  end if;
end $$;

-- ----------------------------------------------------------------- helpers --

create or replace function public._has_blocked_word(p_text text, p_whole_words boolean)
returns boolean
language sql stable security definer set search_path = public
as $$
  select exists (
    select 1 from blocked_words b
    where case when p_whole_words
               then lower(p_text) ~ ('\m' || b.word)
               else strpos(lower(p_text), b.word) > 0 end
  );
$$;

-- A player's allowance after refilling up to now. Returns the new bank, the
-- time the next pixel started charging, and the seconds until it arrives.
create or replace function public._refill(p_bank int, p_bank_at timestamptz,
                                          out bank int, out bank_at timestamptz,
                                          out next_in numeric)
language plpgsql stable set search_path = public
as $$
declare
  s party_settings := (select ps from party_settings ps where id = 1);
  gained int := floor(extract(epoch from now() - p_bank_at) / s.refill_seconds);
begin
  if p_bank + gained >= s.bank_max then
    bank := s.bank_max;
    bank_at := now();
    next_in := 0;
  else
    bank := p_bank + gained;
    bank_at := p_bank_at + make_interval(secs => gained * s.refill_seconds);
    next_in := round(s.refill_seconds - extract(epoch from now() - bank_at), 1);
  end if;
end;
$$;

-- The caller's IP as Supabase's gateway passes it on. Cloudflare's header
-- first; otherwise the last X-Forwarded-For hop (the one our proxy added, not
-- one the client could have written). Null when unknown: limits then skip.
create or replace function public._client_ip()
returns text
language plpgsql stable
as $$
declare
  h json := nullif(current_setting('request.headers', true), '')::json;
  xff text;
begin
  if h is null then return null; end if;
  if h->>'cf-connecting-ip' is not null then return h->>'cf-connecting-ip'; end if;
  xff := h->>'x-forwarded-for';
  if xff is null then return null; end if;
  return trim(split_part(xff, ',', array_length(string_to_array(xff, ','), 1)));
end;
$$;

-- Count one action for this IP in a fixed window; refuse past the limit.
create or replace function public._ip_hit(p_bucket text, p_max int, p_window interval, p_msg text)
returns void
language plpgsql volatile security definer set search_path = public
as $$
declare
  v_ip text := _client_ip();
  hits int;
begin
  if v_ip is null then return; end if;
  insert into ip_hits as h (ip, bucket, window_start, n)
  values (v_ip, p_bucket, now(), 1)
  on conflict (ip, bucket) do update
    set n = case when h.window_start < now() - p_window then 1 else h.n + 1 end,
        window_start = case when h.window_start < now() - p_window then now() else h.window_start end
  returning h.n into hits;
  if hits > p_max then raise exception '%', p_msg; end if;
  -- now and then, forget old counters
  if random() < 0.01 then delete from ip_hits where window_start < now() - interval '2 days'; end if;
end;
$$;

create or replace function public._today()
returns date
language sql stable
as $$ select (now() at time zone 'Asia/Kolkata')::date $$;

-- Today's per-player cap: twice the board shared among everyone who painted
-- in the last 24 h, kept between cap_min and cap_max. Recounted at most once
-- a minute and cached in party_settings.
create or replace function public._daily_cap()
returns int
language plpgsql volatile security definer set search_path = public
as $$
declare
  s party_settings := (select ps from party_settings ps where id = 1);
  painters int;
  cap int;
begin
  if now() - s.cap_at < interval '1 minute' then return s.cap_value; end if;
  select count(distinct user_id) into painters
    from pixel_log where placed_at > now() - interval '24 hours';
  cap := greatest(s.cap_min, least(s.cap_max,
           round(2.0 * s.board_w * s.board_h / greatest(painters, 1))::int));
  update party_settings set cap_value = cap, cap_at = now() where id = 1;
  return cap;
end;
$$;

-- ------------------------------------------------------------ public API --

-- The whole board in one response (PostgREST caps row lists at 1000).
create or replace function public.get_board()
returns json
language sql stable security definer set search_path = public
as $$
  select json_build_object(
    'w', s.board_w,
    'h', s.board_h,
    'bank_max', s.bank_max,
    'refill_seconds', s.refill_seconds,
    'frozen_at', s.frozen_at,
    'daily_cap', s.cap_value,
    'lock_votes', s.lock_votes,
    'lock_minutes', s.lock_minutes,
    'vote_window_minutes', s.vote_window_minutes,
    'votes_per_day', s.votes_per_day,
    'vote_box_max', s.vote_box_max,
    'pixels', coalesce((select json_agg(json_build_array(p.x, p.y, p.color, p.username))
                        from pixels p), '[]'::json),
    -- every lock whose votes still matter (active, or ended inside the vote window)
    'locks', coalesce((select json_agg(json_build_array(l.x, l.y, l.locked_at, l.until))
                       from cell_locks l
                       where l.until > now() - make_interval(mins => s.vote_window_minutes)), '[]'::json),
    'votes', coalesce((select json_agg(json_build_array(v.x0, v.y0, v.x1, v.y1, v.voter, v.created_at))
                       from votes v
                       where v.created_at > now() - make_interval(mins => s.vote_window_minutes)), '[]'::json)
  )
  from party_settings s where s.id = 1;
$$;

-- The signed-in visitor's state, or null if they have not picked a name yet.
create or replace function public.my_state()
returns json
language plpgsql stable security definer set search_path = public
as $$
declare
  p players;
  r record;
begin
  select * into p from players where id = auth.uid();
  if not found then return null; end if;
  select * into r from _refill(p.bank, p.bank_at);
  return json_build_object('username', p.username, 'bank', r.bank,
                           'next_in', r.next_in, 'is_admin', p.is_admin,
                           'banned', p.banned, 'pixels_placed', p.pixels_placed,
                           'day_pixels', case when p.day = _today() then p.day_pixels else 0 end,
                           'day_votes',  case when p.day = _today() then p.day_votes  else 0 end,
                           'daily_cap', (select cap_value from party_settings where id = 1),
                           'votes_per_day', (select votes_per_day from party_settings where id = 1));
end;
$$;

create or replace function public.claim_username(p_name text)
returns json
language plpgsql volatile security definer set search_path = public
as $$
declare
  uid uuid := auth.uid();
begin
  if uid is null then raise exception 'Not signed in.'; end if;
  p_name := trim(p_name);
  if p_name !~ '^[A-Za-z0-9_]{3,16}$' then
    raise exception 'Names are 3 to 16 letters, numbers or _.';
  end if;
  if _has_blocked_word(p_name, false)
     or exists (select 1 from reserved_names r where strpos(lower(p_name), r.part) > 0) then
    raise exception 'Please pick a different name.';
  end if;
  -- a name is for keeps: no renaming to dodge bans, caps or credits
  if exists (select 1 from players where id = uid) then
    if (select username from players where id = uid) = p_name::citext then return my_state(); end if;
    raise exception 'You already joined as %.', (select username from players where id = uid);
  end if;
  perform _ip_hit('join', 30, interval '1 hour', 'Too many new names from your network. Try again later.');
  begin
    insert into players (id, username, bank)
    values (uid, p_name, (select bank_max from party_settings where id = 1));
  exception when unique_violation then
    raise exception 'That name is taken.';
  end;
  return my_state();
end;
$$;

create or replace function public.place_pixel(p_x int, p_y int, p_color int)
returns json
language plpgsql volatile security definer set search_path = public
as $$
declare
  s party_settings := (select ps from party_settings ps where id = 1);
  p players;
  r record;
  cap int;
  lock_until timestamptz;
begin
  if now() >= s.frozen_at then raise exception 'The canvas is frozen. Happy new year!'; end if;
  if p_x is null or p_y is null or p_x < 0 or p_y < 0 or p_x >= s.board_w or p_y >= s.board_h then
    raise exception 'That pixel is off the board.';
  end if;
  if p_color is null or p_color < 0 or p_color > 255 then raise exception 'Unknown colour.'; end if;

  select * into p from players where id = auth.uid() for update;
  if not found then raise exception 'Pick a name first.'; end if;
  if p.banned then raise exception 'You can no longer place pixels.'; end if;

  -- about 8 people painting flat out from one network
  perform _ip_hit('pixel', 200, interval '10 minutes', 'Lots of painting from your network. Give it a minute.');

  select until into lock_until from cell_locks
   where x = p_x and y = p_y and until > now();
  if found then
    raise exception 'Locked by votes for % more min.', ceil(extract(epoch from lock_until - now()) / 60);
  end if;

  if p.day is distinct from _today() then p.day_pixels := 0; p.day_votes := 0; end if;
  cap := _daily_cap();
  if p.day_pixels >= cap then
    raise exception 'That''s your % pixels for today. Back after midnight IST!', cap;
  end if;

  select * into r from _refill(p.bank, p.bank_at);
  if r.bank < 1 then
    raise exception 'Out of pixels. Next one in % s.', ceil(r.next_in);
  end if;

  update players
     set bank = r.bank - 1,
         -- spending from a full bank starts the refill clock now
         bank_at = case when r.bank = s.bank_max then now() else r.bank_at end,
         pixels_placed = pixels_placed + 1,
         day = _today(),
         day_pixels = p.day_pixels + 1,
         day_votes = p.day_votes
   where id = p.id;

  insert into pixels (x, y, color, username, updated_at)
  values (p_x, p_y, p_color, p.username, now())
  on conflict (x, y) do update
    set color = excluded.color, username = excluded.username, updated_at = now();

  insert into pixel_log (x, y, color, user_id, username)
  values (p_x, p_y, p_color, p.id, p.username);

  return my_state();
end;
$$;

-- Undo your own pixel: only within 2 minutes and only while the square is
-- still yours (nobody painted over it). The square goes back to what was
-- there before and you get the pixel back.
create or replace function public.undo_pixel(p_x int, p_y int)
returns json
language plpgsql volatile security definer set search_path = public
as $$
declare
  s party_settings := (select ps from party_settings ps where id = 1);
  p players;
  last pixel_log;
  prev pixel_log;
  r record;
begin
  if now() >= s.frozen_at then raise exception 'The canvas is frozen. Happy new year!'; end if;
  select * into p from players where id = auth.uid() for update;
  if not found then raise exception 'Pick a name first.'; end if;
  if p.banned then raise exception 'You can no longer place pixels.'; end if;
  perform _ip_hit('pixel', 200, interval '10 minutes', 'Lots of painting from your network. Give it a minute.');

  select * into last from pixel_log where x = p_x and y = p_y order by id desc limit 1 for update;
  if not found or last.user_id <> p.id then raise exception 'Someone painted over it, so it can''t be undone.'; end if;
  if last.placed_at < now() - interval '2 minutes' then raise exception 'Too late to undo that one.'; end if;
  if exists (select 1 from cell_locks where x = p_x and y = p_y and until > now()) then
    raise exception 'That square is locked by votes now.';
  end if;

  delete from pixel_log where id = last.id;
  select * into prev from pixel_log l
   where l.x = p_x and l.y = p_y
     and not exists (select 1 from players b where b.id = l.user_id and b.banned)
   order by l.id desc limit 1;
  if found then
    update pixels set color = prev.color, username = prev.username, updated_at = now() where x = p_x and y = p_y;
  else
    delete from pixels where x = p_x and y = p_y;
  end if;

  select * into r from _refill(p.bank, p.bank_at);
  update players
     set bank = least(s.bank_max, r.bank + 1),
         bank_at = case when r.bank + 1 >= s.bank_max then now() else r.bank_at end,
         pixels_placed = greatest(0, pixels_placed - 1),
         day_pixels = case when day = _today() then greatest(0, day_pixels - 1) else day_pixels end
   where id = p.id;
  return my_state();
end;
$$;

-- Vote to protect a box of squares. Each painted square in the box locks for
-- lock_minutes once lock_votes different players have voted on it within the
-- vote window (votes spent on an earlier lock don't count again). Empty
-- squares never lock, so they stay open for anyone.
create or replace function public.vote_area(p_x0 int, p_y0 int, p_x1 int, p_y1 int)
returns json
language plpgsql volatile security definer set search_path = public
as $$
declare
  s party_settings := (select ps from party_settings ps where id = 1);
  p players;
  x0 int := least(p_x0, p_x1);  x1 int := greatest(p_x0, p_x1);
  y0 int := least(p_y0, p_y1);  y1 int := greatest(p_y0, p_y1);
  c record;
  n int;
  newly int := 0;
  most int := 0;
begin
  if now() >= s.frozen_at then raise exception 'The canvas is frozen. Happy new year!'; end if;
  if x0 is null or y0 is null or x0 < 0 or y0 < 0 or x1 >= s.board_w or y1 >= s.board_h then
    raise exception 'That area is off the board.';
  end if;
  if x1 - x0 >= s.vote_box_max or y1 - y0 >= s.vote_box_max then
    raise exception 'Boxes can be at most % by % squares.', s.vote_box_max, s.vote_box_max;
  end if;

  select * into p from players where id = auth.uid() for update;
  if not found then raise exception 'Pick a name first.'; end if;
  if p.banned then raise exception 'You can no longer vote.'; end if;
  if p.day is distinct from _today() then p.day_pixels := 0; p.day_votes := 0; end if;
  if p.day_votes >= s.votes_per_day then
    raise exception 'You''ve used your % votes for today.', s.votes_per_day;
  end if;
  if not exists (select 1 from pixels px where px.x between x0 and x1 and px.y between y0 and y1) then
    raise exception 'That area is empty. Paint something worth saving first.';
  end if;
  perform _ip_hit('vote', 60, interval '1 day', 'Lots of votes from your network today. Try again tomorrow.');

  insert into votes (voter, username, x0, y0, x1, y1)
  values (md5(p.id::text), p.username, x0, y0, x1, y1);
  update players set day = _today(), day_pixels = p.day_pixels, day_votes = p.day_votes + 1
   where id = p.id;

  for c in
    select px.x, px.y, l.locked_at, l.until
      from pixels px left join cell_locks l on l.x = px.x and l.y = px.y
     where px.x between x0 and x1 and px.y between y0 and y1
  loop
    if c.until is not null and c.until > now() then continue; end if;
    select count(distinct v.voter) into n
      from votes v
     where v.created_at > now() - make_interval(mins => s.vote_window_minutes)
       and (c.locked_at is null or v.created_at > c.locked_at)
       and c.x between v.x0 and v.x1 and c.y between v.y0 and v.y1;
    most := greatest(most, n);
    if n >= s.lock_votes then
      insert into cell_locks (x, y, locked_at, until)
      values (c.x, c.y, now(), now() + make_interval(mins => s.lock_minutes))
      on conflict (x, y) do update set locked_at = excluded.locked_at, until = excluded.until;
      newly := newly + 1;
    end if;
  end loop;

  -- never more than lock_max_cells locked at once: end the oldest early
  if newly > 0 then
    update cell_locks set until = now()
     where (x, y) in (select l.x, l.y from cell_locks l where l.until > now()
                      order by l.locked_at desc, l.x, l.y offset s.lock_max_cells);
  end if;

  return json_build_object('locked', newly, 'votes', most, 'needed', s.lock_votes,
                           'me', my_state());
end;
$$;

-- Everyone who painted, most pixels first. Used for the wallpaper credits.
create or replace function public.get_credits()
returns json
language sql stable security definer set search_path = public
as $$
  select coalesce(json_agg(json_build_array(username, pixels_placed)
                           order by pixels_placed desc, username), '[]'::json)
    from players where pixels_placed > 0 and not banned;
$$;

create or replace function public.send_message(p_body text)
returns void
language plpgsql volatile security definer set search_path = public
as $$
declare
  s party_settings := (select ps from party_settings ps where id = 1);
  p players;
begin
  select * into p from players where id = auth.uid() for update;
  if not found then raise exception 'Pick a name first.'; end if;
  if p.banned then raise exception 'You can no longer chat.'; end if;

  p_body := regexp_replace(trim(coalesce(p_body, '')), '\s+', ' ', 'g');
  if char_length(p_body) = 0 then return; end if;
  if char_length(p_body) > 200 then raise exception 'Keep it under 200 characters.'; end if;
  if p_body ~* '(https?:|www\.|\m[a-z0-9-]+\.(com|net|org|io|xyz|ru|gg|ly|me|co|app|dev|in|link|site|top|tk)\M)' then
    raise exception 'Links are turned off in this chat.';
  end if;
  if _has_blocked_word(p_body, true) then
    raise exception 'Let''s keep it friendly.';
  end if;
  if p.last_msg_at is not null
     and now() - p.last_msg_at < make_interval(secs => s.chat_cooldown_seconds) then
    raise exception 'Slow down a little.';
  end if;
  -- slow mode for everyone if the whole chat is being flooded
  if (select count(*) from messages where created_at > now() - interval '10 seconds') >= 20 then
    raise exception 'Chat is very busy. Try again in a few seconds.';
  end if;
  perform _ip_hit('chat', 40, interval '1 minute', 'Lots of messages from your network. Wait a minute.');

  update players set last_msg_at = now() where id = p.id;
  insert into messages (user_id, username, body) values (p.id, p.username, p_body);

  -- keep a week of chat
  delete from messages where created_at < now() - interval '7 days';
end;
$$;

-- ------------------------------------------------------------- admin API --

create or replace function public._require_admin()
returns void
language plpgsql stable security definer set search_path = public
as $$
begin
  if not exists (select 1 from players where id = auth.uid() and is_admin) then
    raise exception 'Admins only.';
  end if;
end;
$$;

create or replace function public.delete_message(p_id bigint)
returns void
language plpgsql volatile security definer set search_path = public
as $$
begin
  perform _require_admin();
  delete from messages where id = p_id;
end;
$$;

-- Bans a player and removes their chat messages. Their pixels stay; use the
-- rollback below if they need to go too.
create or replace function public.ban_player(p_username text)
returns void
language plpgsql volatile security definer set search_path = public
as $$
declare
  uid uuid;
begin
  perform _require_admin();
  update players set banned = true where username = p_username::citext returning id into uid;
  if uid is null then raise exception 'No player called %.', p_username; end if;
  delete from messages where user_id = uid;
end;
$$;

-- ------------------------------------------------------ New Year wish --

-- Save this browser's push subscription so it gets the New Year wish.
create or replace function public.save_push(p_endpoint text, p_p256dh text, p_auth text)
returns void
language plpgsql volatile security definer set search_path = public
as $$
begin
  if not exists (select 1 from players where id = auth.uid()) then raise exception 'Pick a name first.'; end if;
  if p_endpoint !~ '^https://' or length(p_endpoint) > 1000
     or length(coalesce(p_p256dh, '')) not between 20 and 200
     or length(coalesce(p_auth, '')) not between 10 and 100 then
    raise exception 'That subscription looks wrong.';
  end if;
  perform _ip_hit('push', 30, interval '1 day', 'Too many subscriptions from your network today.');
  insert into push_subs (endpoint, p256dh, auth, user_id)
  values (p_endpoint, p_p256dh, p_auth, auth.uid())
  on conflict (endpoint) do update
    set p256dh = excluded.p256dh, auth = excluded.auth, user_id = excluded.user_id;
end;
$$;

-- Who gets a ping. 'wish' and 'announce': everyone who said yes (the New
-- Year wish, or an announcement you write). 'nudge': a
-- "come back and paint" ping, only to people who haven't painted for 2 days,
-- at most 3 per person and never within 3 days of their last ping.
-- Only the push sender (service role) may call these.
drop function if exists public.push_targets();
create or replace function public.push_targets(p_kind text default 'wish')
returns table (endpoint text, p256dh text, auth text, username text, pixels bigint)
language sql stable security definer set search_path = public
as $$
  select s.endpoint, s.p256dh, s.auth, p.username::text,
         (select count(*) from pixels px where px.username = p.username::text)
    from push_subs s join players p on p.id = s.user_id
   where not p.banned
     and (p_kind in ('wish', 'announce') or (
          p_kind = 'nudge'
          and s.nudges < 3
          and (s.last_sent is null or s.last_sent < now() - interval '3 days')
          and not exists (select 1 from pixel_log l where l.user_id = p.id and l.placed_at > now() - interval '2 days')));
$$;

create or replace function public.mark_push_sent(p_endpoint text, p_kind text)
returns void
language sql volatile security definer set search_path = public
as $$
  update push_subs set last_sent = now(), nudges = nudges + (p_kind = 'nudge')::int
   where endpoint = p_endpoint;
$$;

create or replace function public.drop_push(p_endpoint text)
returns void
language sql volatile security definer set search_path = public
as $$ delete from push_subs where endpoint = p_endpoint; $$;

-- ---------------------------------------------------------------- admin --
--
-- Used by the local dashboard in tools/party-admin. Every admin_ function is
-- callable only with the service role key, never from the public page.

create or replace function public._bump_board() returns void
language sql volatile security definer set search_path = public
as $$ update board_meta set version = version + 1 where id = 1; $$;

create or replace function public.admin_stats()
returns json
language sql stable security definer set search_path = public
as $$
  select json_build_object(
    'players',       (select count(*) from players),
    'banned',        (select count(*) from players where banned),
    'painters_24h',  (select count(distinct user_id) from pixel_log where placed_at > now() - interval '24 hours'),
    'pixels_24h',    (select count(*) from pixel_log where placed_at > now() - interval '24 hours'),
    'pixels_total',  (select count(*) from pixel_log),
    'on_board',      (select count(*) from pixels),
    'messages_24h',  (select count(*) from messages where created_at > now() - interval '24 hours'),
    'locked_now',    (select count(*) from cell_locks where until > now()),
    'subscribers',   (select count(*) from push_subs),
    'nudgeable',     (select count(*) from push_targets('nudge')),
    'settings',      (select row_to_json(s) from party_settings s where id = 1),
    'words',         (select coalesce(json_agg(word order by word), '[]') from blocked_words)
  );
$$;

create or replace function public.admin_players(p_q text default '', p_limit int default 100)
returns json
language sql stable security definer set search_path = public
as $$
  select coalesce(json_agg(r), '[]') from (
    select p.username, p.pixels_placed, p.banned, p.is_admin, p.created_at,
           (select count(*) from pixels px where px.username = p.username::text) as on_board,
           (select max(placed_at) from pixel_log l where l.user_id = p.id) as last_paint
      from players p
     where p_q = '' or p.username ilike '%' || p_q || '%'
     order by p.pixels_placed desc
     limit least(p_limit, 500)) r;
$$;

create or replace function public.admin_messages(p_limit int default 100)
returns json
language sql stable security definer set search_path = public
as $$
  select coalesce(json_agg(r order by r.id desc), '[]') from (
    select id, username, body, created_at from messages order by id desc limit least(p_limit, 500)) r;
$$;

create or replace function public.admin_delete_message(p_id bigint)
returns void language sql volatile security definer set search_path = public
as $$ delete from messages where id = p_id; $$;

-- Ban or unban. With p_wipe, every square they currently own goes back to
-- what someone else last painted there (or empty), and their chat is removed.
create or replace function public.admin_ban(p_name text, p_ban boolean, p_wipe boolean default false)
returns json
language plpgsql volatile security definer set search_path = public
as $$
declare
  pid uuid;
  fixed int := 0;
begin
  select id into pid from players where username = p_name::citext;
  if pid is null then raise exception 'No player called %.', p_name; end if;
  update players set banned = p_ban where id = pid;
  if p_ban and p_wipe then
    create temp table _mine on commit drop as
      select x, y from pixels where username = (select username::text from players where id = pid);
    delete from pixels px using _mine m where px.x = m.x and px.y = m.y;
    get diagnostics fixed = row_count;
    insert into pixels (x, y, color, username, updated_at)
    select distinct on (l.x, l.y) l.x, l.y, l.color, l.username, l.placed_at
      from pixel_log l join _mine m on m.x = l.x and m.y = l.y
     where l.user_id <> pid
       and not exists (select 1 from players b where b.id = l.user_id and b.banned)
     order by l.x, l.y, l.placed_at desc;
    drop table _mine;
    delete from messages where user_id = pid;
  end if;
  return json_build_object('banned', p_ban, 'squares_fixed', fixed);
end;
$$;

create or replace function public.admin_clear_area(p_x0 int, p_y0 int, p_x1 int, p_y1 int)
returns int
language plpgsql volatile security definer set search_path = public
as $$
declare n int;
begin
  delete from pixels where x between least(p_x0, p_x1) and greatest(p_x0, p_x1)
                       and y between least(p_y0, p_y1) and greatest(p_y0, p_y1);
  get diagnostics n = row_count;
  return n;
end;
$$;

-- End locks early (rows stay so their votes aren't counted again).
create or replace function public.admin_unlock_area(p_x0 int, p_y0 int, p_x1 int, p_y1 int)
returns int
language plpgsql volatile security definer set search_path = public
as $$
declare n int;
begin
  update cell_locks set until = now()
   where until > now()
     and x between least(p_x0, p_x1) and greatest(p_x0, p_x1)
     and y between least(p_y0, p_y1) and greatest(p_y0, p_y1);
  get diagnostics n = row_count;
  perform _bump_board();
  return n;
end;
$$;

-- Put the whole board back to how it looked at a moment (after a raid).
create or replace function public.admin_rollback(p_at timestamptz)
returns int
language plpgsql volatile security definer set search_path = public
as $$
declare n int;
begin
  delete from pixels;
  insert into pixels (x, y, color, username, updated_at)
  select distinct on (x, y) x, y, color, username, placed_at
    from pixel_log l
   where placed_at <= p_at
     and not exists (select 1 from players b where b.id = l.user_id and b.banned)
   order by x, y, placed_at desc;
  get diagnostics n = row_count;
  perform _bump_board();
  return n;
end;
$$;

-- Change the rules mid-party. The board can only grow (so nobody's art is
-- cut off) and must stay 16:9 so the wallpaper still fits a screen.
create or replace function public.admin_settings(p jsonb)
returns json
language plpgsql volatile security definer set search_path = public
as $$
declare
  s party_settings;
  nw int; nh int;
begin
  select * into s from party_settings where id = 1;
  nw := coalesce((p->>'board_w')::int, s.board_w);
  nh := coalesce((p->>'board_h')::int, s.board_h);
  if nw < s.board_w or nh < s.board_h then raise exception 'The board can only grow.'; end if;
  if nw * 9 <> nh * 16 or nw > 480 then raise exception 'Keep the board 16:9 and at most 480 wide.'; end if;
  update party_settings set
    board_w = nw, board_h = nh,
    bank_max              = greatest(1,  coalesce((p->>'bank_max')::int, bank_max)),
    refill_seconds        = greatest(1,  coalesce((p->>'refill_seconds')::int, refill_seconds)),
    chat_cooldown_seconds = greatest(0,  coalesce((p->>'chat_cooldown_seconds')::int, chat_cooldown_seconds)),
    cap_min               = greatest(1,  coalesce((p->>'cap_min')::int, cap_min)),
    cap_max               = greatest(1,  coalesce((p->>'cap_max')::int, cap_max)),
    cap_at                = 'epoch',  -- recompute the daily cap now
    lock_max_cells        = (nw * nh * 3) / 10, -- locks stay at most 30% of the board
    lock_votes            = greatest(2,  coalesce((p->>'lock_votes')::int, lock_votes)),
    lock_minutes          = greatest(1,  coalesce((p->>'lock_minutes')::int, lock_minutes)),
    votes_per_day         = greatest(0,  coalesce((p->>'votes_per_day')::int, votes_per_day)),
    vote_box_max          = greatest(1,  coalesce((p->>'vote_box_max')::int, vote_box_max)),
    frozen_at             = coalesce((p->>'frozen_at')::timestamptz, frozen_at)
  where id = 1;
  perform _bump_board();
  return (select row_to_json(x) from party_settings x where id = 1);
end;
$$;

create or replace function public.admin_word(p_word text, p_add boolean)
returns void
language plpgsql volatile security definer set search_path = public
as $$
begin
  if p_add then insert into blocked_words values (lower(trim(p_word))) on conflict do nothing;
  else delete from blocked_words where word = lower(trim(p_word)); end if;
end;
$$;

-- --------------------------------------------------------------- grants --

revoke execute on function
  public._has_blocked_word(text, boolean), public._refill(int, timestamptz),
  public._require_admin(), public._today(), public._daily_cap(),
  public._client_ip(), public._ip_hit(text, int, interval, text),
  public.vote_area(int, int, int, int), public.get_credits(),
  public.save_push(text, text, text), public.push_targets(text), public.drop_push(text),
  public.mark_push_sent(text, text), public._bump_board(), public.admin_stats(),
  public.admin_players(text, int), public.admin_messages(int), public.admin_delete_message(bigint),
  public.admin_ban(text, boolean, boolean), public.admin_clear_area(int, int, int, int),
  public.admin_unlock_area(int, int, int, int), public.admin_rollback(timestamptz),
  public.admin_settings(jsonb), public.admin_word(text, boolean),
  public.get_board(), public.my_state(),
  public.claim_username(text), public.place_pixel(int, int, int), public.undo_pixel(int, int),
  public.send_message(text), public.delete_message(bigint), public.ban_player(text)
from public, anon, authenticated;

grant execute on function public.get_board(), public.get_credits() to anon, authenticated;
grant execute on function
  public.my_state(), public.claim_username(text), public.place_pixel(int, int, int),
  public.undo_pixel(int, int), public.vote_area(int, int, int, int), public.save_push(text, text, text),
  public.send_message(text), public.delete_message(bigint), public.ban_player(text)
to authenticated;
do $$ begin
  if exists (select 1 from pg_roles where rolname = 'service_role') then
    grant execute on function public.push_targets(text), public.drop_push(text), public.mark_push_sent(text, text),
      public.admin_stats(), public.admin_players(text, int), public.admin_messages(int),
      public.admin_delete_message(bigint), public.admin_ban(text, boolean, boolean),
      public.admin_clear_area(int, int, int, int), public.admin_unlock_area(int, int, int, int),
      public.admin_rollback(timestamptz), public.admin_settings(jsonb), public.admin_word(text, boolean),
      public.get_board(), public.get_credits()
    to service_role;
  end if;
end $$;

-- ------------------------------------------- sending the New Year wish --
--
-- 1. Make VAPID keys:   npx web-push generate-vapid-keys
--    Public key  -> website/easteregg/config.js (vapidPublicKey)
-- 2. Deploy the sender: supabase functions deploy new-year-push --no-verify-jwt
--    supabase secrets set VAPID_PUBLIC_KEY=... VAPID_PRIVATE_KEY=... PUSH_SECRET=<long random string>
-- 3. Try it on yourself first:
--    curl -X POST https://<project>.supabase.co/functions/v1/new-year-push \
--         -H "x-push-secret: <PUSH_SECRET>" -d '{"only": "your_name"}'
-- 4. Schedule it for 00:00 IST on 1 January (18:30 UTC on 31 December).
--    Turn on the pg_cron and pg_net extensions (Database -> Extensions), then:
--
--   select cron.schedule('new-year-push', '30 18 31 12 *', $job$
--     select net.http_post(
--       url := 'https://<project>.supabase.co/functions/v1/new-year-push',
--       headers := jsonb_build_object('x-push-secret', '<PUSH_SECRET>', 'content-type', 'application/json'),
--       body := '{}'::jsonb);
--   $job$);
--
--   Afterwards: select cron.unschedule('new-year-push');

-- --------------------------------------------------------- maintenance --
--
-- Roll the board back to how it looked at a given time (run in SQL Editor):
--
--   begin;
--   delete from public.pixels;
--   insert into public.pixels (x, y, color, username, updated_at)
--   select distinct on (x, y) x, y, color, username, placed_at
--   from public.pixel_log
--   where placed_at <= '2026-12-24 18:00+05:30'
--   order by x, y, placed_at desc;
--   commit;
--
-- Visitors pick the rollback up on their next page load.
--
-- Credits for the README once the canvas freezes:
--   select username, pixels_placed from public.players
--   where pixels_placed > 0 and not banned order by pixels_placed desc;


-- ------------------------------------------------- batched pixel updates --
-- Sending every pixel to every visitor costs (pixels x visitors) realtime
-- messages. Instead a trigger notes which squares changed, and a job every
-- 2 seconds sends everything new as one broadcast on the 'party' channel.
-- Nothing changed: nothing is sent. If the job can't start (no pg_cron or no
-- realtime.send), pixels keep going out one by one, so the board stays live.

create table if not exists public.pixel_changes (
  id bigserial primary key,
  x  smallint not null,
  y  smallint not null
);
alter table public.pixel_changes enable row level security;   -- no policies: nobody reads it directly
revoke all on public.pixel_changes from anon, authenticated;

create or replace function public._note_pixel_change()
returns trigger
language plpgsql security definer set search_path = public
as $$
begin
  if tg_op = 'DELETE' then insert into pixel_changes (x, y) values (old.x, old.y);
  else insert into pixel_changes (x, y) values (new.x, new.y);
  end if;
  return null;
end $$;
revoke all on function public._note_pixel_change() from public, anon, authenticated;

drop trigger if exists pixels_note_change on public.pixels;
create trigger pixels_note_change after insert or update or delete on public.pixels
  for each row execute function public._note_pixel_change();

-- Sends one batch: [[x, y, colour or -1 if cleared, painter], ...]. A huge
-- change (an admin clear or roll-back) sends {"resync": true} instead.
create or replace function public.flush_pixel_changes()
returns int
language plpgsql security definer set search_path = public
as $$
declare
  v_max bigint;
  v_n int;
  v_cells jsonb;
begin
  select max(id) into v_max from pixel_changes;
  if v_max is null then return 0; end if;                    -- nothing new: send nothing
  if not pg_try_advisory_xact_lock(727027) then return 0; end if;
  select count(*) into v_n from (select distinct x, y from pixel_changes where id <= v_max) d;
  if v_n > 2000 then
    perform realtime.send(jsonb_build_object('resync', true), 'px', 'party', true);
    perform realtime.send(jsonb_build_object('resync', true), 'px', 'party', false);
  else
    select coalesce(jsonb_agg(jsonb_build_array(c.x, c.y, coalesce(p.color, -1), p.username)), '[]'::jsonb)
      into v_cells
      from (select distinct x, y from pixel_changes where id <= v_max) c
      left join pixels p on p.x = c.x and p.y = c.y;
    -- the private channel (everyone, once the policies below exist) and the
    -- open one (pages that fell back to it)
    perform realtime.send(jsonb_build_object('c', v_cells), 'px', 'party', true);
    perform realtime.send(jsonb_build_object('c', v_cells), 'px', 'party', false);
  end if;
  delete from pixel_changes where id <= v_max;
  return v_n;
end $$;
revoke all on function public.flush_pixel_changes() from public, anon, authenticated;

-- Start the job. Only once it's running do pixels stop going out one by one.
do $$
begin
  begin
    create extension if not exists pg_cron;
    if to_regprocedure('realtime.send(jsonb,text,text,boolean)') is null then
      raise exception 'realtime.send is missing';
    end if;
    perform cron.schedule('pixel-flush', '2 seconds', 'select public.flush_pixel_changes()');
    perform cron.schedule('pixel-flush-tidy', '17 * * * *',
      'delete from cron.job_run_details where end_time < now() - interval ''1 hour''');
    if exists (select 1 from pg_publication_tables
               where pubname = 'supabase_realtime' and tablename = 'pixels') then
      alter publication supabase_realtime drop table public.pixels;
    end if;
    raise notice 'Batched pixel updates are ON (every 2 seconds).';
  exception when others then
    raise warning 'Batched pixel updates are OFF (%). Pixels keep going out one by one.', sqlerrm;
    if not exists (select 1 from pg_publication_tables
                   where pubname = 'supabase_realtime' and tablename = 'pixels') then
      alter publication supabase_realtime add table public.pixels;
    end if;
  end;
end $$;


-- ------------------------------------------------------ locked live channel --
-- Visitors join the 'party' channel as a private channel. These rules let
-- them listen and share who's online, but not broadcast: only the database
-- (realtime.send above) can send pixel updates, so nobody can flash fake
-- pixels or "reload" spam onto everyone's screen.
do $$
begin
  if to_regclass('realtime.messages') is null then
    raise notice 'No realtime.messages table here: skipping the live channel rules.';
    return;
  end if;
  execute 'drop policy if exists "party: listen" on realtime.messages';
  execute $p$create policy "party: listen" on realtime.messages for select to anon, authenticated
           using (realtime.topic() = 'party')$p$;
  execute 'drop policy if exists "party: share who is online" on realtime.messages';
  execute $p$create policy "party: share who is online" on realtime.messages for insert to anon, authenticated
           with check (realtime.topic() = 'party' and realtime.messages.extension = 'presence')$p$;
  raise notice 'Live channel locked: visitors can listen and share presence, only the database broadcasts.';
exception when others then
  raise warning 'Live channel rules not applied (%). Pages keep using the open channel.', sqlerrm;
end $$;
