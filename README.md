# Coffee Ride Scheduler Bot ☕🚲

A Telegram bot for the **Novi Sadski Biciklisti** group. Once a week, at a time you
choose, it posts a **7-day morning weather forecast for Novi Sad** as a monospace text
message, then **two polls**: when to go for coffee, and where. Both are read the same
evening and the outcome is posted as one message (results stay visible).

It also responds to chat commands (`/weather`, `/table`, `/poll`) so you can
trigger things on demand. Code lives on GitHub, runs on **Railway** as an always-on service.

---

## What it posts

1. **Forecast (table)** — a rich-message `<table>` (Bot API 10.1) with a row per day: weekday,
   the **morning** (09:00–11:00) condition icon, then temperature, precipitation and wind
   gusts as bare right-aligned numbers:

   ```
    📅     °C     мм    м/с
           🌡️     💧     💨
    Пн ⛅  +30    0,0      1
    Вт ⛅  +27    1,0      2
    Ср 🌦️ +28    2,0      3
    Чт 🌦️ +24    3,0      4
   ```

   Each unit label sits over its number and shares its right alignment. A value the forecast
   did not provide is shown as `—`, never as a zero.

   If `sendRichMessage` ever fails, the bot falls back to a monospace `<pre>` text view
   (`render_morning_text`, also what `/weather` posts) so the weekly message — and the polls
   that follow it — still goes out.

2. **Two polls** — right after the forecast, in this order. Both are **non-anonymous** (so
   voters' names are visible — and so the bot can tell who voted for what), allow **multiple
   answers**, and allow **re-voting**. Results stay visible after closing.

   | | Question | Options |
   |---|---|---|
   | **When** | *«Когда кафа?…»* (`POLL_QUESTION`) | fixed: **Вторник, Среда, Четверг, Пятница** (`POLL_OPTIONS`) |
   | **Where** | *«Где кафа?…»* (`PLACE_QUESTION`) | **Рибарско острво**, **Футошки Парк**, **Дечје игралиште код Градске плаже «Штранд»** (`PLACE_OPTIONS`) — and voters may **add their own** |

   The "where" poll sets `allow_adding_options`, so anyone can append a place that wasn't on
   the list. The "when" poll does not — the four days are deliberate.

3. **Result** — on the **same day the polls were published** (Monday) at `COFFEE_HOUR`
   (default 20:00) the bot closes both polls and posts one message:

   ```
   ☕ Кофе во вторник
   📍 Футошки Парк

   Голоса тех, кто выбрал вторник:
   • Футошки Парк — 4
   • Рибарско острво — 2
   ```

   It does **not** wait for the next day.
   - The **winning day** comes from Telegram's own vote counts. **Ties** go to the **nearest** day.
   - The **place** is counted **only among the people who voted for the winning day** — whoever
     picked Wednesday has no say in where the Tuesday ride goes. Ties go to whichever place
     appears first in the poll.
   - If nobody in that group voted on a place, the message says *«Место не выбрали»* instead.
   - If **nobody voted at all**, nothing is posted (both polls are still closed).
   - Disable with `COFFEE_ENABLED=false` — then the polls just auto-close after
     `POLL_OPEN_HOURS` (24h) with no announcement. Works only while options are day names.
   - Can be cancelled for the week with `/cancel` (see [Chat commands](#chat-commands)).

---

## How the "who voted for what" part works

Telegram's `stopPoll` returns only **counts per option** — no identities. The only source of
per-voter information is the **`poll_answer` update**, which Telegram sends for non-anonymous
polls the bot itself created. So the bot:

- subscribes to `poll_answer` (and `poll`) updates in `getUpdates`;
- records each voter's **current** selection in SQLite, keyed by **persistent option id** —
  the 0-based `option_ids` shift as soon as somebody adds an option, so they are unusable;
- records option **texts** from the `sendPoll` reply and refreshes them from `poll` updates,
  since an added option's text can't be known in advance;
- at `COFFEE_HOUR`, intersects the two sets and renders the result.

**The caveat worth knowing:** `poll_answer` updates only arrive while the process is running.
Telegram retains undelivered updates for about 24 hours, so a restart or short outage is fine,
but if the bot is down for a long stretch on poll day, votes cast in that window still count
toward the **day** (Telegram's own counts are authoritative there) while being invisible to the
**place** tally. There is no API to read a poll's ballots after the fact.

This also makes the Railway **Volume** load-bearing: ballots live only in that SQLite file.

> Two limits that *used* to shape this design are gone as of Bot API 10.x: polls now support
> `allow_adding_options`, and `open_period` reaches ~30 days rather than 600 seconds. The bot
> still closes polls itself, because it needs the counts at a specific hour.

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
  weekly forecast + polls when `weekday == POST_WEEKDAY` and `hour >= POST_HOUR` (once per ISO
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
   - (optional) `POST_WEEKDAY`, `POST_HOUR`, `POLL_QUESTION`, `PLACE_OPTIONS`,
     `ADMIN_USER_IDS`, … — see `.env.example`.
5. **Add a Volume** (Service → *Settings → Volumes*) mounted at **`/data`**. This keeps the
   weekly-dedup, open polls **and the recorded ballots** across restarts. Without it a redeploy
   on poll day loses who voted for what, and the location result degrades to «место не выбрали».

That's it — the bot stays up, answers commands, and posts on schedule.

> **Test immediately:** send `/weather` or `/table` in any chat the bot is in — the full
> weekly post (forecast + both polls) is only ever made by the schedule.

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
| `PLACE_QUESTION` | *Где кафа?…* | title of the location poll |
| `PLACE_OPTIONS` | *Рибарско острво, Футошки Парк, Дечје игралиште…* | comma-separated starting options; voters can add more |
| `POLL_OPEN_HOURS` | `24` | hours before the bot closes the polls |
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
| `/poll` | **Only** the two polls — day and place (for testing) |
| `/closepoll` | Close **this chat's** polls now and announce the result (test) |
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
