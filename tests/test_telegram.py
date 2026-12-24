import pytest

from skin_watcher import telegram
from skin_watcher.api import ApiError, Forbidden
from skin_watcher.telegram import Telegram

TOKEN = "123456:AA-bb_CC"


class Bot:
    """Stands in for api.telegram.org."""
    def __init__(self):
        self.updates, self.sent, self.refuse = [], [], False

    def __call__(self, site, url, headers, params):
        if self.refuse:
            raise Forbidden("x")
        method = url.rsplit("/", 1)[1]
        if method == "sendMessage":
            self.sent.append((params["chat_id"], params["text"]))
        self.body = {"result": self.updates if method == "getUpdates" else {}}
        return self

    def json(self):
        return self.body


def message(chat, kind="private"):
    return {"message": {"chat": {"id": chat, "type": kind}}}


@pytest.fixture
def bot(monkeypatch):
    bot = Bot()
    monkeypatch.setattr(telegram, "fetch", bot)
    return bot


def test_connect_in_two_steps_and_survive_a_restart(bot, tmp_path):
    env = tmp_path / ".env"
    env.write_text("LIS_SKINS_TOKEN='keep'\n")
    mine = Telegram(env)
    with pytest.raises(ApiError, match="напишите своему боту"):
        mine.connect(TOKEN)
    assert mine.has_token and not mine.ready
    mine.send("too early")
    bot.updates = [message(7), message(-5, "group")]
    mine.connect()
    assert bot.sent == [("7", "Уведомления подключены")]
    Telegram(env).send("hello")
    assert bot.sent[-1] == ("7", "hello")
    mine.disconnect()
    assert not Telegram(env).has_token
    assert "keep" in env.read_text()


def test_wrong_token_is_not_saved_or_shown(bot, tmp_path):
    env = tmp_path / ".env"
    bot.refuse = True
    for token in (TOKEN, "a/../b"):
        with pytest.raises(ApiError) as error:
            Telegram(env).connect(token)
        assert token not in str(error.value)
    assert not env.exists()


def test_wrong_new_token_keeps_the_old_connection(bot, tmp_path):
    mine = Telegram(tmp_path / ".env")
    bot.updates = [message(7)]
    mine.connect(TOKEN)
    bot.refuse = True
    with pytest.raises(ApiError):
        mine.connect("99:other")
    assert mine.ready and Telegram(tmp_path / ".env").ready
