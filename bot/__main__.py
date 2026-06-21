"""CLI entrypoint:  python -m bot <command>

Commands:
  tick        Hourly job (Railway cron): post once/week at the scheduled hour,
              and close any poll older than POLL_OPEN_HOURS. This is the one
              you point Railway's cron at (e.g. schedule "0 * * * *").
  post        Post the forecast + poll right now (manual trigger / testing).
  listen      Run a bot that responds to /forecast, /closepoll, /ping in chat.
              Use this to test manually from a group. Long-running process.
  close-due   Close polls past their window now (without posting).
  preview     Render the forecast image to a local PNG (no Telegram needed).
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
            os.environ.setdefault(key.strip(), val.strip())


def main(argv: list[str]) -> int:
    _load_dotenv()
    cmd = argv[0] if argv else "tick"

    if cmd == "preview":
        return _preview(argv[1:])

    from .app import run_close_due, run_listen, run_post_now, run_tick
    from .config import Config

    cfg = Config.from_env()
    if cmd == "tick":
        run_tick(cfg)
    elif cmd == "post":
        run_post_now(cfg)
    elif cmd == "listen":
        run_listen(cfg)
    elif cmd == "close-due":
        run_close_due(cfg)
    else:
        print(__doc__)
        return 2
    return 0


def _preview(args: list[str]) -> int:
    """Render an image to disk. Uses live Open-Meteo data unless --sample."""
    out = "forecast_preview.png"
    lang = os.environ.get("IMAGE_LANG", "en")
    city = os.environ.get("CITY_NAME", "Novi Sad")

    from .render import render_forecast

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

    with open(out, "wb") as fh:
        fh.write(render_forecast(days, city, lang))
    print(f"Wrote {out} ({len(days)} days, lang={lang})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
