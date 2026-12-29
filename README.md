# Coffee Ride Scheduler Bot ☕🚲

A Telegram bot for the **Novi Sadski Biciklisti** group. Once a week, at a time you
choose, it posts a **7-day morning weather forecast for Novi Sad** as a monospace text
message, then **two polls**: when to go for coffee, and where. Both are read the same
evening and the outcome is posted as one message (results stay visible).

Separately, `/antikafa_subota` and `/antikafa_nedelja` start an **antikafa** — an ad-hoc
Saturday or Sunday evening, with its own pinned poll and an hourly forecast.

It also responds to chat commands (`/weather`, `/table`, `/poll`) so you can
trigger things on demand — though not instantly, see [How scheduling works](#how-scheduling-works).
Code lives on GitHub, runs on **Railway** as a **cron job that runs every 5 minutes** — there is no container
running around the clock.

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
   | **Where** | *«Где кафа?…»* (`PLACE_QUESTION`) | **Рибарско острво**, **Футошки Парк**, **Дечје игралиште код Градске плаже «Штранд»**, **Официрска плажа**, **Шодрош**, **Лимански парк**, **Нови парк код СПЕНСа** (`PLACE_OPTIONS`) — and voters may **add their own** |

   The "where" poll sets `allow_adding_options`, so anyone can append a place that wasn't on
   the list. The "when" poll does not — the four days are deliberate.

   The **«Когда кафа?»** poll is **pinned when it is posted, with a notification to every
   member**, so nobody has to scroll to find what they are voting on. It is unpinned when the
   poll closes.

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
   - The message is **pinned, with a notification to every member**, and stays pinned until the
     **end of the day the coffee actually happens** — pinned on Monday evening, unpinned once
     Tuesday is over — so it is still at the top of the chat on the morning of the ride. The
     scheduled run does the unpinning.
   - The **winning day** comes from Telegram's own vote counts. A **tie** is settled by lot — a
     coin for two days, a die for three or more — and the message says so.
   - The **place** is counted **only among the people who voted for the winning day** — whoever
     picked Wednesday has no say in where the Tuesday ride goes. A tie between places is settled
     by lot the same way, and announced.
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

**The caveat worth knowing:** voting in a published poll does **not** need the bot to be
running — Telegram queues the `poll_answer` updates and the next scheduled run collects them.
Telegram retains undelivered updates for only about 24 hours. A 5-minute interval is
comfortably inside that, but after a long outage (a failing deploy, a lost token) individual
vote records can be **unrecoverable**: votes cast in the lost window still count toward the
**day** (Telegram's own counts are authoritative there) while being invisible to the **place**
tally. There is no API to read a poll's ballots after the fact, and nothing here promises to
recover them.

This also makes the Railway **Volume** load-bearing: ballots live only in that SQLite file,
and the container is destroyed and recreated between runs.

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

In production the bot is **not** a running process. Railway starts a container every 5 minutes
(`python -m bot tick`, cron `*/5 * * * *`); the run does one bounded pass and exits. Five
minutes is Railway's floor, not an arbitrary choice: it requires scheduled runs to be at least
5 minutes apart in UTC, and that rule applies to every pair of runs, including across the hour
boundary — so `*/5` is valid but `*/7` is not, because 10:56 → 11:00 is only 4 minutes. Don't
"optimise" it to every minute. In order, one run:

1. **Takes an exclusive lease**, so two overlapping runs cannot both act.
2. **Drains the queued Telegram updates** with repeated short `getUpdates` calls — no long
   polling — persisting each update and the read offset *before* confirming them back to
   Telegram, so nothing is confirmed away before it is safely stored.
3. **Applies them**: votes, poll state and chat commands (`/weather`, `/table`, `/poll`, …).
4. **Runs the schedule**: it checks the local (`TIMEZONE`) time and posts the weekly forecast
   + polls when `weekday == POST_WEEKDAY` and `hour >= POST_HOUR` (once per ISO week, dedup via
   the state DB), closes any poll older than `POLL_OPEN_HOURS`, publishes the coffee result,
   unpins the coffee and antikafa result messages once the day they announce is past, and
   retries any unpin Telegram refused earlier — a dropped unpin would otherwise leave a
   message pinned forever, since nothing else points at it.
5. **Exits.** It never sleeps waiting for the next run — that is Railway's job.

The `hour >= POST_HOUR` condition (rather than `== `) means that if a run was missed at the
exact hour, a later one still catches up the same day — the weekly dedup guarantees a single
post. The evening announcement works the same way, within a limit: a missed coffee result can
still be published automatically until **08:00 the next morning** (in `TIMEZONE`), and not
after. With runs every five minutes, the last ordinary slot before that boundary is **07:55**.

Because the bot keeps its own clock in `TIMEZONE` rather than using the container's local
clock, the schedule is **DST-safe** — "Monday 09:00 Belgrade" stays correct year-round. Change
it any time via the `POST_WEEKDAY` / `POST_HOUR` env vars.

**What this means in practice:**

- **Voting needs nothing running.** Votes queue up at Telegram and are collected on the next
  run (see [the caveat above](#how-the-who-voted-for-what-part-works)).
- **Chat commands are not instant.** `/weather`, `/cancel`, the antikafa commands and the rest
  are answered on the next *successful* run — normally up to about 5 minutes later, plus
  container start-up. Don't expect an immediate reply.
- **Telegram keeps undelivered updates for about 24 hours.** A 5-minute interval is comfortably
  inside that, but after a long outage individual vote records may be unrecoverable.
- **Each run has a finite time budget** (`TICK_BUDGET_SECONDS`, default 120). When it is spent
  the run saves its progress and exits rather than holding the container. This matters because
  Railway skips a scheduled run if the previous one is still going — an unbounded run would
  silently starve the schedule, so the budget must stay comfortably under the 5-minute interval.

> **Why not always-on?** A Telegram bot only reacts to anything while some backend asks
> Telegram for updates — BotFather just registers the bot, it doesn't run your logic. Instead
> of keeping that backend up 24/7, the bot lets Telegram hold the updates and collects them in
> one short batch every 5 minutes; that is what the ~24-hour retention makes safe. The cost is the
> reply delay above.

---

## Setup

### 1. Create the bot
1. Talk to [@BotFather](https://t.me/BotFather) → `/newbot` → copy the **token**.
2. Add the bot to your group and make it an **admin** (simplest way to guarantee it can post
   photos and polls; also grant **"Delete messages"** so it can clean up command messages,
   and **"Pin messages"** so it can pin the coffee day poll, the antikafa poll and both result
   messages — and unpin them again later).

### 2. Find the chat ID
1. Add the bot to the group and send any message there.
2. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser.
3. Find `"chat":{"id":-100…}` — that negative number is your `TELEGRAM_CHAT_ID`.

### 3. Deploy on Railway
1. Push this repo to GitHub.
2. On [Railway](https://railway.app): **New Project → Deploy from GitHub repo**.
3. Deployment settings live in [`.railway/railway.py`](.railway/railway.py) as
   **Infrastructure as Code**: start `python -m bot tick`, cron schedule `*/5 * * * *`, restart
   policy `NEVER` (a cron job that exits successfully must not be restarted into a loop),
   builder `NIXPACKS`, and the volume at
   `/data`. The service therefore runs every 5 minutes and exits; it does not stay up between
   runs.

   Unlike the old `railway.json`, this file is **not** read on every deploy — you apply it
   deliberately:

   ```bash
   pip install railway-sdk        # only needed to run the two commands below
   railway config plan            # safe: shows the diff, changes nothing
   railway config apply
   ```

   Read the plan before applying. Keys are passed to Railway verbatim, so they use the
   graph's own camelCase spelling: a snake_case name is silently written as a *new* field
   while the real one is blanked, which the plan reports as a destructive change.

   (`railway.json` was removed — Config as Code stops working on 2026-12-01.)
4. **Variables** — set at least:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `DATA_DIR=/data`
   - (optional) `POST_WEEKDAY`, `POST_HOUR`, `POLL_QUESTION`, `PLACE_OPTIONS`,
     `ADMIN_USER_IDS`, `TICK_BUDGET_SECONDS`, … — see `.env.example`.
5. **Add a Volume** (Service → *Settings → Volumes*) mounted at **`/data`**. This is
   **required, not optional**: the vote records, the update read-offset and any unfinished
   work all live in the SQLite file there, and the container is destroyed and recreated
   between runs. Without a volume every run starts from nothing — ballots are lost, the weekly
   dedup is forgotten, and the location result degrades to «место не выбрали».

   Setting `DATA_DIR=/data` does **not** by itself prove a volume is mounted there — the
   variable only tells the bot where to write. Check in the Railway UI that the volume exists
   and is attached to this service at `/data`.

That's it — Railway starts the bot every 5 minutes, it collects votes and commands, posts on
schedule and exits.

> **Checked on 2026-10-06** against the live Railway project: the service runs
> `python -m bot tick` on cron `*/5 * * * *` with restart policy `NEVER` and builder
> `NIXPACKS`, a 5 GB volume is mounted at `/data`, `DATA_DIR=/data`, `ADMIN_USER_IDS` is set,
> and a scheduled run was observed collecting queued updates and exiting cleanly. That was a
> point-in-time check of one environment — anyone deploying their own copy still has to
> confirm the same things for theirs.

> **Test:** send `/weather` or `/table` in any chat the bot is in and wait for the next run —
> the reply arrives on the next successful run, up to about 5 minutes later plus container
> start-up. The full weekly post (forecast + both polls) is only ever made by the schedule.

---

## The antikafa

A separate, **manual** flow for a Saturday or Sunday evening — nothing about it is on a
schedule. `/antikafa_subota` (or `/antikafa_nedelja`) posts three things, in the same order as
the weekly coffee post — forecast first, then the polls:

1. **The evening forecast** — the same table, but a row per clock hour from 18:00 to 23:00,
   headed *«Погода в субботу с 18:00 до 23:00»*. This step is **best effort**, and because it
   comes first a failure here happens before anything else is posted, rather than after the
   polls are already up.
2. **«Антикафа в субботу»** — one option, **Да**, with «+ Добавить ответ» on. This message is
   **pinned, with a notification to everyone**. Posting a new set first retires any unfinished
   one in that chat (closed and unpinned, silently).
3. **«Где антикафа?»** — Официрска плажа, Шодрош, and whatever people add.

The day is decided by the command, not by a vote — it is always the **nearest** Saturday or
Sunday, today included.

`/antikafa_itog` closes both polls, unpins the first, and posts the result — which is itself
**pinned, with a notification to everyone**, and unpinned by the scheduled run once the antikafa
evening's day has passed:

```
🍷 Антикафа в субботу
📍 Шодрош

Голоса тех, кто ответил «Да»:
• Шодрош — 5
• Официрска плажа — 2
```

Places are counted **only among the people who answered «Да»** — adding your own answer to the
first poll is not the same as saying you are in, so those voters don't get a say in where.
If nobody said «Да», the bot posts *«Никто не собрался — антикафы не будет»* instead.

The result is written to the database **before** it is sent, so if the message fails to go out,
running the command again finishes the job instead of losing the outcome with the ballots.

**Lifetime.** An antikafa set is exempt from the 24-hour reaper that closes the weekly polls —
it waits for `/antikafa_itog` however long that takes. It is not exempt forever: once its
evening is in the past, the scheduled run closes and unpins it silently, with no announcement.
`/cancel` is the coffee cancel and deliberately leaves the antikafa alone. It unpins
everything it closes, including a result message it has already published — cancelling is
silent, so leaving «Кофе во вторник» pinned all Tuesday would be worse than saying nothing.

---

## The calendar

People can subscribe to a public calendar on a phone or a computer. Every announced weekly
coffee becomes an event, 09:00–11:00 on the winning day, with the winning place as its
location. `/cancel` removes the event. Test polls and the antikafa are not included.

The bot has no web server, so it uploads `coffee.ics` to the **`gh-pages` branch** of this
repository, served by GitHub Pages. Railway deploys only `main`, so an upload does not
redeploy the bot. The repository has to stay public for Pages to work on a free plan. The upload happens at the end of a run and only
when the feed changed; a failure is logged and retried on the next run. The result message
links to the subscription page.

Setup:

1. Create a `gh-pages` branch with [`docs/calendar/index.html`](docs/calendar/index.html) in
   its root and enable Pages for it. Later edits to the page have to be copied there by hand.
2. Create a fine-grained GitHub token limited to this repository, permission
   *Contents: Read and write*. It can also change `main`, and therefore the deployed bot, so
   keep it only in Railway. When it expires, the log says «Calendar upload failed».
3. Set `CALENDAR_REPO` and `CALENDAR_TOKEN` in Railway.

Subscribers' apps decide how often to re-read the file. Google Calendar can take a day, so a
Tuesday coffee announced on Monday evening may reach it late; the chat stays the primary source.
Everything in the feed is public, including place names added by voters.

---

## Configuration

All via environment variables (see [`.env.example`](.env.example)):

| Variable | Default | Meaning |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | **required**, from BotFather |
| `TELEGRAM_CHAT_ID` | — | **required**, target group id |
| `LATITUDE` / `LONGITUDE` | `45.2671` / `19.8335` | location (Novi Sad) |
| `CITY_NAME` | `Novi Sad` | used in the logs only |
| `TIMEZONE` | `Europe/Belgrade` | schedule + forecast timezone |
| `POST_WEEKDAY` | `0` (Mon) | 0=Mon … 6=Sun |
| `POST_HOUR` | `9` | hour of day, 0–23 |
| `POLL_QUESTION` | *Когда кафа?…* | poll title |
| `POLL_OPTIONS` | *Вторник, Среда, Четверг, Пятница* | comma-separated answer options |
| `PLACE_QUESTION` | *Где кафа?…* | title of the location poll |
| `PLACE_OPTIONS` | *Рибарско острво, Футошки Парк, Дечје игралиште…, Официрска плажа, Шодрош, Лимански парк, Нови парк код СПЕНСа* | comma-separated starting options; voters can add more |
| `ANTIKAFA_OPTIONS` | *Да* | answers to the «Антикафа в субботу» poll; voters can add more |
| `ANTIKAFA_PLACE_QUESTION` | *Где антикафа?* | title of the antikafa location poll |
| `ANTIKAFA_PLACE_OPTIONS` | *Официрска плажа, Шодрош* | its starting options; voters can add more |
| `POLL_OPEN_HOURS` | `24` | hours before the bot closes the polls |
| `COFFEE_ENABLED` | `true` | announce the winning day after the poll closes |
| `COFFEE_HOUR` | `20` | hour of day to post the «Кофе во …» message |
| `IMAGE_LANG` | `ru` | forecast language: weekdays, units, labels (`ru`/`en`/`sr`) |
| `DATA_DIR` | `./data` | where the SQLite state file lives (use `/data` on Railway, **with a Volume mounted there**) |
| `TICK_BUDGET_SECONDS` | `120` | wall-clock budget for one run; when spent, the run saves its progress and exits rather than holding the container. Keep it well under the 5-minute interval — Railway skips a scheduled run while the previous one is still going |
| `CALENDAR_REPO` | *(empty)* | `owner/name` of the public repo whose `gh-pages` branch serves the [calendar](#the-calendar); empty = no calendar |
| `CALENDAR_TOKEN` | *(empty)* | GitHub token that may write to that repo only |
| `ADMIN_USER_IDS` | *(empty)* | user IDs allowed to run commands; empty = group admins (dynamic) |

---

## Chat commands

Send these in any chat the bot is a member of (in groups make it admin, or use `/cmd@YourBot`).
They are answered on the **next successful run** — normally up to about 5 minutes later,
plus container start-up — not instantly. Posts land in **the chat the command came from**, so a
test group stays isolated from your production chat:

| Command | What it does |
|---|---|
| `/weather` | **Only** the forecast text |
| `/table` | Native **table** view (real `<table>` via `sendRichMessage`, test) |
| `/poll` | **Only** the two polls — day and place (for testing). The day poll is **pinned with a notification to everyone**, exactly as in the weekly post — so testing it in the production group notifies every member |
| `/closepoll` | Close **this chat's** polls now and announce the result (test) |
| `/antikafa_subota` | Antikafa on the **nearest Saturday**: that evening's forecast + two polls |
| `/antikafa_nedelja` | The same for the **nearest Sunday** |
| `/antikafa_itog` | Close this chat's antikafa polls and post the result |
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
Monday-20:00 result **isn't published** (no public notice is sent). Like every command it only
takes effect on the next run, so send it well before `COFFEE_HOUR`. Run again → «уже отменён»;
no poll this week → «нет активного опроса». Note: if the result was already published, cancelling
can't unsend it. Telegram's command menu only lists names ≤32 chars made of `a-z0-9_`, so the
long hyphenated name can't autocomplete — `/cancel` is the menu entry.

## CLI commands

```bash
python -m bot tick        # one bounded run: updates + schedule, then exit (Railway cron uses this)
python -m bot post        # force a post into TELEGRAM_CHAT_ID now
python -m bot close-due   # close any polls past POLL_OPEN_HOURS now
python -m bot preview           # print the text forecast message to stdout (same as --text)
python -m bot preview --table   # print the rich-message <table> HTML to stdout
python -m bot preview --sample  # either of the above with built-in data (no network)
```

## Tests

```bash
python tests/run_all.py
```

No pytest and no network. Every test builds a temporary SQLite file and a fake
Telegram client, so nothing reaches a real chat and no real database is touched.
Three suites: `tests/test_flow.py` covers the weekly coffee pair, the antikafa set,
pinning and the renderers; `tests/test_tick.py` covers the scheduled-run architecture —
the update queue and its offset, leases, the 08:00 recovery window, recovering a
result from stored counts, cancelling a whole week, command authorisation and
migrating an old database; `tests/test_calendar.py` covers the calendar feed.

GitHub Actions runs the same suite on every push and pull request
([`.github/workflows/tests.yml`](.github/workflows/tests.yml)), and Railway waits for it
(`checkSuites=True` in `.railway/railway.py`): a red build is not deployed.

What they do **not** cover: they exercise this code against a fake, not against
Telegram or Railway. Anything that depends on the live service — the volume, the
cron schedule, whether Telegram accepts a particular request — has to be checked
there.

---

## Local development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in token (chat id optional for command testing)
python -m bot preview --sample   # see the message without any secrets
python -m bot tick               # one run: answers commands queued in your test chat, then exits
```

> **Use a separate test bot for anything that talks to Telegram.** Telegram hands each update
> to whoever asks first. A local `tick`, `post` or `close-due` run with the production token
> takes the queued votes and commands into your laptop's database, and the production run on
> Railway never sees them — the place tally then silently misses those votes.
