"""Thin wrapper around the Telegram Bot API calls we need."""
from __future__ import annotations

import json

import requests


class TelegramError(RuntimeError):
    pass


class TelegramClient:
    def __init__(self, token: str, chat_id: str):
        self.base = f"https://api.telegram.org/bot{token}"
        self.chat_id = chat_id

    def _post(self, method: str, **kwargs) -> dict:
        resp = requests.post(f"{self.base}/{method}", timeout=60, **kwargs)
        data = resp.json()
        if not data.get("ok"):
            raise TelegramError(f"{method} failed: {data}")
        return data["result"]

    def send_photo(self, image: bytes, caption: str | None = None) -> dict:
        files = {"photo": ("forecast.png", image, "image/png")}
        data = {"chat_id": self.chat_id}
        if caption:
            data["caption"] = caption
            data["parse_mode"] = "HTML"
        return self._post("sendPhoto", data=data, files=files)

    def send_poll(self, question: str, options: list[str],
                  allows_multiple_answers: bool = True,
                  is_anonymous: bool = False) -> dict:
        data = {
            "chat_id": self.chat_id,
            "question": question,
            "options": json.dumps(options, ensure_ascii=False),
            "is_anonymous": json.dumps(is_anonymous),
            "allows_multiple_answers": json.dumps(allows_multiple_answers),
            "type": "regular",
        }
        return self._post("sendPoll", data=data)

    def stop_poll(self, message_id: int) -> dict:
        return self._post("stopPoll", data={
            "chat_id": self.chat_id,
            "message_id": message_id,
        })
