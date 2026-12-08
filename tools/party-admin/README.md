# Pixel Party admin

A moderation dashboard for the Pixel Party (`website/easteregg`). It lives
outside `website/`, so it is never deployed, and it refuses to run anywhere
but your own computer.

    cd tools/party-admin
    python3 -m http.server 8766 --bind 127.0.0.1

Open http://127.0.0.1:8766 and paste your Supabase project URL and the
**service role** key (Project Settings -> API). The key stays in that tab
only. Add the push secret too if you want to send notifications.
Open http://127.0.0.1:8766/?sample to try it with made-up data.

What you can do:

- See live numbers: players, painters in the last 24 h, pixels, chat, locks.
- Select an area of the board and clear it, or end its vote locks early.
- Roll the whole board back to a moment (after a raid).
- Ban a player, or ban them and put back every square they own; unban.
- Delete chat messages; add or remove blocked words.
- Change the rules mid-party: grow the board (16:9 steps, never shrink),
  pixels per person, refill time, daily cap range, votes to lock, and more.
  Every open page reloads by itself.
- Send yourself a test New Year wish, send a "come back" nudge (only to
  people idle for 2 days, at most 3 each, 3 days apart), or send the wish
  to everyone by hand.

Every admin function in the database can be called only with the service
role key; the public page can't reach them.
