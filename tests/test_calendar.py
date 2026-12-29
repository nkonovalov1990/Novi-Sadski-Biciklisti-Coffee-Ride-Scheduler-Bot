"""The public .ics calendar: what gets in, what stays out, and when it uploads."""
import os
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import (app, cfg_for, check, report, Store, TZ, MON, FakeTG, vote,
                     add_option, msgs)
from bot import calendar_feed

EVENING = MON.replace(hour=20)
uploads = []
real_upload = calendar_feed._upload
calendar_feed._upload = lambda repo, text: uploads.append(text)


def week(d, place=None):
    """Post the weekly pair, vote for Tuesday (and a place), announce."""
    cfg, tg, store = cfg_for(d, place_options=["Шодрош", "Штранд"]), FakeTG(), Store(d)
    store.claim_post("2026-W41", MON)
    app.do_post(cfg, tg, store, MON, week_key="2026-W41")
    day_mid, place_mid = sorted(tg.polls)
    vote(store, tg, day_mid, 1, [0])
    if place:
        vote(store, tg, place_mid, 1, [add_option(store, tg, place_mid, place)])
    app.process_open_polls(cfg, tg, store, EVENING)
    return cfg, tg, store


def feed(store):
    return calendar_feed.render(store.announced_coffees(), TZ, "ru")


os.environ.pop("CALENDAR_REPO", None)
os.environ.pop("CALENDAR_TOKEN", None)
with tempfile.TemporaryDirectory() as d:
    _cfg, tg, store = week(d)
    calendar_feed.publish(store, TZ, "ru")
    check("без настроек: ни ссылки, ни загрузки",
          "github.io" not in msgs(tg)[-1] and not uploads)
    check("место не выбрали: событие без LOCATION",
          "BEGIN:VEVENT" in feed(store) and "LOCATION" not in feed(store))

os.environ["CALENDAR_REPO"] = "Someone/kafa"
os.environ["CALENDAR_TOKEN"] = "t"
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = week(d, place="Кафе «A&B», центр; вход сбоку")
    text = feed(store)
    check("ссылка в итоге опроса",
          '<a href="https://someone.github.io/kafa/">' in msgs(tg)[-1], msgs(tg)[-1])
    # 6 October is still summer time: 09:00 in Belgrade is 07:00 UTC
    check("вторник 09:00–11:00", "DTSTART:20261006T070000Z\r\n" in text
          and "DTEND:20261006T090000Z\r\n" in text, text)
    check("место экранировано по RFC 5545, без HTML",
          "LOCATION:Кафе «A&B»\\, центр\\; вход сбоку\r\n"
          in text.replace("\r\n ", ""), text)
    check("строки не длиннее 75 байт",
          all(len(x.encode()) <= 75 for x in text.split("\r\n")))

    uploads.clear()
    calendar_feed.publish(store, TZ, "ru")
    calendar_feed.publish(store, TZ, "ru")
    check("без изменений второй раз не загружает", len(uploads) == 1, str(len(uploads)))

    app.cancel_coffee(cfg, tg, store, EVENING + timedelta(minutes=5), -100)
    good = calendar_feed._upload

    def down(repo, text):
        raise RuntimeError("network down")
    calendar_feed._upload = down
    calendar_feed.publish(store, TZ, "ru")      # must not raise
    calendar_feed._upload = good
    calendar_feed.publish(store, TZ, "ru")
    check("/cancel убирает событие, сбой загрузки повторяется",
          len(uploads) == 2 and "VEVENT" not in uploads[-1], str(len(uploads)))

with tempfile.TemporaryDirectory() as d:
    store = Store(d)
    store.add_poll(-100, 1, MON, kind="test")
    store.set_result_pin(-100, 1, 2, date(2026, 10, 6))
    store.add_poll(-100, 3, MON, kind="antikafa", role="anti_day")
    store.set_result_pin(-100, 3, 4, date(2026, 10, 10))
    check("тестовые опросы и антикафа не попадают", "VEVENT" not in feed(store))



class FakeGitHub:
    """Just enough of the contents API: a file that may or may not exist yet."""

    def __init__(self, sha):
        self.sha, self.ref, self.body = sha, None, None
        self.status_code = 200 if sha else 404

    def raise_for_status(self):
        pass

    def json(self):
        return {"sha": self.sha}

    def get(self, url, headers, params, timeout):
        self.ref = params["ref"]
        return self

    def put(self, url, headers, json, timeout):
        self.body = json
        return self


real_requests = calendar_feed.requests
for sha in (None, "abc"):
    calendar_feed.requests = gh = FakeGitHub(sha)
    real_upload("Someone/kafa", "x")
    check(f"загрузка только в gh-pages (sha={sha})",
          gh.ref == gh.body["branch"] == "gh-pages" and gh.body.get("sha") == sha,
          str(gh.body))
calendar_feed.requests = real_requests

long = calendar_feed._fold("LOCATION:" + "Ж" * 100)
check("длинная строка складывается без потерь",
      all(len(x.encode()) <= 75 for x in long.split("\r\n"))
      and long.replace("\r\n ", "") == "LOCATION:" + "Ж" * 100)

if __name__ == "__main__":
    sys.exit(0 if report("calendar") else 1)
