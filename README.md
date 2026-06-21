# Coffee Ride Scheduler Bot ☕🚲

A Telegram bot for the **Novi Sadski Biciklisti** group. Once a week, at a time you
choose, it posts a generated **7-day weather forecast image for Novi Sad** and then a
**poll** asking when to go for coffee. The poll auto-closes after 24 hours (results stay
visible).

It also responds to chat commands (`/forecast`, `/weather`, `/poll`) so you can trigger things
on demand. Code lives on GitHub, runs on **Railway** as an always-on service.

![preview](docs/preview.png)

---

## What it posts

1. **Forecast image** — a grid with **one row per day** (top = first forecast day) and four
   columns for **Night / Morning / Day / Evening**. Each cell shows:
   - temperature (°C, color-coded)
   - conditions (drawn icons: sun, moon, clouds, rain, snow, fog, thunder)
   - precipitation (mm) 💧 and wind gusts (m/s)

   Posted on Monday (the default schedule), the rows run Monday → Sunday.

   Data comes from [Open-Meteo](https://open-meteo.com/) (free, no API key). The image is
   drawn with Pillow — no headless browser needed.

2. **Poll** — right after the image:
   - Question: *«Когда кафа? Можно выбрать несколько вариантов»* (configurable)
   - **Non-anonymous** → voters' names are visible
   - **Multiple answers allowed**
   - **Re-voting allowed** (default Telegram behaviour for regular polls)
   - Fixed options: **Вторник, Среда, Четверг, Пятница** (configurable via `POLL_OPTIONS`)
   - **Closed automatically after 24h**; results remain visible after closing

---

## ⚠️ Two Telegram limitations you should know

Your spec asked for two things the Telegram **Bot API simply cannot do**:

1. **"Let voters add their own option."** Telegram polls do **not** support user-suggested
   options — there is no such flag in the app or the API. Workarounds: pre-seed enough day
   options (what this bot does), or add a free-form `Other (write in comments 👇)` option and
   let people reply in the thread. Set custom options via `POLL_OPTIONS` if you want.
2. **24-hour auto-close.** The API's built-in auto-close (`open_period` / `close_date`) is
   capped at **600 seconds**. So a 24h close can't be set at creation time. Instead the bot
   **remembers the poll** and closes it on a later run once it's older than `POLL_OPEN_HOURS`.
   This is why the cron runs **hourly** (it both posts weekly *and* reaps due polls), and why
   it needs a small bit of persistent storage (a Railway Volume).

---

## How scheduling works

The bot runs as **one always-on process** (`python -m bot serve`) that does two things at once:

- **Listens for commands** in chat (`/forecast`, `/weather`, `/poll`, …) and replies instantly.
- **Watches the schedule**: once a minute it checks the local (`TIMEZONE`) time and posts the
  weekly forecast + poll when it matches `POST_WEEKDAY` + `POST_HOUR` (once per ISO week, dedup
  via the state DB), and closes any poll older than `POLL_OPEN_HOURS`.

Because the bot keeps its own clock in `TIMEZONE`, the schedule is **DST-safe** — "Monday 09:00
Belgrade" stays correct year-round. Change it any time via the `POST_WEEKDAY` / `POST_HOUR` env
vars.

> **Why always-on?** A Telegram bot only reacts to commands while a backend is running
> (long-polling or a webhook) — BotFather just registers the bot, it doesn't run your logic.
> So to have commands work anytime, the process must stay up. A long-poll loop is cheap (it
> mostly sleeps waiting on Telegram). If you'd rather not run anything 24/7, see
> [Cron-only alternative](#cron-only-alternative) below.

---

## Setup

### 1. Create the bot
1. Talk to [@BotFather](https://t.me/BotFather) → `/newbot` → copy the **token**.
2. Add the bot to your group and make it an **admin** (simplest way to guarantee it can post
   photos and polls).

### 2. Find the chat ID
1. Add the bot to the group and send any message there.
2. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser.
3. Find `"chat":{"id":-100…}` — that negative number is your `TELEGRAM_CHAT_ID`.

### 3. Deploy on Railway
1. Push this repo to GitHub.
2. On [Railway](https://railway.app): **New Project → Deploy from GitHub repo**.
3. Railway reads `railway.json` (start `python -m bot serve`) and `nixpacks.toml`
   (installs DejaVu fonts).
4. **Variables** — set at least:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `DATA_DIR=/data`
   - (optional) `POST_WEEKDAY`, `POST_HOUR`, `POLL_QUESTION`, `ADMIN_USER_IDS`, … — see `.env.example`.
5. **Add a Volume** (Service → *Settings → Volumes*) mounted at **`/data`**. This keeps the
   weekly-dedup and open-poll state across restarts so the 24h close survives a redeploy.

That's it — the bot stays up, answers commands, and posts on schedule.

> **Test immediately:** send `/forecast` in any chat the bot is in. No waiting for the schedule.

#### Cron-only alternative

If you don't want an always-on process (and don't need interactive commands), set the
`startCommand` to `python -m bot tick` and add a **Cron Schedule** of `0 * * * *` in the
service settings. The hourly job posts at your slot and closes due polls, but won't respond to
chat commands. The Volume is still required.

---

## Configuration

All via environment variables (see [`.env.example`](.env.example)):

| Variable | Default | Meaning |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | **required**, from BotFather |
| `TELEGRAM_CHAT_ID` | — | **required**, target group id |
| `LATITUDE` / `LONGITUDE` | `45.2671` / `19.8335` | location (Novi Sad) |
| `CITY_NAME` | `Novi Sad` | shown in the image title |
| `TIMEZONE` | `Europe/Belgrade` | schedule + forecast timezone |
| `POST_WEEKDAY` | `0` (Mon) | 0=Mon … 6=Sun |
| `POST_HOUR` | `9` | hour of day, 0–23 |
| `POLL_QUESTION` | *Когда кафа?…* | poll title |
| `POLL_OPTIONS` | *Вторник, Среда, Четверг, Пятница* | comma-separated answer options |
| `POLL_OPEN_HOURS` | `24` | hours before the bot closes the poll |
| `IMAGE_LANG` | `en` | image label language (`en`/`ru`/`sr`) |
| `DATA_DIR` | `./data` | where the SQLite state file lives (use `/data` on Railway) |
| `ADMIN_USER_IDS` | *(empty)* | comma-separated user IDs allowed to run commands; empty = anyone |

---

## Chat commands

Once the bot is running (`serve`), send these in any chat it's a member of (in groups make it
admin, or use `/cmd@YourBot`). Posts land in **the chat the command came from**, so a test group
stays isolated from your production chat:

| Command | What it does |
|---|---|
| `/forecast` | Forecast image **+ poll** (the full real post) |
| `/weather` | **Only** the forecast image |
| `/poll` | **Only** an example coffee poll (for testing) |
| `/closepoll` | Closes any poll past `POLL_OPEN_HOURS` now |
| `/chatid` | Replies with the chat's id (handy for `TELEGRAM_CHAT_ID`) |
| `/ping` | Replies `pong` |
| `/help` | Lists commands |

Restrict who may trigger commands with `ADMIN_USER_IDS` (comma-separated user IDs); leave empty
to allow anyone in the chat (fine for a private test group). `/chatid` is always allowed.

## CLI commands

```bash
python -m bot serve       # always-on: chat commands + weekly schedule (Railway uses this)
python -m bot tick        # one-shot scheduled pass (for a cron deployment instead of serve)
python -m bot post        # force a post into TELEGRAM_CHAT_ID now
python -m bot close-due   # close any polls past POLL_OPEN_HOURS now
python -m bot preview          # render the live forecast image to forecast_preview.png
python -m bot preview --sample # render from built-in sample data (no network)
```

## Local development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in token (chat id optional for command testing)
python -m bot preview --sample   # see the image without any secrets
python -m bot serve              # run the bot, then send /forecast in your test chat
```

Run `serve` locally and the bot will answer your commands in Telegram while your laptop is on —
good for a quick test before deploying to Railway for 24/7.
