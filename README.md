# Coffee Ride Scheduler Bot ☕🚲

A Telegram bot for the **Novi Sadski Biciklisti** group. Once a week, at a time you
choose, it posts a **7-day morning weather forecast for Novi Sad** as a monospace text
message, then a **poll** asking when to go for coffee. The poll auto-closes after 24 hours
(results stay visible).

It also responds to chat commands (`/weather`, `/table`, `/poll`) so you can
trigger things on demand. Code lives on GitHub, runs on **Railway** as an always-on service.

---

## What it posts

1. **Forecast (table)** — a rich-message `<table>` (Bot API 10.1) with a row per day: weekday,
   the **morning** (09:00–11:00) condition icon, then temperature, precipitation and wind
   gusts, each a right-aligned number next to a bar of `|` marks:

   ```
          °C        мм       м/с
    📅    🌡️        💧        💨
    Пн ⛅  +30 |||||||  0,0        1 |
    Вт ⛅  +27 ||||     1,0 |      2 ||
    Ср 🌦️ +28 |||||    2,0 ||     3 |||
    Чт 🌦️ +24 |        3,0 |||    4 ||||
   ```

   Each unit label sits over its number and shares its right alignment; the tally column
   beside it has an empty heading (no `colspan`, so heading and value always line up).

   **Temperature and wind** are compared within the week: one mark for the coldest/calmest
   morning, five for the warmest/windiest, everything between spread evenly and rounded.
   Absolute bars fail for both — 30 °C is not "30 units of warm", and one mark per m/s pins
   every ordinary breeze to the cap.

   **Rain** uses an absolute scale instead: one mark per whole millimetre, nothing below 1 mm.
   Relative scaling misreports it — a week whose wettest morning is 0,3 mm would be drawn as a
   downpour purely because that was its maximum.

   Bars are capped at `MAX_TALLY` (5) marks, since a table column stretches to its widest cell;
   past the cap the number beside the bar carries the detail. When every value in a relative
   column is equal they are all the minimum, so they all get one mark.

   If `sendRichMessage` ever fails, the bot falls back to a monospace `<pre>` text view
   (`render_morning_text`, also what `/weather` posts) so the weekly message — and the poll
   that follows it — still goes out.

2. **Poll** — right after the forecast:
   - Question: *«Когда кафа? Можно выбрать несколько вариантов»* (configurable)
   - **Non-anonymous** → voters' names are visible
   - **Multiple answers allowed**
   - **Re-voting allowed** (default Telegram behaviour for regular polls)
   - Fixed options: **Вторник, Среда, Четверг, Пятница** (configurable via `POLL_OPTIONS`)
   - Results stay visible after the poll is closed.

3. **Coffee result** — on the **same day the poll was published** (Monday) at `COFFEE_HOUR`
   (default 20:00) the bot reads the vote counts, picks the winning day, and posts e.g.
   *«☕ Кофе во вторник»*. It does **not** wait for the next day.
   - Reading the result also **closes the poll** at that point (stopPoll returns the counts).
   - **Ties** are broken toward the **nearest** day.
   - If **nobody voted**, nothing is posted (the poll is still closed).
   - Disable with `COFFEE_ENABLED=false` — then the poll instead just auto-closes after
     `POLL_OPEN_HOURS` (24h) with no announcement. Works only while options are day names.
   - Can be cancelled for the week with `/cancel` (see [Chat commands](#chat-commands)).

---

## ⚠️ Two Telegram limitations you should know

Your spec asked for two things the Telegram **Bot API simply cannot do**:

1. **"Let voters add their own option."** Telegram polls do **not** support user-suggested
   options — there is no such flag in the app or the API. This bot uses a fixed option list
   (`POLL_OPTIONS`, default Вторник/Среда/Четверг/Пятница). Alternative: add a free-form
   `Other (write in comments 👇)` option and let people reply in the thread.
2. **24-hour auto-close.** The API's built-in auto-close (`open_period` / `close_date`) is
   capped at **600 seconds**. So a 24h close can't be set at creation time. Instead the bot
   **remembers the poll** and closes it on a later run once it's older than `POLL_OPEN_HOURS`.
   The always-on `serve` process checks once a minute, so it both posts weekly *and* reaps due
   polls. State lives in a small SQLite file (a Railway Volume keeps it across restarts).

---

## A note on tables

Since **Bot API 10.1** (June 2026) Telegram supports real tables via
[rich messages](https://core.telegram.org/bots/api#rich-messages). The `/table` command sends a
native `<table>` through the new `sendRichMessage` method — Telegram lays the columns out
itself, no monospace tricks. Built in `render_morning_rich_html()` in `bot/text_render.py`;
sent via `TelegramClient.send_rich_message()`.

The columns are weekday (`📅`), condition icon, then temperature, millimetres and wind gusts.
Each of those three pairs a right-aligned number with a **one-character gauge** built from the
eighth-block glyphs `▏▎▍▌▋▊▉█`, under a heading that stacks the icon over the unit
(`<br>`) and spans both cells (`colspan="2"`). A single glyph is used rather than a bar of
blocks because a table column stretches to its widest cell.

Temperature and wind gauges are scaled **within their own column for that week** — `▏` at the
week's lowest value, `█` at its highest — so they answer "which day is the warmest / windiest".
When every value in such a column is equal they are all the minimum, so they all get `▏`.

Rain uses an **absolute** scale instead (`RAIN_STEPS`: <0,5 · 1 · 2 · 3 · 5 · 8 · 12 mm and up),
because relative scaling misreports it — a week whose wettest morning is 0,3 mm would be drawn
as a downpour purely because that was its maximum. Zero gets no glyph at all.

`sendRichMessage` takes `chat_id` + a `rich_message` object (`InputRichMessage`) where exactly
one of `html` / `markdown` is set; we pass `html`. This is brand-new — if a client renders it
oddly, the plain `<pre>` text view (`/weather`) is the safe default.

---

## How scheduling works

The bot runs as **one always-on process** (`python -m bot serve`) that does two things at once:

- **Listens for commands** in chat (`/weather`, `/table`, `/poll`, …) and replies instantly.
- **Watches the schedule**: once an hour it checks the local (`TIMEZONE`) time and posts the
  weekly forecast + poll when `weekday == POST_WEEKDAY` and `hour >= POST_HOUR` (once per ISO
  week, dedup via the state DB), and closes any poll older than `POLL_OPEN_HOURS`.

The `hour >= POST_HOUR` condition (rather than `== `) means that if the bot was down at the
exact hour, it still catches up later the same day — the weekly dedup guarantees a single post.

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
   photos and polls; also grant **"Delete messages"** so it can clean up command messages).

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

> **Test immediately:** send `/weather` or `/table` in any chat the bot is in — the full
> weekly post (forecast + poll) is only ever made by the schedule.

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
| `COFFEE_ENABLED` | `true` | announce the winning day after the poll closes |
| `COFFEE_HOUR` | `20` | hour of day to post the «Кофе во …» message |
| `IMAGE_LANG` | `ru` | forecast language: weekdays, units, labels (`ru`/`en`/`sr`) |
| `DATA_DIR` | `./data` | where the SQLite state file lives (use `/data` on Railway) |
| `ADMIN_USER_IDS` | *(empty)* | user IDs allowed to run commands; empty = group admins (dynamic) |

---

## Chat commands

Once the bot is running (`serve`), send these in any chat it's a member of (in groups make it
admin, or use `/cmd@YourBot`). Posts land in **the chat the command came from**, so a test group
stays isolated from your production chat:

| Command | What it does |
|---|---|
| `/weather` | **Only** the forecast text |
| `/table` | Native **table** view (real `<table>` via `sendRichMessage`, test) |
| `/poll` | **Only** an example coffee poll (for testing) |
| `/closepoll` | Close **this chat's** poll now and announce the winner (test) |
| `/cancel` | Cancel this week's coffee — the result isn't published (see below) |
| `/chatid` | Replies with the chat's id (handy for `TELEGRAM_CHAT_ID`) |
| `/ping` | Replies `pong` |
| `/help` | Lists commands |

**Commands only ever act on the chat they came from**, and a `/cmd@OtherBot` addressed to
another bot is ignored outright — not run, not deleted.

**Commands are admin-only.** With `ADMIN_USER_IDS` set (comma-separated user IDs), only those
users may run commands. With it empty (the default), the bot checks whether the sender is an
**administrator of that group** (via `getChatAdministrators`, cached for 10 minutes) — so the
right to command the bot follows group adminship automatically. Private chats with the bot are
always allowed (posts go only to that chat). Commands from non-admins are **silently ignored**
(no reply) — and their command message is **deleted** as well.

The bot **deletes every recognized command message** (authorized or not) to keep the chat
tidy. In groups this requires the bot to be an **admin with the "Delete messages" permission**
(`can_delete_messages`); without it the command still works, the message just isn't removed.

**Cancelling a week** — `/cancel` (the full name `/cancel-publication-of-voting-results` also
works as typed text) cancels the current week's coffee: it **silently** closes the poll so the
Monday-20:00 result **isn't published** (no public notice is sent). Run again → «уже отменён»;
no poll this week → «нет активного опроса». Note: if the result was already published, cancelling
can't unsend it. Telegram's command menu only lists names ≤32 chars made of `a-z0-9_`, so the
long hyphenated name can't autocomplete — `/cancel` is the menu entry.

## CLI commands

```bash
python -m bot serve       # always-on: chat commands + weekly schedule (Railway uses this)
python -m bot tick        # one-shot scheduled pass (for a cron deployment instead of serve)
python -m bot post        # force a post into TELEGRAM_CHAT_ID now
python -m bot close-due   # close any polls past POLL_OPEN_HOURS now
python -m bot preview --text    # print the text forecast message to stdout
python -m bot preview --table   # print the rich-message <table> HTML to stdout
python -m bot preview           # render the (legacy) PNG image to forecast_preview.png
python -m bot preview --sample  # any of the above with built-in data (no network)
```

## Local development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in token (chat id optional for command testing)
python -m bot preview --sample --text   # see the message without any secrets
python -m bot serve                     # run the bot, then send /weather in your test chat
```

Run `serve` locally and the bot will answer your commands in Telegram while your laptop is on —
good for a quick test before deploying to Railway for 24/7.
