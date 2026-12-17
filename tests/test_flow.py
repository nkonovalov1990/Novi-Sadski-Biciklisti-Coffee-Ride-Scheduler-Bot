"""The weekly coffee pair, the antikafa set, pinning and the renderers."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import *   # noqa: F401,F403
from harness import (app, i18n, cfg_for, check, report, RESULTS, Store, TZ, MON,
                     SAT, FakeTG, fake_days, fake_hours, vote, add_option, msgs,
                     antikafa_set, tempfile, sqlite3, datetime, timedelta, date)

# ============================== the weekly coffee pair ======================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    store.claim_post("2026-W41", MON)
    app.do_post(cfg, tg, store, MON, week_key="2026-W41")
    kinds = [k for k, _c, _p in tg.sent]
    polls = [p for k, _c, p in tg.sent if k == "poll"]
    check("кофе: прогноз + 2 опроса", kinds == ["rich", "poll", "poll"], str(kinds))
    check("кофе: «Где» разрешает добавлять ответы",
          polls[0]["adding"] is False and polls[1]["adding"] is True)
    check("кофе: стадия done", store.post_stage("2026-W41") == "done")

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day_mid = [p for p in store.open_polls() if p.role == "day"][0].message_id
    place_mid = [p for p in store.open_polls() if p.role == "place"][0].message_id
    vote(store, tg, day_mid, 11, [0])        # вторник
    vote(store, tg, day_mid, 12, [0, 1])
    vote(store, tg, day_mid, 14, [0])        # вторник побеждает без ничьей
    vote(store, tg, day_mid, 13, [1])        # только среда
    vote(store, tg, place_mid, 11, [1])
    vote(store, tg, place_mid, 12, [1])
    vote(store, tg, place_mid, 13, [0])      # не из когорты
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    text = msgs(tg)[-1]
    check("кофе: день и место по когорте",
          "во вторник" in text and "📍 Футошки Парк" in text
          and "Футошки Парк — 2" in text and "Рибарско" not in text, text)

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day_mid, place_mid = (p.message_id for p in
                          sorted(store.open_polls(), key=lambda p: p.role, reverse=True))
    vote(store, tg, day_mid, 11, [0])
    vote(store, tg, place_mid, 99, [0])      # посторонний
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    check("кофе: пустая когорта → «место не выбрали»", "не выбрали" in msgs(tg)[-1])

# ============================== antikafa: posting ===========================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    kinds = [k for k, _c, _p in tg.sent]
    polls = [p for k, _c, p in tg.sent if k == "poll"]
    check("антикафа: прогноз → опрос → опрос",
          kinds == ["rich", "poll", "poll"], str(kinds))
    check("антикафа: вопрос про день со знаком вопроса",
          polls[0]["q"] == "Антикафа в субботу?", polls[0]["q"])
    check("антикафа: единственный вариант «Да» + добавление ответов",
          polls[0]["opts"] == ["Да"] and polls[0]["adding"] is True, str(polls[0]))
    check("антикафа: вопрос и места",
          polls[1]["q"] == "Где антикафа?"
          and polls[1]["opts"] == ["Официрска плажа", "Шодрош"]
          and polls[1]["adding"] is True, str(polls[1]))
    check("антикафа: первый опрос закреплён громко",
          tg.pinned == [(polls[0]["mid"], False)], str(tg.pinned))
    day, place = antikafa_set(store)
    check("антикафа: целевая дата = ближайшая суббота",
          day.target_date == SAT, str(day.target_date))
    check("антикафа: место привязано к опросу дня",
          place is not None and place.parent_message_id == day.message_id)
    title = [p for k, _c, p in tg.sent if k == "rich"][0]
    check("антикафа: прогноз идёт раньше опросов",
          tg.sent[0][0] == "rich", str([k for k, _c, _p in tg.sent]))
    check("антикафа: заголовок прогноза",
          "Погода в субботу с 18:00 до 23:00" in title, title[:90])
    check("антикафа: строки прогноза — часы",
          ">18:00<" in title and ">23:00<" in title and ">Пн<" not in title)

# ----- ближайшая суббота, когда сегодня суббота — это сегодня
check("ближайшая суббота в субботу = сегодня",
      app._next_weekday(SAT, app.SATURDAY) == SAT)
check("ближайшая суббота в воскресенье = через 6 дней",
      app._next_weekday(date(2026, 10, 11), app.SATURDAY) == date(2026, 10, 17))

# ============================== antikafa: the result ========================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    day, place = antikafa_set(store)
    own = add_option(store, tg, day.message_id, "Может быть")
    vote(store, tg, day.message_id, 11, [0])        # Да
    vote(store, tg, day.message_id, 12, [0])        # Да
    vote(store, tg, day.message_id, 13, [own])      # свой вариант, не «Да»
    vote(store, tg, place.message_id, 11, [1])      # Шодрош
    vote(store, tg, place.message_id, 12, [1])
    vote(store, tg, place.message_id, 13, [0])      # не в когорте
    app.antikafa_result(cfg, tg, store, MON, -100)
    text = msgs(tg)[-1]
    check("итог: 🍷 и день из команды", text.startswith("🍷 Антикафа в субботу"), text)
    check("итог: место из когорты «Да»",
          "📍 Шодрош" in text and "Шодрош — 2" in text
          and "Официрска" not in text, text.replace("\n", " | "))
    check("итог: заголовок про «Да»", "кто ответил «Да»" in text, text)
    check("итог: оба опроса закрыты",
          sorted(tg.stopped) == sorted([day.message_id, place.message_id]))
    check("итог: опрос откреплён", tg.unpinned == [day.message_id], str(tg.unpinned))
    check("итог: сообщение с итогом закреплено громко",
          (tg.last_message_id, False) in tg.pinned, str(tg.pinned))
    check("итог: ничего не осталось открытым", store.open_antikafa_days(-100) == [])

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SUNDAY, chat_id=-100)
    day, place = antikafa_set(store)
    own = add_option(store, tg, day.message_id, "В другой раз")
    vote(store, tg, day.message_id, 13, [own])      # никто не сказал «Да»
    vote(store, tg, place.message_id, 13, [0])
    app.antikafa_result(cfg, tg, store, MON, -100)
    check("итог: без «Да» — «никто не собрался»",
          msgs(tg)[-1] == "Никто не собрался — антикафы не будет.", msgs(tg)[-1])
    check("итог без «Да»: опрос всё равно откреплён", tg.unpinned == [day.message_id])

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.antikafa_result(cfg, tg, store, MON, -100)
    check("итог без опроса — понятный ответ",
          "нет открытого опроса" in msgs(tg)[-1], msgs(tg)[-1])

# ----- отправка итога упала: повтор команды досылает, а не теряет
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    day, place = antikafa_set(store)
    vote(store, tg, day.message_id, 11, [0])
    vote(store, tg, place.message_id, 11, [0])
    tg.fail_send_message = True
    try:
        app.antikafa_result(cfg, tg, store, MON, -100)
        raised = False
    except Exception:
        raised = True
    tg.fail_send_message = False
    app.antikafa_result(cfg, tg, store, MON, -100)
    check("сбой отправки итога не теряет результат",
          raised and len(msgs(tg)) == 1 and "📍 Официрска плажа" in msgs(tg)[0],
          str(msgs(tg)))

# ----- новый набор вытесняет незакрытый старый
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    first, _ = antikafa_set(store)
    app.post_antikafa(cfg, tg, store, MON, app.SUNDAY, chat_id=-100)
    day, _ = antikafa_set(store)
    check("новый набор вытесняет старый",
          len(store.open_antikafa_days(-100)) == 1 and day.message_id != first.message_id)
    check("старый набор откреплён", first.message_id in tg.unpinned, str(tg.unpinned))
    check("вытеснение ничего не публикует", msgs(tg) == [], str(msgs(tg)))

# ----- вечер прошёл, итог не подвели
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    day, _ = antikafa_set(store)
    app.reap_antikafa(cfg, tg, store, datetime(2026, 10, 10, 23, tzinfo=TZ))
    still_sat = len(store.open_antikafa_days(-100)) == 1
    app.reap_antikafa(cfg, tg, store, datetime(2026, 10, 11, 10, tzinfo=TZ))
    check("в сам день субботы опрос ещё жив", still_sat)
    check("после субботы опрос закрыт и откреплён",
          store.open_antikafa_days(-100) == [] and day.message_id in tg.unpinned)
    check("автозакрытие ничего не публикует", msgs(tg) == [], str(msgs(tg)))

# ============================== изоляция от кофе ============================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day_mid = [p for p in store.open_polls() if p.role == "day"][0].message_id
    vote(store, tg, day_mid, 11, [0])
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    anti_day, _ = antikafa_set(store)
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    out = msgs(tg)
    check("кофейный конвейер не трогает антикафу",
          len(out) == 1 and "Кофе" in out[0] and "Антикафа" not in out[0], str(out))
    check("опрос антикафы остался открытым",
          [p.message_id for p in store.open_antikafa_days(-100)] == [anti_day.message_id])

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    anti_day, _ = antikafa_set(store)
    app.cancel_coffee(cfg, tg, store, MON, -100)
    check("/cancel не сметает антикафу",
          [p.message_id for p in store.open_antikafa_days(-100)] == [anti_day.message_id],
          str(store.open_antikafa_days(-100)))

# ----- антикафа-опрос не умирает через POLL_OPEN_HOURS
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    app.process_open_polls(cfg, tg, store, MON + timedelta(hours=48))
    check("антикафа переживает 24-часовой сторож",
          len(store.open_antikafa_days(-100)) == 1)

# ============================== миграция ====================================
with tempfile.TemporaryDirectory() as d:
    c = sqlite3.connect(os.path.join(d, "state.db"))
    c.executescript("""
        CREATE TABLE posts (week_key TEXT PRIMARY KEY, posted_at TEXT NOT NULL);
        CREATE TABLE polls (chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            created_at TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, message_id));
        INSERT INTO posts VALUES ('2026-W40', '2026-09-28T09:00:00+02:00');
        INSERT INTO polls VALUES (-100, 555, '2026-09-28T09:00:00+02:00', 0);
    """)
    c.commit(); c.close()
    store = Store(d)
    rows = store.open_polls()
    check("миграция: записи сохранены",
          store.post_stage("2026-W40") == "done" and len(rows) == 1
          and rows[0].message_id == 555 and rows[0].role == "day"
          and rows[0].target_date is None, str(rows))
    check("миграция: антикафы в старой базе нет", store.open_antikafa_days(-100) == [])

# ============================== закрепления =================================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    place = [p for p in store.open_polls() if p.role == "place"][0]
    check("кафа: опрос про день закреплён громко",
          tg.pinned == [(day.message_id, False)], str(tg.pinned))
    check("кафа: опрос про место не закрепляется",
          place.message_id not in [m for m, _ in tg.pinned])
    vote(store, tg, day.message_id, 11, [0])          # вторник
    vote(store, tg, place.message_id, 11, [0])
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    result_id = tg.last_message_id
    check("кафа: опрос откреплён после закрытия",
          tg.unpinned == [day.message_id], str(tg.unpinned))
    check("кафа: итог закреплён громко",
          (result_id, False) in tg.pinned, str(tg.pinned))
    # вторник 2026-10-06 — день кофе; до конца этого дня закрепление держится
    app.reap_result_pins(cfg, tg, store, datetime(2026, 10, 6, 23, tzinfo=TZ))
    held = result_id not in tg.unpinned
    app.reap_result_pins(cfg, tg, store, datetime(2026, 10, 7, 1, tzinfo=TZ))
    check("кафа: итог висит весь день кофе", held)
    check("кафа: итог откреплён на следующий день", result_id in tg.unpinned,
          str(tg.unpinned))
    app.reap_result_pins(cfg, tg, store, datetime(2026, 10, 8, 1, tzinfo=TZ))
    check("кафа: открепление не повторяется",
          tg.unpinned.count(result_id) == 1, str(tg.unpinned))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    app.cancel_coffee(cfg, tg, store, MON, -100)
    check("кафа: /cancel открепляет опрос",
          day.message_id in tg.unpinned, str(tg.unpinned))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    day, place = antikafa_set(store)
    vote(store, tg, day.message_id, 11, [0])
    vote(store, tg, place.message_id, 11, [1])
    app.antikafa_result(cfg, tg, store, MON, -100)
    result_id = tg.last_message_id
    app.reap_result_pins(cfg, tg, store, datetime(2026, 10, 10, 23, tzinfo=TZ))
    held = result_id not in tg.unpinned
    app.reap_result_pins(cfg, tg, store, datetime(2026, 10, 11, 1, tzinfo=TZ))
    check("антикафа: итог висит весь день антикафы", held)
    check("антикафа: итог откреплён после субботы",
          result_id in tg.unpinned, str(tg.unpinned))

check("кафа: семь вариантов места",
      app.DEFAULT_PLACE_OPTIONS[-3:] == ["Шодрош", "Лимански парк", "Нови парк код СПЕНСа"]
      and len(app.DEFAULT_PLACE_OPTIONS) == 7, str(app.DEFAULT_PLACE_OPTIONS))

# ======================= устойчивость закреплений ===========================
with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    vote(store, tg, day.message_id, 11, [0])
    tg.fail_unpin = True
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    queued = store.pending_unpins()
    check("сбой открепления встаёт в очередь",
          (-100, day.message_id) in queued, str(queued))
    tg.fail_unpin = False
    app.reap_unpins(cfg, tg, store, datetime(2026, 10, 5, 21, tzinfo=TZ))
    check("очередь открепления разбирается на следующем проходе",
          day.message_id in tg.unpinned and store.pending_unpins() == [],
          f"{tg.unpinned} / {store.pending_unpins()}")

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    weekly = [p for p in store.open_polls() if p.role == "day"][0]
    app.post_poll_only(cfg, tg, store, MON + timedelta(hours=3))
    app.cancel_coffee(cfg, tg, store, MON + timedelta(hours=6), -100)
    check("/cancel открепляет и вытесненный недельный опрос",
          weekly.message_id in tg.unpinned, str(tg.unpinned))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    place = [p for p in store.open_polls() if p.role == "place"][0]
    vote(store, tg, day.message_id, 11, [0])
    vote(store, tg, place.message_id, 11, [0])
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    result_id = tg.last_message_id
    app.cancel_coffee(cfg, tg, store, datetime(2026, 10, 6, 8, tzinfo=TZ), -100)
    check("/cancel снимает уже закреплённый итог",
          result_id in tg.unpinned, str(tg.unpinned))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    vote(store, tg, day.message_id, 11, [0])
    tg.fail_pin = True        # нет права на закрепление
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    check("итог публикуется даже без права закреплять",
          any("Кофе" in m for m in msgs(tg)), str(msgs(tg)))
    check("несостоявшееся закрепление всё равно учтено",
          store.result_pin(-100, day.message_id) is not None)

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    day, place = antikafa_set(store)
    spoof = add_option(store, tg, day.message_id, "Да")   # чужой вариант «Да»
    vote(store, tg, day.message_id, 13, [spoof])
    vote(store, tg, place.message_id, 13, [0])
    app.antikafa_result(cfg, tg, store, MON, -100)
    check("дописанный вариант «Да» не считается согласием",
          msgs(tg)[-1] == "Никто не собрался — антикафы не будет.", msgs(tg)[-1])

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.post_antikafa(cfg, tg, store, MON, app.SATURDAY, chat_id=-100)
    day, place = antikafa_set(store)
    vote(store, tg, day.message_id, 11, [0])
    vote(store, tg, place.message_id, 11, [1])
    tg.fail_send_message = True
    try:
        app.antikafa_result(cfg, tg, store, MON, -100)
    except Exception:
        pass
    tg.fail_send_message = False
    app.antikafa_result(cfg, tg, store, datetime(2026, 10, 20, 12, tzinfo=TZ), -100)
    check("протухший итог не публикуется неделю спустя",
          "нет открытого опроса" in msgs(tg)[-1] and
          not any("🍷" in m for m in msgs(tg)), str(msgs(tg)))
    check("протухший итог не остаётся в очереди",
          store.unannounced_antikafa(-100) is None)

# ============================== рендереры ===================================
from bot.text_render import (render_morning_text, render_morning_rich_html,
                             render_hours_text, render_hours_rich_html)
txt = render_morning_text(fake_days(), "ru")
tbl = render_morning_rich_html(fake_days(), "ru")
check("в недельных видах нет полосок",
      "▊" not in txt and "💧" not in txt and "|" not in txt and "|" not in tbl)
htxt = render_hours_text(fake_hours(), "Погода в субботу с 18:00 до 23:00", "ru")
htbl = render_hours_rich_html(fake_hours(), "Погода в субботу с 18:00 до 23:00", "ru")
check("почасовая таблица: 6 строк по 5 ячеек",
      htbl.count("<td") == 30 and htbl.count("<th") == 5,
      f"{htbl.count('<td')} td / {htbl.count('<th')} th")
check("почасовой текст начинается с 18:00", "18:00 ☀️" in htxt, htxt)
check("почасовая таблица не содержит дней недели",
      all(w not in htbl for w in (">Пн<", ">Сб<", ">Вс<")))
# пропуски не выдаются за нули
gap = [HourForecast(hour=18, temp=None, icon="unknown", precip_mm=None, gust_ms=None)]
check("пропуски в часах рисуются прочерком",
      render_hours_rich_html(gap, "t", "ru").count("—") == 3,
      render_hours_rich_html(gap, "t", "ru"))



# ============================== ничья по месту ==============================
def _tie_run(d, place_picks):
    """Одна неделя, где участники голосуют за разные места. Возвращает итог."""
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    place = [p for p in store.open_polls() if p.role == "place"][0]
    for voter, pick in enumerate(place_picks, start=11):
        vote(store, tg, day.message_id, voter, [0])        # все за вторник
        vote(store, tg, place.message_id, voter, [pick])
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    return msgs(tg)[-1]


with tempfile.TemporaryDirectory() as d:
    out = _tie_run(d, [0, 1])                               # 1:1
    picked = out.split("📍 ")[1].split("\n")[0]
    check("ничья двоих: монетка", "🪙" in out and "Подбросил монетку" in out, out)
    check("ничья двоих: выбранное место названо в приписке",
          out.rstrip().endswith(picked), out)
    check("ничья двоих: победитель из числа ничейных",
          picked in ("Рибарско острво", "Футошки Парк"), picked)

with tempfile.TemporaryDirectory() as d:
    out = _tie_run(d, [0, 1, 2])                            # 1:1:1
    check("ничья троих: кубик", "🎲" in out, out)

with tempfile.TemporaryDirectory() as d:
    out = _tie_run(d, [0, 0, 1])                            # 2:1, ничьей нет
    check("без ничьей приписки нет",
          "🪙" not in out and "🎲" not in out and "📍 Рибарско острво" in out, out)

winners = set()
for i in range(40):
    with tempfile.TemporaryDirectory() as d:
        winners.add(_tie_run(d, [0, 1]).split("📍 ")[1].split("\n")[0])
check("жребий действительно случайный", len(winners) == 2, str(winners))

# ============================== ничья по дню ================================
def _day_tie_run(d, day_picks):
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.do_post(cfg, tg, store, MON)
    day = [p for p in store.open_polls() if p.role == "day"][0]
    place = [p for p in store.open_polls() if p.role == "place"][0]
    for voter, pick in enumerate(day_picks, start=11):
        vote(store, tg, day.message_id, voter, [pick])
        vote(store, tg, place.message_id, voter, [0])      # место единогласно
    app.process_open_polls(cfg, tg, store, datetime(2026, 10, 5, 20, tzinfo=TZ))
    return msgs(tg)[-1]


with tempfile.TemporaryDirectory() as d:
    out = _day_tie_run(d, [0, 1])                          # вторник 1 : среда 1
    check("ничья по дню: монетка и приписка",
          "🪙" in out and "за вторник и среду" in out.lower(), out)
    check("ничья по дню: объявленный день совпадает с жребием",
          out.split(" → ")[1].split("\n")[0].lower() in out.split("\n")[0].lower()
          or out.split(" → ")[1].split("\n")[0] in ("Вторник", "Среда"), out)
    check("ничья по дню не мешает блоку места", "📍 Рибарско острво" in out, out)

with tempfile.TemporaryDirectory() as d:
    out = _day_tie_run(d, [0, 1, 2])                       # вт : ср : чт
    check("ничья троих дней: кубик", "🎲" in out, out)

with tempfile.TemporaryDirectory() as d:
    out = _day_tie_run(d, [0, 0, 1])                       # вторник 2 : среда 1
    check("без ничьей по дню приписки нет",
          "🪙" not in out and "🎲" not in out and "во вторник" in out, out)

days = set()
for i in range(40):
    with tempfile.TemporaryDirectory() as d:
        days.add(_day_tie_run(d, [0, 1]).split("\n")[0])
check("жребий по дню действительно случайный", len(days) == 2, str(days))

# ============================== годовщина ===================================
JUL25 = datetime(2026, 7, 25, 9, 0, tzinfo=TZ)   # суббота, первая годовщина

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.scheduled_pass(cfg, tg, store, JUL25.replace(hour=8))
    before = msgs(tg)
    app.scheduled_pass(cfg, tg, store, JUL25)
    app.scheduled_pass(cfg, tg, store, JUL25.replace(hour=14))   # ещё запуски в тот же день
    out = msgs(tg)
    check("до POST_HOUR годовщина не постится", before == [], str(before))
    check("годовщина постится один раз за день", len(out) == 1, str(out))
    check("в поздравлении верное число лет", "Вместе уже 1 год." in out[0], out[0])

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.scheduled_pass(cfg, tg, store, JUL25.replace(day=24))
    app.scheduled_pass(cfg, tg, store, JUL25.replace(day=26))
    check("в другие дни года молчит", msgs(tg) == [], str(msgs(tg)))

with tempfile.TemporaryDirectory() as d:
    cfg, tg, store = cfg_for(d), FakeTG(), Store(d)
    app.scheduled_pass(cfg, tg, store, JUL25)
    app.scheduled_pass(cfg, tg, store, JUL25.replace(year=2030))
    out = msgs(tg)
    check("следующий год — новое поздравление",
          len(out) == 2 and "Вместе уже 5 лет." in out[1], str(out))

check("склонение лет", [i18n.years_old(n, "ru") for n in (1, 2, 5, 11, 21)]
      == ["1 год", "2 года", "5 лет", "11 лет", "21 год"])

if __name__ == "__main__":
    sys.exit(0 if report("flow") else 1)
