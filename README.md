# Coffee Ride Scheduler Bot ☕🚲

A Telegram bot for the **Novi Sadski Biciklisti** group. Once a week, at a time you
choose, it posts a generated **7-day weather forecast image for Novi Sad** and then a
**poll** asking when to go for coffee. The poll auto-closes after 24 hours (results stay
visible).

Code lives on GitHub, runs on **Railway** as a scheduled (cron) job.

![preview](docs/preview.png)

---

## What it posts

1. **Forecast image** — 7 days, each split into **Night / Morning / Day / Evening**, showing:
   - temperature (°C, color-coded)
   - conditions (drawn icons: sun, moon, clouds, rain, snow, fog, thunder)
   - precipitation (mm)
   - wind gusts (m/s)

   Data comes from [Open-Meteo](https://open-meteo.com/) (free, no API key). The image is
   drawn with Pillow — no headless browser needed.

2. **Poll** — right after the image:
   - Question: *«Когда кафа? Можно выбрать несколько вариантов»* (configurable)
   - **Non-anonymous** → voters' names are visible
   - **Multiple answers allowed**
   - **Re-voting allowed** (default Telegram behaviour for regular polls)
   - One option per upcoming day (`Пн 22 июн`, `Вт 23 июн`, …)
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

Railway cron runs in **UTC** and can't follow daylight-saving time. To keep "Monday 09:00
**Belgrade**" correct year-round, the cron fires **every hour** and the bot decides what to do:

- It posts **only** when the local (`TIMEZONE`) time matches `POST_WEEKDAY` + `POST_HOUR`,
  and only once per ISO week (dedup via the state DB).
- On **every** run it also closes any poll older than `POLL_OPEN_HOURS`.

Change the schedule any time by editing the `POST_WEEKDAY` / `POST_HOUR` env vars — no need to
touch Railway's cron expression.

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
3. Railway reads `railway.json` (cron `0 * * * *`, start `python -m bot tick`) and
   `nixpacks.toml` (installs DejaVu fonts).
4. **Variables** — set at least:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `DATA_DIR=/data`
   - (optional) `POST_WEEKDAY`, `POST_HOUR`, `POLL_QUESTION`, etc. — see `.env.example`.
5. **Add a Volume** (Service → *Settings → Volumes*) mounted at **`/data`**. This keeps the
   weekly-dedup and open-poll state between cron runs so the 24h close works.

That's it. Every hour Railway runs the job; it stays quiet until your scheduled slot, posts,
then later closes the poll.

> **Test it immediately:** in Railway, run a one-off `python -m bot post` (or change
> `startCommand` temporarily) to force a post without waiting for the schedule.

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
| `POLL_LANG` | `ru` | language of day options (`ru`/`en`/`sr`) |
| `POLL_OPTIONS` | *(auto: next 7 days)* | comma-separated custom options (overrides auto) |
| `POLL_OPEN_HOURS` | `24` | hours before the bot closes the poll |
| `IMAGE_LANG` | `en` | image label language (`en`/`ru`/`sr`) |
| `DATA_DIR` | `./data` | where the SQLite state file lives (use `/data` on Railway) |

---

## Commands

```bash
python -m bot tick        # hourly job: post if scheduled + close due polls (Railway uses this)
python -m bot post        # force a post into TELEGRAM_CHAT_ID now (CLI)
python -m bot listen      # interactive: respond to /forecast etc. in chat (manual testing)
python -m bot close-due   # close any polls past POLL_OPEN_HOURS now
python -m bot preview          # render the live forecast image to forecast_preview.png
python -m bot preview --sample # render from built-in sample data (no network)
```

## Testing manually from a Telegram group

Run the bot in **listen** mode and trigger it with commands — handy for a throwaway test group
before going live:

```bash
python -m bot listen
```

Then in the chat (the bot must be a member; in groups make it admin or use `/cmd@YourBot`):

| Command | What it does |
|---|---|
| `/forecast` | Builds and posts the forecast image **+ poll into that same chat** |
| `/closepoll` | Closes any poll past `POLL_OPEN_HOURS` now |
| `/ping` | Replies `pong` (health check) |
| `/help` | Lists commands |

Because the post lands in **the chat the command came from**, you can test freely in a test
group without touching your production group. Restrict who may trigger it with
`ADMIN_USER_IDS` (comma-separated user IDs); leave it empty to allow anyone in the chat.

`listen` is a long-running process meant for testing — production posting is the scheduled
`tick` cron. You can run `listen` locally, or temporarily set Railway's `startCommand` to
`python -m bot listen` (and remove `cronSchedule`) on a separate test service if you want it
always reachable.

## Local development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in token + chat id
python -m bot preview --sample   # see the image without any secrets
python -m bot post               # post for real once .env is filled
```
