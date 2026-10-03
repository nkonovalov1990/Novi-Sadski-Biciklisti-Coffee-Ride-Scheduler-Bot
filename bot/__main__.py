"""CLI entrypoint:  python -m bot <command>

Commands:
  serve       Run the bot as an always-on service: respond to chat commands
              (/weather, /table, /poll, …) AND do the weekly post, the
              same-day winner announcement at COFFEE_HOUR, and poll closing.
              This is the recommended Railway deployment.
  tick        One-shot scheduled pass (post if due + announce/close due polls).
              For a Railway *cron* deployment instead of `serve`.
  post        Post the forecast + both polls right now to TELEGRAM_CHAT_ID (CLI).
  close-due   Close polls past their window now (without posting).
  preview     Preview without Telegram: --text / --table print to stdout, no
              flag renders the legacy PNG. Add --sample for offline data.
"""
from __future__ import annotations

import logging
import os
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


def _load_dotenv() -> None:
    """Minimal .env loader for local runs (no dependency)."""
    path = os.path.join(os.getcwd(), ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            val = val.strip()
            # allow quoted values: KEY="value" / KEY='value'
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            os.environ.setdefault(key.strip(), val)


def main(argv: list[str]) -> int:
    _load_dotenv()
    cmd = argv[0] if argv else "tick"

    if cmd == "preview":
        return _preview(argv[1:])

    from .app import run_close_due, run_post_now, run_serve, run_tick
    from .config import Config

    cfg = Config.from_env()
    if cmd in ("serve", "listen"):
        run_serve(cfg)
    elif cmd == "tick":
        run_tick(cfg)
    elif cmd == "post":
        run_post_now(cfg)
    elif cmd == "close-due":
        run_close_due(cfg)
    else:
        print(__doc__)
        return 2
    return 0


def _preview(args: list[str]) -> int:
    """Preview the forecast without Telegram.

    Default renders the PNG image to disk. With --text or --table, prints the
    text/markdown message to stdout instead. Add --sample to use offline data.
    """
    lang = os.environ.get("IMAGE_LANG", "ru")
    city = os.environ.get("CITY_NAME", "Novi Sad")

    if "--sample" in args:
        from .sample import sample_days
        days = sample_days()
    else:
        from .weather import fetch_forecast
        days = fetch_forecast(
            float(os.environ.get("LATITUDE", "45.2671")),
            float(os.environ.get("LONGITUDE", "19.8335")),
            os.environ.get("TIMEZONE", "Europe/Belgrade"),
        )

    if "--text" in args:
        from .text_render import render_morning_text
        print(render_morning_text(days, lang))
    elif "--table" in args:
        from .text_render import render_morning_rich_html
        print(render_morning_rich_html(days, lang))
    else:
        from .render import render_forecast
        out = "forecast_preview.png"
        with open(out, "wb") as fh:
            fh.write(render_forecast(days, city, lang))
        print(f"Wrote {out} ({len(days)} days, lang={lang})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
