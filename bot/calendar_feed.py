"""The public calendar: an .ics file of announced coffees that people subscribe to.

The bot has no web server, so the file lives in the gh-pages branch of a public
GitHub repository, served by GitHub Pages. The feed is rendered from the database on
every run and uploaded only when it changed, which makes retries and /cancel
work by themselves: whatever is not in the database is not in the feed.
"""
from __future__ import annotations

import base64
import html
import logging
import os
import zlib
from datetime import datetime, time as clock, timezone

import requests

from . import i18n
from .store import Store

log = logging.getLogger("bot.calendar")

FILE = "coffee.ics"
BRANCH = "gh-pages"      # never main: a push there redeploys the bot
START, END = clock(9), clock(11)     # the same morning the forecast describes


def _repo() -> str:
    """'owner/name' of the public repository, or '' when the calendar is off."""
    repo = os.environ.get("CALENDAR_REPO", "").strip()
    token = os.environ.get("CALENDAR_TOKEN", "").strip()
    return repo if token and repo.count("/") == 1 else ""


def link_line(lang: str) -> str:
    """The line added to the weekly result; empty when the calendar is off."""
    if not _repo():
        return ""
    owner, name = _repo().split("/")
    url = html.escape(f"https://{owner.lower()}.github.io/{name}/")
    label = i18n.LABELS[i18n.lang_or_default(lang)]["calendar_link"]
    return f'\n\n📅 <a href="{url}">{label}</a>'


def _escape(text: str) -> str:
    # voters write place names, so a line break must not start a new property
    text = " ".join(text.split())
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")


def _fold(line: str) -> str:
    """RFC 5545: at most 75 octets per line, never splitting a character."""
    out, size = "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out, size = out + "\r\n ", 1
        out, size = out + ch, size + n
    return out


def render(events, tz, lang: str) -> str:
    """`events` are Store.announced_coffees() rows."""
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0",
        "PRODID:-//Novi Sadski Biciklisti//Coffee Ride Bot//RU",
        "METHOD:PUBLISH", "X-WR-CALNAME:Novi Sadski Biciklisti",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H", "X-PUBLISHED-TTL:PT1H",
    ]

    def utc(moment: datetime) -> str:
        return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    for message_id, day, place_text, created_at in events:
        lines += [
            "BEGIN:VEVENT",
            f"UID:coffee-{message_id}@novi-sadski-biciklisti",
            # not "now": the text must stay identical until something changes
            f"DTSTAMP:{utc(created_at)}",
            f"DTSTART:{utc(datetime.combine(day, START, tzinfo=tz))}",
            f"DTEND:{utc(datetime.combine(day, END, tzinfo=tz))}",
            f"SUMMARY:☕ {i18n.COFFEE[i18n.lang_or_default(lang)]['word']}",
        ]
        place = i18n.place_from_block(place_text, lang)
        if place:
            lines.append(f"LOCATION:{_escape(place)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)


def _upload(repo: str, text: str) -> None:
    url = f"https://api.github.com/repos/{repo}/contents/{FILE}"
    headers = {"Authorization": f"Bearer {os.environ['CALENDAR_TOKEN'].strip()}",
               "Accept": "application/vnd.github+json"}
    current = requests.get(url, headers=headers, params={"ref": BRANCH}, timeout=10)
    body = {"message": "Update calendar", "branch": BRANCH,
            "content": base64.b64encode(text.encode("utf-8")).decode("ascii")}
    if current.status_code != 404:       # 404: the first upload creates the file
        current.raise_for_status()
        body["sha"] = current.json()["sha"]
    requests.put(url, headers=headers, json=body, timeout=10).raise_for_status()


def publish(store: Store, tz, lang: str) -> None:
    """Upload the feed if it changed. A failure waits for the next run and never
    touches the chat side of the bot."""
    repo = _repo()
    if not repo:
        return
    try:
        text = render(store.announced_coffees(), tz, lang)
        fingerprint = zlib.crc32(f"{repo}\n{text}".encode("utf-8"))
        if store.get_cursor("calendar") == fingerprint:
            return
        _upload(repo, text)
    except Exception as e:
        log.warning("Calendar upload failed, will retry next run: %s", e)
        return
    store.set_cursor("calendar", fingerprint)
    log.info("Calendar published")
