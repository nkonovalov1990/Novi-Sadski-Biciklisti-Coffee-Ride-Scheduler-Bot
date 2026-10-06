"""Thin wrapper around the Telegram Bot API calls we need."""
from __future__ import annotations

import json

import requests


class TelegramError(RuntimeError):
    """A failed Bot API call.

    `error_code` is set only when Telegram itself answered with an error; a network
    failure leaves it None. That distinction decides whether a retry is worth it.
    """

    def __init__(self, message: str, error_code: int | None = None,
                 description: str | None = None):
        super().__init__(message)
        self.error_code = error_code
        self.description = description

    @property
    def is_permanent(self) -> bool:
        """A 400 means Telegram understood the request and refused it — the poll is
        already closed, or the message is gone. Retrying cannot change that."""
        return self.error_code == 400


class TelegramClient:
    def __init__(self, token: str, chat_id: str):
        self._token = token
        self.base = f"https://api.telegram.org/bot{token}"
        self.chat_id = chat_id

    def _redact(self, text: str) -> str:
        """Strip the bot token from arbitrary text (request URLs leak it)."""
        return text.replace(self._token, "***")

    def _post(self, method: str, **kwargs) -> dict:
        try:
            resp = requests.post(f"{self.base}/{method}", timeout=60, **kwargs)
        except requests.RequestException as e:
            # `from None`: the original exception embeds the URL (with token) and
            # would resurface in log.exception tracebacks via the chained cause.
            raise TelegramError(f"{method} failed: {self._redact(str(e))}") from None
        try:
            data = resp.json()
        except ValueError:  # e.g. an HTML 502 page during a Telegram outage
            raise TelegramError(
                f"{method} failed: HTTP {resp.status_code} (non-JSON response)"
            ) from None
        if not data.get("ok"):
            raise TelegramError(f"{method} failed: {data}",
                                data.get("error_code"), data.get("description"))
        return data["result"]

    def send_photo(self, image: bytes, caption: str | None = None,
                   chat_id: str | int | None = None) -> dict:
        files = {"photo": ("forecast.png", image, "image/png")}
        data = {"chat_id": chat_id or self.chat_id}
        if caption:
            data["caption"] = caption
            data["parse_mode"] = "HTML"
        return self._post("sendPhoto", data=data, files=files)

    def send_poll(self, question: str, options: list[str],
                  allows_multiple_answers: bool = True,
                  is_anonymous: bool = False,
                  allow_adding_options: bool = False,
                  description: str | None = None,
                  chat_id: str | int | None = None) -> dict:
        """Send a regular poll.

        `allow_adding_options` is the "+ Add answer" row (Bot API 10.x); Telegram
        rejects it on anonymous polls and quizzes, which is why these polls are
        non-anonymous anyway — per-voter identity is what poll_answer carries.
        """
        data = {
            "chat_id": chat_id or self.chat_id,
            "question": question,
            "options": json.dumps([{"text": o} for o in options], ensure_ascii=False),
            "is_anonymous": json.dumps(is_anonymous),
            "allows_multiple_answers": json.dumps(allows_multiple_answers),
            "type": "regular",
        }
        if allow_adding_options:
            data["allow_adding_options"] = json.dumps(True)
        if description:
            data["description"] = description
        return self._post("sendPoll", data=data)

    def stop_poll(self, message_id: int, chat_id: str | int | None = None) -> dict:
        return self._post("stopPoll", data={
            "chat_id": chat_id or self.chat_id,
            "message_id": message_id,
        })

    def send_rich_message(self, html: str | None = None, markdown: str | None = None,
                          chat_id: str | int | None = None) -> dict:
        """Send a Bot API 10.1 rich message. Provide exactly one of html/markdown."""
        rm: dict = {}
        if html is not None:
            rm["html"] = html
        if markdown is not None:
            rm["markdown"] = markdown
        return self._post("sendRichMessage", data={
            "chat_id": chat_id or self.chat_id,
            "rich_message": json.dumps(rm, ensure_ascii=False),
        })

    def send_message(self, text: str, chat_id: str | int | None = None,
                     parse_mode: str | None = "HTML") -> dict:
        data = {"chat_id": chat_id or self.chat_id, "text": text}
        if parse_mode:
            data["parse_mode"] = parse_mode
        return self._post("sendMessage", data=data)

    def pin_chat_message(self, message_id: int, chat_id: str | int | None = None,
                         disable_notification: bool = False) -> dict:
        """Needs the 'can_pin_messages' admin right in groups. By default every
        member is notified, which for the antikafa poll is the point."""
        data = {"chat_id": chat_id or self.chat_id, "message_id": message_id}
        if disable_notification:
            data["disable_notification"] = json.dumps(True)
        return self._post("pinChatMessage", data=data)

    def unpin_chat_message(self, message_id: int,
                           chat_id: str | int | None = None) -> dict:
        return self._post("unpinChatMessage", data={
            "chat_id": chat_id or self.chat_id,
            "message_id": message_id,
        })

    def delete_message(self, message_id: int, chat_id: str | int | None = None) -> dict:
        return self._post("deleteMessage", data={
            "chat_id": chat_id or self.chat_id,
            "message_id": message_id,
        })

    def get_updates(self, offset: int | None = None, timeout: int = 30) -> list[dict]:
        # poll_answer carries who voted for what — the only source of per-voter
        # identity, and the whole basis of the "place" tally being restricted to
        # the people who picked the winning day. 'poll' carries options that
        # voters added after the poll was created, whose text we cannot know.
        params = {"timeout": timeout,
                  "allowed_updates": json.dumps(["message", "poll_answer", "poll"])}
        if offset is not None:
            params["offset"] = offset
        try:
            # request timeout must outlast the long-poll
            resp = requests.get(f"{self.base}/getUpdates", params=params,
                                timeout=timeout + 15)
        except requests.RequestException as e:
            raise TelegramError(f"getUpdates failed: {self._redact(str(e))}") from None
        try:
            data = resp.json()
        except ValueError:
            raise TelegramError(
                f"getUpdates failed: HTTP {resp.status_code} (non-JSON response)"
            ) from None
        if not data.get("ok"):
            raise TelegramError(f"getUpdates failed: {data}")
        return data["result"]

    def get_me(self) -> dict:
        """The bot's own account — used to tell /cmd@ThisBot from /cmd@OtherBot."""
        return self._post("getMe", data={})

    def get_chat_administrators(self, chat_id: str | int) -> list[dict]:
        """List of ChatMember objects for a group's admins (incl. the creator)."""
        return self._post("getChatAdministrators", data={"chat_id": chat_id})

    def set_my_commands(self, commands: list[tuple[str, str]]) -> dict:
        payload = [{"command": c, "description": d} for c, d in commands]
        return self._post("setMyCommands", data={
            "commands": json.dumps(payload, ensure_ascii=False),
        })
