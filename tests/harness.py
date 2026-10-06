"""Shared harness for the regression suite: a fake Telegram client, fake
weather, temporary SQLite databases and controllable time. No network is used
and no real chat is ever touched."""
import os, sys, sqlite3, tempfile, logging
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)

from bot import app, i18n
from bot.config import Config
from bot.store import Store
from bot.telegram_api import TelegramError
from bot.weather import DayForecast, DaypartForecast, HourForecast

TZ = ZoneInfo("Europe/Belgrade")
RESULTS = []
# 2026-10-05 is a Monday; 2026-10-10 the Saturday after it.
MON = datetime(2026, 10, 5, 9, 0, tzinfo=TZ)
SAT = date(2026, 10, 10)


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))


def cfg_for(data_dir, **kw):
    base = dict(
        bot_token="T", chat_id="-100", latitude=45.0, longitude=19.0,
        city_name="Novi Sad", timezone="Europe/Belgrade", post_weekday=0, post_hour=9,
        poll_question="Когда кафа?", poll_options=[],
        place_question="Где кафа?", place_options=[],
        antikafa_options=[], antikafa_place_question="", antikafa_place_options=[],
        poll_open_hours=24, coffee_enabled=True, coffee_hour=20,
        image_lang="ru", data_dir=data_dir, admin_user_ids=[],
        tick_budget_seconds=240,
    )
    base.update(kw)
    return Config(**base)


class FakeTG:
    def __init__(self, fail_stop_for=(), permanent_stop_for=()):
        self.sent = []          # (kind, chat_id, payload)
        self.polls = {}
        self._next = 100
        self._next_poll = 1
        self.fail_stop_for = set(fail_stop_for)
        self.permanent_stop_for = set(permanent_stop_for)
        self.stopped = []
        self.pinned = []
        self.unpinned = []
        self.last_message_id = None
        self.fail_pin = False
        self.fail_unpin = False
        self.fail_send_message = False

    def send_message(self, text, chat_id=None, parse_mode="HTML"):
        if self.fail_send_message:
            raise TelegramError("network down")
        self._next += 1
        self.sent.append(("message", chat_id, text))
        self.last_message_id = self._next
        return {"message_id": self._next, "chat": {"id": chat_id}}

    def send_rich_message(self, html=None, markdown=None, chat_id=None):
        self.sent.append(("rich", chat_id, html))
        return {"message_id": 2, "chat": {"id": chat_id}}

    def send_poll(self, question, options, allows_multiple_answers=True,
                  is_anonymous=False, allow_adding_options=False,
                  description=None, chat_id=None):
        self._next += 1
        pid = f"p{self._next_poll}"
        self._next_poll += 1
        opts = [(f"{pid}_o{i}", t) for i, t in enumerate(options)]
        self.polls[self._next] = {"poll_id": pid, "options": opts, "counts": {}}
        self.sent.append(("poll", chat_id, {"q": question, "opts": options,
                                            "adding": allow_adding_options,
                                            "mid": self._next}))
        return {"message_id": self._next, "chat": {"id": int(chat_id)},
                "poll": {"id": pid,
                         "options": [{"persistent_id": p, "text": t} for p, t in opts]}}

    def stop_poll(self, message_id, chat_id=None):
        if message_id in self.permanent_stop_for:
            raise TelegramError("nope", 400, "poll has already been closed")
        if message_id in self.fail_stop_for:
            raise TelegramError("network down")
        self.stopped.append(message_id)
        p = self.polls[message_id]
        return {"options": [{"text": t, "voter_count": p["counts"].get(pid, 0)}
                            for pid, t in p["options"]]}

    def pin_chat_message(self, message_id, chat_id=None, disable_notification=False):
        if self.fail_pin:
            raise TelegramError("no right to pin", 400, "not enough rights")
        self.pinned.append((message_id, disable_notification))
        return {}

    def unpin_chat_message(self, message_id, chat_id=None):
        if self.fail_unpin:
            raise TelegramError("network down")
        self.unpinned.append(message_id)
        return {}

    def delete_message(self, message_id, chat_id=None):
        return {}


def fake_days():
    out = []
    for i in range(7):
        d = date(2026, 10, 5) + timedelta(days=i)
        out.append(DayForecast(day=d, dayparts=[
            DaypartForecast(index=1, temp=18 + i, icon="clear",
                            precip_mm=float(i), gust_ms=5 + i)]))
    return out


def fake_hours(*a, **k):
    return [HourForecast(hour=h, temp=20 - (h - 18), icon="clear",
                         precip_mm=0.0, gust_ms=3) for h in range(18, 24)]


app.fetch_forecast = lambda *a, **k: fake_days()
app.fetch_day_hours = fake_hours


def vote(store, tg, mid, voter, option_indices):
    p = tg.polls[mid]
    picks = [p["options"][i][0] for i in option_indices]
    for i in option_indices:
        key = p["options"][i][0]
        p["counts"][key] = p["counts"].get(key, 0) + 1
    app._handle_update(None, tg, store, TZ, {"poll_answer": {
        "poll_id": p["poll_id"], "user": {"id": voter},
        "option_persistent_ids": picks}})


def add_option(store, tg, mid, text):
    """A voter appends their own answer; Telegram re-sends the poll."""
    p = tg.polls[mid]
    p["options"].append((f"{p['poll_id']}_o{len(p['options'])}", text))
    app._handle_update(None, tg, store, TZ, {"poll": {
        "id": p["poll_id"],
        "options": [{"persistent_id": q, "text": t} for q, t in p["options"]]}})
    return len(p["options"]) - 1


def msgs(tg):
    return [p for k, _c, p in tg.sent if k == "message"]


def antikafa_set(store, chat=-100):
    days = store.open_antikafa_days(chat)
    if not days:
        return None, None
    return days[0], store.child_place_poll(chat, days[0].message_id, role="anti_place")



def report(title: str) -> bool:
    print("\n--- %s ---" % title)
    ok_all = True
    for name, ok, detail in RESULTS:
        print(("  ok   " if ok else "  FAIL ") + name + ("" if ok else f"   -> {detail}"))
        ok_all &= ok
    print(f"  {sum(1 for _n, o, _d in RESULTS if o)}/{len(RESULTS)} passed")
    return ok_all

