"""Infrastructure as code, replacing the deprecated railway.json (Config as
Code stops working 2026-12-01).

Keys are passed to Railway verbatim, so they use the graph's own camelCase
spelling — a snake_case name is silently written as a NEW field and blanks the
real one. `railway config plan` shows that as a destructive change; read it.

Two settings here are load-bearing and easy to lose:
  * cronSchedule — the bot is NOT a long-running service. Each run drains the
    Telegram update queue, does its work and exits. Without the schedule
    nothing ever runs it.
  * the volume at /data — the SQLite file holds the recorded votes, the
    getUpdates read offset and unfinished work. The container is recreated
    between runs, so without the volume every run starts blank.
"""
from railway_sdk import define_railway, github, preserve, project, service, volume


@define_railway
def main(ctx=None):
    bot_volume = volume(
        "novi-sadski-biciklisti-coffee-ride-scheduler-bot-volume",
        alerts={"usage": {"80": {}, "95": {}, "100": {}}},
        allowOnlineResize=True,
        region="sfo",
        sizeMB=5000,
    )

    bot = service(
        "Novi-Sadski-Biciklisti-Coffee-Ride-Scheduler-Bot",
        source=github(
            "nkonovalov1990/Novi-Sadski-Biciklisti-Coffee-Ride-Scheduler-Bot",
            # wait for the GitHub Actions test run; a red build is not deployed
            checkSuites=True,
        ),
        build={"builder": "NIXPACKS"},
        deploy={
            "startCommand": "python -m bot tick",
            # Railway's floor: scheduled runs must be at least 5 minutes apart
            "cronSchedule": "*/5 * * * *",
            # a cron run that finished must not be restarted into a loop
            "restartPolicyType": "NEVER",
        },
        replicas={"sfo": 1},
        networking={"privateNetworkEndpoint": "novi-sadski-biciklisti-coffee-ri"},
        volumeMounts={"/data": bot_volume},
        # preserve() keeps the values that already exist in Railway; no secret is
        # written into this file
        env={
            "ADMIN_USER_IDS": preserve(),
            "CALENDAR_REPO": preserve(),
            "CALENDAR_TOKEN": preserve(),
            "CITY_NAME": preserve(),
            "DATA_DIR": preserve(),
            "IMAGE_LANG": preserve(),
            "LATITUDE": preserve(),
            "LONGITUDE": preserve(),
            # not read by the code; kept so applying this file does not delete it
            "POLL_LANG": preserve(),
            "POLL_OPEN_HOURS": preserve(),
            "POLL_QUESTION": preserve(),
            "POST_HOUR": preserve(),
            "POST_WEEKDAY": preserve(),
            "TELEGRAM_BOT_TOKEN": preserve(),
            "TELEGRAM_CHAT_ID": preserve(),
            "TIMEZONE": preserve(),
        },
    )

    return project("coffee-ride-bot", resources=[bot, bot_volume])
