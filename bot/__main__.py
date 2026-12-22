"""CLI entrypoint:  python -m bot <command>

Commands:
  tick        ONE scheduled run, then exit: drain the queued Telegram updates,
              apply them (votes, commands), run the schedule, and stop.
              This is the production mode — Railway cron starts it every 5 min.
  post        Post the forecast + both polls right now to TELEGRAM_CHAT_ID (CLI).
  close-due   Close polls past their window now (without posting).
  preview     Print the forecast without Telegram: the text view, or the rich
              table with --table. Add --sample for offline data.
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

    from .app import run_close_due, run_post_now, run_tick
    from .config import Config

    cfg = Config.from_env()
    if cmd == "tick":
        return run_tick(cfg) or 0
    elif cmd == "post":
        run_post_now(cfg)
    elif cmd == "close-due":
        run_close_due(cfg)
    else:
        print(__doc__)
        return 2
    return 0


def _preview(args: list[str]) -> int:
    """Print the forecast without Telegram: the text view by default, the rich
    table with --table. Add --sample to use offline data."""
    lang = os.environ.get("IMAGE_LANG", "ru")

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

    if "--table" in args:
        from .text_render import render_morning_rich_html
        print(render_morning_rich_html(days, lang))
    else:   # --text is the default; the flag is still accepted
        from .text_render import render_morning_text
        print(render_morning_text(days, lang))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
