"""Copies notifications to the user's own Telegram bot."""

import re
from pathlib import Path

from dotenv import dotenv_values, set_key, unset_key

from .api import ApiError, Forbidden, fetch

TOKEN_KEY, CHAT_KEY = "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"


class Telegram:
    def __init__(self, env: Path):
        self._env = env
        values = dotenv_values(env) if env.exists() else {}
        self._token = values.get(TOKEN_KEY) or ""
        self._chat = values.get(CHAT_KEY) or ""

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    @property
    def ready(self) -> bool:
        return bool(self._token and self._chat)

    def connect(self, token: str = "") -> None:
        """Without a token goes on with the saved one, which still waits for a message."""
        if token:
            if not re.fullmatch(r"\d+:[\w-]+", token):
                raise ApiError("Telegram: это не похоже на токен бота")
            self._call(token, "getMe")
            self.disconnect()
            self._token = token
            set_key(self._env, TOKEN_KEY, token)
        chat = self._find_chat()
        if chat is None:
            raise ApiError("Telegram: напишите своему боту любое сообщение "
                           "и ещё раз сохраните настройки")
        self._call(self._token, "sendMessage", chat_id=chat, text="Уведомления подключены")
        self._chat = chat
        set_key(self._env, CHAT_KEY, chat)

    def disconnect(self) -> None:
        for key, value in ((TOKEN_KEY, self._token), (CHAT_KEY, self._chat)):
            if value:
                unset_key(self._env, key)
        self._token = self._chat = ""

    def send(self, text: str) -> None:
        if self.ready:
            self._call(self._token, "sendMessage", chat_id=self._chat, text=text)

    def _find_chat(self) -> str | None:
        """The private chat of the last message to the bot."""
        chats = [update["message"]["chat"] for update in self._call(self._token, "getUpdates")
                 if "message" in update]
        private = [chat["id"] for chat in chats if chat["type"] == "private"]
        return str(private[-1]) if private else None

    @staticmethod
    def _call(token: str, method: str, **params):
        try:
            return fetch("Telegram", f"https://api.telegram.org/bot{token}/{method}",
                         headers={}, params=params).json()["result"]
        except Forbidden:
            raise ApiError("Telegram: бот не принял запрос, проверьте токен") from None
        except (KeyError, TypeError, ValueError):
            raise ApiError("Telegram: непонятный ответ") from None
