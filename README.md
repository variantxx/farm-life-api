# Farm Life server

FastAPI in front of Supabase: Google sign-in, worlds, bag, market, adverts, live play and voice.

## Set up

1. **Supabase.** Create a project. Open the SQL Editor, paste in `supabase/schema.sql` and run it.
2. **Google.** In the Google Cloud console create an OAuth client of type *Web application*. Its redirect address is
   `https://<your-project>.supabase.co/auth/v1/callback`. Put its ID and secret in Supabase under
   *Authentication > Sign In / Providers > Google*.
3. **Redirect.** In Supabase, *Authentication > URL Configuration*, add `<PUBLIC_URL>/auth/callback` to the redirect URLs.
4. **Settings.** Copy `.env.example` to `.env` and fill it in.
5. **Run.** Python 3.11 or newer:

       python -m venv .venv
       .venv/bin/pip install -r requirements.txt      (Windows: .venv\Scripts\pip)
       .venv/bin/python run.py

6. **Game.** In the `farm-life` folder copy `.env.example` to `.env` and set `SERVER_URL` to the same address as `PUBLIC_URL`.

Phones only accept `https` addresses in a release build, so the live server needs a certificate: a host that gives you
one, or a proxy such as Caddy in front. The proxy must let WebSockets through.

Run **one** process. Friends in a world meet in its memory; two processes would not see each other.

## On Render, free plan

1. Put `farm-life-server` in a GitHub repository. `.env` stays out of it.
2. On Render: *New > Web Service*, pick the repository and the *Free* instance type. If the server is in a subfolder,
   enter that folder as *Root Directory*.
3. Build command `pip install -r requirements.txt`, start command `python run.py`, health check path `/`.
4. Under *Environment* add the variables from `.env.example` with your own values, but leave out `HOST` and `PORT`:
   Render sets the port itself. `PUBLIC_URL` is the address Render gives you, such as `https://farm-life.onrender.com`.
5. Add `https://farm-life.onrender.com/auth/callback` (your address) to the redirect URLs in Supabase, and put the same
   address without `/auth/callback` in the game's `.env` as `SERVER_URL`.

A free server sleeps after 15 minutes without players and needs about a minute to get up. The game deals with that: it
starts waking the server during the logo, shows a waiting screen, and gives up after three minutes with a *Try again*
button. While somebody plays, the game sends a sign of life every minute so the server stays up. The numbers are at the
top of `scripts/online/server.gd` in the game (`WAKE_LIMIT` and below).

## Real adverts

`ADS_MODE=test` plays a five second stand-in. **Anybody can earn the bonus that way without an advert**, so change it before release:

1. In Godot, install *AdMob* by Poing Studios from the AssetLib, switch it on and set your AdMob app ID in its settings.
2. In AdMob make a *Rewarded* ad unit. Under server-side verification enter `<PUBLIC_URL>/ads/ssv`.
3. In `.env` set `ADS_MODE=admob` and `ADMOB_REWARDED_UNIT_ID`.

The bonus is only paid after Google itself tells this server that the advert was watched.

## Changing the game

- Prices of fish and wares: `app/catalog.py`. Money is in cents there.
- World price, bag size, starting money, players per world, advert bonus: `.env`.
- New things players can change in a world: allow their name in `STATE_KEY` in `app/hub.py`, then call
  `link.change("name", value)` in the game. Doors do this now.
- Do not change `island_plan.gd` or `island_shape.gd` once people have worlds: their islands would change too.
