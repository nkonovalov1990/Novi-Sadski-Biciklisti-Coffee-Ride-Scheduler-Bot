"""The scheduled-run architecture: the update queue, leases, the 08:00 recovery
window, result recovery, whole-week cancellation and command authorisation.

Everything runs against a fake Telegram and temporary SQLite databases.
"""
import json
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import (app, cfg_for, check, report, RESULTS, Store, TZ, MON,
                     FakeTG, vote, msgs, antikafa_set)
from bot import tick as tick_mod
from bot.telegram_api import TelegramError

TUE = datetime(2026, 10, 6, 0, 0, tzinfo=TZ)        # the day after MON


class QueueTG(FakeTG):
    """A fake Telegram that also serves a getUpdates queue with real offset
    semantics: an update is only forgotten once a later call asks past it."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.queue = []
        self._next_update = 1
        self.get_updates_calls = 0
        self.fail_get_updates = 0
        self.confirmed = []

    def enqueue(self, update: dict) -> int:
        update = dict(update)
        update["update_id"] = self._next_update
        self._next_update += 1
        self.queue.append(update)
        return update["update_id"]

    def get_updates(self, offset=None, timeout=30):
        self.get_updates_calls += 1
        if self.fail_get_updates > 0:
            self.fail_get_updates -= 1
            raise TelegramError("network down")
        if offset is not None:
            gone = [u for u in self.queue if u["update_id"] < offset]
            self.confirmed += [u["update_id"] for u in gone]
            self.queue = [u for u in self.queue if u["update_id"] >= offset]
        return self.queue[:100]


def answer(poll_id, user, option_ids):
    return {"poll_answer": {"poll_id": poll_id, "user": {"id": user},
                            "option_persistent_ids": option_ids}}


def command(chat_id, text, user=11):
    return {"message": {"message_id": 9000 + user, "text": text,
                        "chat": {"id": chat_id, "type": "supergroup"},
                        "from": {"id": user}}}


def run_once(cfg, tg, store, now, budget=60):
    """One tick against an already-built store, with controllable 'now'."""
    b = tick_mod.Budget(budget)
    owner = tick_mod._owner()
    assert store.acquire_lease(tick_mod.RUN_LEASE, owner, now, 120)
    try:
        def sync():
            tick_mod.drain(tg, store, now, b)
            tick_mod.apply_pending(cfg, tg, store, TZ, b, "mybot", only_data=True)
        tick_mod.drain(tg, store, now, b)
        tick_mod.apply_pending(cfg, tg, store, TZ, b, "mybot", sync=sync)
        app.scheduled_pass(cfg, tg, store, now, owner=owner, sync=sync)
    finally:
        store.release_lease(tick_mod.RUN_LEASE, owner)


# ============================ the 08:00 recovery window =====================
def _missed_evening(d, announce_at):
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    place = [p for p in store.open_polls() if p.role == "place"][0]
    vote(store, tg, day.message_id, 11, [0])       # вторник
    vote(store, tg, place.message_id, 11, [0])
    app.process_open_polls(cfg, tg, store, announce_at)
    return msgs(tg)


with tempfile.TemporaryDirectory() as d:
    out = _missed_evening(d, datetime(2026, 10, 6, 7, 59, tzinfo=TZ))
    check("пропущенный вечер: во вторник в 07:59 итог публикуется",
          any("Кофе" in m for m in out), str(out))
with tempfile.TemporaryDirectory() as d:
    out = _missed_evening(d, datetime(2026, 10, 6, 8, 0, tzinfo=TZ))
    check("пропущенный вечер: в 08:00 уже нет", not out, str(out))
with tempfile.TemporaryDirectory() as d:
    out = _missed_evening(d, datetime(2026, 10, 5, 20, 0, tzinfo=TZ))
    check("обычный вечер в 20:00 работает как раньше",
          any("Кофе" in m for m in out), str(out))

with tempfile.TemporaryDirectory() as d:
    # результат уже сохранён, но отправка не удалась — та же граница
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    vote(store, tg, day.message_id, 11, [0])
    tg.fail_send_message = True
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    queued = len(store.pending_announcements()) == 1
    tg.fail_send_message = False
    app._flush_announcements(cfg, tg, store, datetime(2026, 10, 6, 7, 59, tzinfo=TZ))
    sent_before = len(msgs(tg))
    check("сохранённый итог: до 08:00 досылается", queued and sent_before == 1)

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    vote(store, tg, day.message_id, 11, [0])
    tg.fail_send_message = True
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    tg.fail_send_message = False
    app._flush_announcements(cfg, tg, store, datetime(2026, 10, 6, 9, 0, tzinfo=TZ))
    check("сохранённый итог: после 08:00 отбрасывается",
          msgs(tg) == [] and store.pending_announcements() == [], str(msgs(tg)))

with tempfile.TemporaryDirectory() as d:
    out = _missed_evening(d, datetime(2026, 10, 5, 20, tzinfo=TZ))
    check("нулевых голосов нет — объявления тоже нет (день есть)",
          any("Кофе" in m for m in out))
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    check("никто не голосовал — ничего не публикуется", msgs(tg) == [], str(msgs(tg)))

# ======================= восстановление потерянного ответа ==================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    place = [p for p in store.open_polls() if p.role == "place"][0]
    vote(store, tg, day.message_id, 11, [0])
    vote(store, tg, place.message_id, 11, [1])
    # Telegram закрыл опрос, ответ потерялся — но финальный poll-апдейт дошёл
    pd = tg.polls[day.message_id]
    app._handle_update(cfg, tg, store, TZ, {"poll": {
        "id": pd["poll_id"], "is_closed": True,
        "options": [{"persistent_id": q, "text": t,
                     "voter_count": 1 if i == 0 else 0}
                    for i, (q, t) in enumerate(pd["options"])]}})
    tg.permanent_stop_for = {day.message_id}      # повтор: «уже закрыт»
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    out = msgs(tg)
    check("потерянный ответ stopPoll восстанавливается из сохранённых счётчиков",
          any("во вторник" in m for m in out), str(out))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    vote(store, tg, day.message_id, 11, [0])
    tg.permanent_stop_for = {day.message_id}      # и никакого poll-апдейта
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    check("без сохранённых счётчиков итог не выдумывается",
          msgs(tg) == [], str(msgs(tg)))

# ===================== голоса, пришедшие во время закрытия ==================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), QueueTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    place = [p for p in store.open_polls() if p.role == "place"][0]
    vote(store, tg, day.message_id, 11, [0])          # вторник, уже учтён
    # эти ещё лежат в очереди Telegram на момент закрытия
    tg.enqueue(answer(tg.polls[day.message_id]["poll_id"], 12,
                      [tg.polls[day.message_id]["options"][0][0]]))
    tg.enqueue(answer(tg.polls[place.message_id]["poll_id"], 11,
                      [tg.polls[place.message_id]["options"][1][0]]))
    tg.enqueue(answer(tg.polls[place.message_id]["poll_id"], 12,
                      [tg.polls[place.message_id]["options"][1][0]]))
    tg.polls[day.message_id]["counts"][
        tg.polls[day.message_id]["options"][0][0]] = 2
    run_once(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    out = msgs(tg)
    check("голоса из очереди попадают в итог",
          any("Футошки Парк — 2" in m for m in out), str(out))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), QueueTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    place = [p for p in store.open_polls() if p.role == "place"][0]
    dp, pp = tg.polls[day.message_id], tg.polls[place.message_id]
    tg.enqueue(answer(dp["poll_id"], 11, [dp["options"][0][0]]))
    tg.enqueue(answer(pp["poll_id"], 11, [pp["options"][0][0]]))
    tg.enqueue(answer(pp["poll_id"], 11, [pp["options"][1][0]]))   # передумал
    tg.enqueue(answer(dp["poll_id"], 12, [dp["options"][0][0]]))
    tg.enqueue(answer(dp["poll_id"], 12, []))                      # отозвал
    dp["counts"][dp["options"][0][0]] = 1
    run_once(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    out = msgs(tg)
    check("смена выбора и отзыв голоса учтены",
          any("Футошки Парк — 1" in m and "Рибарско" not in m for m in out), str(out))

# =========================== отмена всей недели =============================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    vote(store, tg, day.message_id, 11, [0])
    tg.fail_send_message = True                      # итог сохранён, не отправлен
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    tg.fail_send_message = False
    app.post_poll_only(cfg, tg, store, datetime(2026, 10, 5, 21, tzinfo=TZ))
    app.cancel_coffee(cfg, tg, store, datetime(2026, 10, 5, 22, tzinfo=TZ), -100)
    app._flush_announcements(cfg, tg, store, datetime(2026, 10, 5, 23, tzinfo=TZ))
    check("отмена гасит уже сохранённый, но не отправленный итог",
          not any("Кофе" in m for m in msgs(tg)), str(msgs(tg)))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    vote(store, tg, day.message_id, 11, [0])
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    result_id = tg.last_message_id
    app.post_poll_only(cfg, tg, store, datetime(2026, 10, 5, 21, tzinfo=TZ))
    test_day = [p for p in store.open_polls() if p.role == "day"][0]
    app.cancel_coffee(cfg, tg, store, datetime(2026, 10, 5, 22, tzinfo=TZ), -100)
    check("отмена снимает оба кофейных закрепления",
          result_id in tg.unpinned and day.message_id in tg.unpinned
          and test_day.message_id in tg.unpinned, str(tg.unpinned))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    tg.fail_stop_for = {day.message_id}
    app.cancel_coffee(cfg, tg, store, datetime(2026, 10, 5, 12, tzinfo=TZ), -100)
    suppressed = store.pending_announcements() == []
    queued_close = [p.message_id for p in store.polls_needing_close()]
    tg.fail_stop_for = set()
    app.reap_closes(cfg, tg, store, datetime(2026, 10, 5, 13, tzinfo=TZ))
    check("отмена при недоступном закрытии: запрет сразу, закрытие позже",
          suppressed and day.message_id in queued_close
          and day.message_id in tg.stopped and store.polls_needing_close() == [],
          f"{queued_close} / {tg.stopped}")

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    anti, _ = antikafa_set(store)
    app.do_post(cfg, tg, store, MON, chat_id="-200")
    app.cancel_coffee(cfg, tg, store, MON, -100)
    first = len(msgs(tg))
    app.cancel_coffee(cfg, tg, store, MON, -100)
    other_open = [p.message_id for p in store.open_polls() if p.chat_id == -200]
    check("повторная отмена идемпотентна и говорит «уже отменён»",
          "уже отмен" in msgs(tg)[-1], msgs(tg)[-1])
    check("отмена не трогает антикафу и другой чат",
          [p.message_id for p in store.open_antikafa_days(-100)] == [anti.message_id]
          and len(other_open) == 2, f"{other_open}")

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)              # неделя W41
    app.cancel_coffee(cfg, tg, store, MON + timedelta(days=7), -100)
    check("отмена другой недели не трогает прошлую",
          "нет активного опроса" in msgs(tg)[-1], msgs(tg)[-1])

# ==================== два исполнителя на одной базе =========================
with tempfile.TemporaryDirectory() as d:
    cfg = cfg_for(d)
    store_a, store_b = Store(d), Store(d)
    tg_a, tg_b = FakeTG(), FakeTG()
    started, release = threading.Event(), threading.Event()
    real_send = tg_a.send_rich_message

    def slow_send(html=None, markdown=None, chat_id=None):
        started.set()
        release.wait(5)
        return real_send(html=html, markdown=markdown, chat_id=chat_id)

    tg_a.send_rich_message = slow_send
    err = []

    def worker_a():
        try:
            app.scheduled_pass(cfg, tg_a, store_a, MON, owner="A")
        except Exception as e:      # noqa: BLE001
            err.append(e)

    t = threading.Thread(target=worker_a)
    t.start()
    started.wait(5)
    app.scheduled_pass(cfg, tg_b, store_b, MON, owner="B")   # пока A ещё пишет
    b_posted = [k for k, _c, _p in tg_b.sent]
    release.set()
    t.join(10)
    a_polls = [k for k, _c, _p in tg_a.sent if k == "poll"]
    check("второй исполнитель не дублирует публикацию",
          b_posted == [] and len(a_polls) == 2 and not err, f"{b_posted} / {err}")
    check("неделя помечена завершённой один раз",
          store_a.post_stage(MON.strftime("%G-W%V")) == "done")

with tempfile.TemporaryDirectory() as d:
    cfg, store = cfg_for(d), Store(d)
    tg1 = FakeTG()
    # исполнитель падает после прогноза: ставим стадию руками и роняем аренду
    store.claim_post("w", MON)
    app._send_forecast(cfg, tg1, [], "-100") if False else None
    store.set_post_stage("w", "forecast")
    store.acquire_lease("post:w", "dead", MON, 1)
    tg2 = FakeTG()
    app.do_post(cfg, tg2, store, MON + timedelta(minutes=5), week_key="w",
                stage=store.post_stage("w"))
    kinds = [k for k, _c, _p in tg2.sent]
    check("после смерти владельца работа продолжается с нужного этапа",
          kinds == ["poll", "poll"] and store.post_stage("w") == "done", str(kinds))

# =========================== очередь обновлений =============================
with tempfile.TemporaryDirectory() as d:
    cfg, store = cfg_for(d), Store(d)
    tg = QueueTG()
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    pid = tg.polls[day.message_id]["poll_id"]
    for i in range(250):                       # больше одного пакета
        tg.enqueue(answer(pid, 1000 + i, [tg.polls[day.message_id]["options"][0][0]]))
    b = tick_mod.Budget(60)
    tick_mod.drain(tg, store, MON, b)
    tick_mod.apply_pending(cfg, tg, store, TZ, b, "mybot")
    check("очередь больше 100 событий вычитывается целиком",
          len(store.votes_for(pid)) == 250, str(len(store.votes_for(pid))))
    check("offset сохранён в базе", store.update_cursor() == 250)

with tempfile.TemporaryDirectory() as d:
    # два последовательных запуска = два разных процесса на одной базе
    cfg = cfg_for(d)
    tg = QueueTG()
    store1 = Store(d)
    run_once(cfg, tg, store1, MON)                  # первый запуск публикует неделю
    day = [p for p in store1.open_polls() if p.role == "day"][0]
    pid = tg.polls[day.message_id]["poll_id"]
    tg.enqueue(answer(pid, 11, [tg.polls[day.message_id]["options"][0][0]]))
    run_once(cfg, tg, store1, MON + timedelta(hours=1))
    cursor1 = store1.update_cursor()
    del store1
    store2 = Store(d)                               # «новый контейнер»
    run_once(cfg, tg, store2, MON + timedelta(hours=2))
    polls_sent = len([k for k, _c, _p in tg.sent if k == "poll"])
    check("голоса первого запуска видны второму", len(store2.votes_for(pid)) == 1)
    check("offset переживает пересоздание процесса",
          store2.update_cursor() == cursor1 == 1)
    check("повторный запуск не публикует неделю заново", polls_sent == 2)

with tempfile.TemporaryDirectory() as d:
    # падение после сохранения, но до подтверждения Telegram
    cfg, store = cfg_for(d), Store(d)
    tg = QueueTG()
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    pid = tg.polls[day.message_id]["poll_id"]
    tg.enqueue(answer(pid, 11, [tg.polls[day.message_id]["options"][0][0]]))
    b = tick_mod.Budget(60)
    tick_mod.drain(tg, store, MON, b)
    tick_mod.apply_pending(cfg, tg, store, TZ, b, "mybot")
    tg.queue.insert(0, dict(tg.queue[0]) if tg.queue else
                    {"update_id": 1, "poll_answer": {
                        "poll_id": pid, "user": {"id": 11},
                        "option_persistent_ids": [
                            tg.polls[day.message_id]["options"][0][0]]}})
    before = len(store.votes_for(pid))
    tick_mod.drain(tg, store, MON, b)              # Telegram прислал повторно
    tick_mod.apply_pending(cfg, tg, store, TZ, b, "mybot")
    check("повторная доставка события не применяется дважды",
          len(store.votes_for(pid)) == before == 1, str(before))

with tempfile.TemporaryDirectory() as d:
    cfg, store = cfg_for(d), Store(d)
    tg = QueueTG()
    b = tick_mod.Budget(60)
    tick_mod.drain(tg, store, MON, b)
    check("пустая очередь — один запрос и выход", tg.get_updates_calls == 1)
    tg.fail_get_updates = 5
    calls = tg.get_updates_calls
    tick_mod.drain(tg, store, MON, b)
    check("сбой getUpdates не крутит цикл", tg.get_updates_calls == calls + 1)

with tempfile.TemporaryDirectory() as d:
    cfg, store = cfg_for(d), Store(d)
    tg = QueueTG()
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    pid = tg.polls[day.message_id]["poll_id"]
    for i in range(300):
        tg.enqueue(answer(pid, 2000 + i, [tg.polls[day.message_id]["options"][0][0]]))
    spent = tick_mod.Budget(0)                      # бюджет уже исчерпан
    tick_mod.drain(tg, store, MON, spent)
    check("исчерпанный бюджет не начинает новый круг",
          store.update_cursor() is None and len(store.pending_updates()) == 0)

# ===================== права и адресат команды ==============================
class AdminTG(FakeTG):
    def __init__(self, admins, fail=False):
        super().__init__()
        self.admins = admins
        self.fail = fail
        self.calls = 0

    def get_chat_administrators(self, chat_id):
        self.calls += 1
        if self.fail:
            raise TelegramError("network down")
        return [{"user": {"id": a}} for a in self.admins]


with tempfile.TemporaryDirectory() as d:
    cfg = cfg_for(d)
    app._admin_cache.clear()
    tg = AdminTG([11])
    ok_fresh = app._is_authorized(cfg, tg, -100, 11, "supergroup")
    cached = app._is_authorized(cfg, tg, -100, 11, "supergroup")
    check("действующий кеш: один запрос на двоих", ok_fresh and cached and tg.calls == 1)

    app._admin_cache[-100] = (app.time.monotonic() - app._ADMIN_CACHE_TTL - 1, {11})
    tg_fail = AdminTG([11], fail=True)
    check("истёкший кеш и отказ API — доступа нет",
          app._is_authorized(cfg, tg_fail, -100, 11, "supergroup") is False)

    app._admin_cache.clear()
    tg_removed = AdminTG([12])
    check("после обновления снятый админ не проходит",
          app._is_authorized(cfg, tg_removed, -100, 11, "supergroup") is False)
    check("действующий админ проходит",
          app._is_authorized(cfg, tg_removed, -100, 12, "supergroup") is True)

    app._admin_cache.clear()
    explicit = cfg_for(d, admin_user_ids=[77])
    check("явный список пользователей работает без запроса",
          app._is_authorized(explicit, AdminTG([], fail=True), -100, 77, "supergroup")
          and not app._is_authorized(explicit, AdminTG([], fail=True), -100, 11,
                                     "supergroup"))

with tempfile.TemporaryDirectory() as d:
    cfg, store = cfg_for(d, admin_user_ids=[11]), Store(d)
    tg = FakeTG()
    app._handle_update(cfg, tg, store, TZ, command(-100, "/ping@OtherBot"),
                       bot_username=None)
    check("имя неизвестно — чужая команда не выполняется и не удаляется",
          msgs(tg) == [], str(msgs(tg)))
    app._handle_update(cfg, tg, store, TZ, command(-100, "/ping@OtherBot"),
                       bot_username="mybot")
    check("чужой адресат игнорируется", msgs(tg) == [], str(msgs(tg)))
    app._handle_update(cfg, tg, store, TZ, command(-100, "/ping@MyBot"),
                       bot_username="mybot")
    check("свой адресат без учёта регистра выполняется",
          msgs(tg) == ["pong ✅"], str(msgs(tg)))
    app._handle_update(cfg, tg, store, TZ, command(-100, "/ping"),
                       bot_username=None)
    check("команда без адресата проходит и при неизвестном имени",
          len(msgs(tg)) == 2, str(msgs(tg)))


class FlakyMe:
    def __init__(self, fail_times):
        self.fail_times = fail_times
        self.calls = 0

    def get_me(self):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise TelegramError("network down")
        return {"username": "mybot"}


check("getMe повторяется и даёт имя со второй попытки",
      app.resolve_bot_username(FlakyMe(1), attempts=3, delay=0) == "mybot")
check("после исчерпания попыток имя остаётся неизвестным",
      app.resolve_bot_username(FlakyMe(9), attempts=2, delay=0) is None)

# ============ команда из очереди опережает автоматический итог ==============
# /cancel cancels "the current ISO week", and the command handler reads the real
# clock rather than the simulated one — so this scenario has to be staged in the
# week the test actually runs in, not on a fixed date.
_today = datetime.now(TZ)
THIS_MONDAY = (_today - timedelta(days=_today.weekday())).replace(
    hour=9, minute=0, second=0, microsecond=0)

with tempfile.TemporaryDirectory() as d:
    cfg, store = cfg_for(d, admin_user_ids=[11]), Store(d)
    tg = QueueTG()
    run_once(cfg, tg, store, THIS_MONDAY)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    pid = tg.polls[day.message_id]["poll_id"]
    tg.enqueue(answer(pid, 11, [tg.polls[day.message_id]["options"][0][0]]))
    tg.polls[day.message_id]["counts"][tg.polls[day.message_id]["options"][0][0]] = 1
    tg.enqueue(command(-100, "/cancel"))        # накопилась перед вечерним запуском
    run_once(cfg, tg, store, THIS_MONDAY.replace(hour=20))
    check("/cancel из очереди отрабатывает до автоматического объявления",
          not any("Кофе" in m for m in msgs(tg)), str(msgs(tg)))

with tempfile.TemporaryDirectory() as d:
    cfg, store = cfg_for(d, admin_user_ids=[11]), Store(d)
    tg = QueueTG()
    run_once(cfg, tg, store, MON)
    tg.enqueue(command(-100, "/ping"))
    run_once(cfg, tg, store, MON + timedelta(hours=1))
    check("обычные команды тоже доступны через tick", "pong ✅" in msgs(tg),
          str(msgs(tg)))

# ============ команда с досинхронизацией не откатывает свежие голоса ==========
class LateVoteTG(QueueTG):
    """While a poll is being closed, somebody changes their vote elsewhere."""
    late = None

    def stop_poll(self, message_id, chat_id=None):
        if self.late is not None:
            self.enqueue(self.late)
            self.late = None
        return super().stop_poll(message_id, chat_id)


with tempfile.TemporaryDirectory() as d:
    cfg, store = cfg_for(d, admin_user_ids=[11]), Store(d)
    tg = LateVoteTG()
    app.do_post(cfg, tg, store, MON)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY)
    _anti_day, anti_place = antikafa_set(store)
    ap = tg.polls[anti_place.message_id]
    tg.enqueue(command(-100, "/closepoll"))
    tg.enqueue(answer(ap["poll_id"], 7, [ap["options"][0][0]]))     # первый выбор
    tg.late = answer(ap["poll_id"], 7, [ap["options"][1][0]])       # передумал
    run_once(cfg, tg, store, datetime(2026, 10, 6, 7, tzinfo=TZ))
    held = store.votes_for(ap["poll_id"]).get("7")
    check("досинхронизация внутри команды не откатывает свежий голос",
          held == [ap["options"][1][0]], str(held))

# ====================== прогноз не держит опросы ============================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), QueueTG(), Store(d)
    real = app.fetch_forecast

    def down(*a, **k):
        raise ConnectionError("open-meteo down")
    app.fetch_forecast = down
    try:
        run_once(cfg, tg, store, MON)
    finally:
        app.fetch_forecast = real
    kinds = [k for k, _c, _p in tg.sent]
    check("без прогноза опросы всё равно публикуются",
          kinds.count("poll") == 2 and "rich" not in kinds
          and store.post_stage(MON.strftime("%G-W%V")) == "done", str(kinds))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), QueueTG(), Store(d)
    wk = MON.strftime("%G-W%V")
    store.claim_post(wk, MON)
    store.set_post_stage(wk, "forecast")        # прогноз уже ушёл до сбоя
    fetched = []
    real = app.fetch_forecast
    app.fetch_forecast = lambda *a, **k: fetched.append(1) or []
    try:
        run_once(cfg, tg, store, MON + timedelta(minutes=5))
    finally:
        app.fetch_forecast = real
    check("продолжение после прогноза не запрашивает погоду заново",
          not fetched and [k for k, _c, _p in tg.sent].count("poll") == 2,
          f"fetched={fetched} sent={[k for k, _c, _p in tg.sent]}")

# ========================= бота удалили из чата =============================
with tempfile.TemporaryDirectory() as d:
    cfg, store = cfg_for(d), Store(d)
    tg = QueueTG()
    app.do_post(cfg, tg, store, MON)

    def kicked(message_id, chat_id=None):
        raise TelegramError("kicked", 403, "Forbidden: bot was kicked")
    tg.stop_poll = kicked
    run_once(cfg, tg, store, datetime(2026, 10, 6, 7, tzinfo=TZ))
    check("403 закрывает опрос навсегда, а не повторяется каждые 5 минут",
          not [p for p in store.open_polls() if p.role in ("day", "place")],
          str(store.open_polls()))

# ============================== миграция ====================================
with tempfile.TemporaryDirectory() as d:
    import sqlite3 as _sq
    c = _sq.connect(os.path.join(d, "state.db"))
    c.executescript("""
        CREATE TABLE posts (week_key TEXT PRIMARY KEY, posted_at TEXT NOT NULL);
        CREATE TABLE polls (chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            created_at TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, message_id));
        INSERT INTO posts VALUES ('2026-W40', '2026-09-28T09:00:00+02:00');
        INSERT INTO polls VALUES (-100, 555, '2026-09-28T09:00:00+02:00', 0);
    """)
    c.commit(); c.close()
    s1 = Store(d)
    rows = s1.open_polls()
    s2 = Store(d)                      # повторный запуск миграции
    rows2 = s2.open_polls()
    check("миграция старой базы сохраняет записи",
          len(rows) == 1 and rows[0].message_id == 555 and rows[0].role == "day"
          and s1.post_stage("2026-W40") == "done", str(rows))
    check("повторная миграция идемпотентна и ничего не теряет",
          len(rows2) == 1 and s2.update_cursor() is None
          and s2.polls_needing_close() == [], str(rows2))

# ====================== меню команд регистрируется ==========================
class MenuTG(FakeTG):
    def __init__(self, fail=False):
        super().__init__()
        self.menus = []
        self.fail = fail

    def set_my_commands(self, commands):
        if self.fail:
            raise TelegramError("network down")
        self.menus.append(list(commands))
        return {}


with tempfile.TemporaryDirectory() as d:
    store, tg = Store(d), MenuTG()
    tick_mod.sync_command_menu(tg, store)
    first = len(tg.menus)
    tick_mod.sync_command_menu(tg, store)       # ничего не изменилось
    names = [c[0] for c in (tg.menus[0] if tg.menus else [])]
    check("меню регистрируется один раз", first == 1 and len(tg.menus) == 1,
          str(len(tg.menus)))
    check("в меню есть команды антикафы",
          {"antikafa_subota", "antikafa_nedelja", "antikafa_itog"} <= set(names),
          str(names))

with tempfile.TemporaryDirectory() as d:
    store, tg = Store(d), MenuTG(fail=True)
    tick_mod.sync_command_menu(tg, store)
    tg.fail = False
    tick_mod.sync_command_menu(tg, store)
    check("сбой setMyCommands повторяется на следующем запуске",
          len(tg.menus) == 1, str(len(tg.menus)))

with tempfile.TemporaryDirectory() as d:
    store, tg = Store(d), MenuTG()
    tick_mod.sync_command_menu(tg, store)
    saved = app._COMMANDS
    try:
        app._COMMANDS = saved + [("newcmd", "added later")]
        tick_mod.sync_command_menu(tg, store)
    finally:
        app._COMMANDS = saved
    check("изменение списка команд перерегистрирует меню", len(tg.menus) == 2,
          str(len(tg.menus)))

if __name__ == "__main__":
    sys.exit(0 if report("tick") else 1)
