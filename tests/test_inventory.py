import json

import pytest

from skin_watcher import api
from skin_watcher.api import ApiError
from skin_watcher.inventory import Inventory, browser_url, steam_id
from skin_watcher.models import Item
from skin_watcher.storage import Store

ID = "76561198000000001"


class Response:
    def __init__(self, body=None, text="", status=200):
        self.body, self.text, self.status_code, self.headers = body, text, status, {}

    def json(self):
        return self.body


@pytest.fixture
def steam(monkeypatch):
    class Steam:
        replies, calls = [], []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs["params"]))
            return self.replies.pop(0)

    steam = Steam()
    steam.replies, steam.calls = [], []
    monkeypatch.setattr(api.requests, "get", steam.get)
    return steam


def asset(kind, amount="1"):
    return {"classid": kind, "instanceid": "0", "amount": amount}


def kind(id, name, marketable=1):
    return {"classid": id, "instanceid": "0", "market_hash_name": name, "icon_url": f"pic{id}",
            "marketable": marketable}


@pytest.mark.parametrize("link", [
    ID, f" https://steamcommunity.com/profiles/{ID}/ ", f"https://steamcommunity.com/profiles/{ID}",
    f"https://steamcommunity.com/profiles/{ID}/inventory/#730",
    "https://steamcommunity.com/tradeoffer/new/?partner=39734273&token=abc"])
def test_links_with_a_number_need_no_request(steam, link):
    assert steam_id(link) == ID
    assert steam.calls == []


@pytest.mark.parametrize("link", [
    "gabe-n", "https://steamcommunity.com/id/gabe-n/", "https://steamcommunity.com/id/gabe-n/inventory"])
def test_profile_name_is_looked_up(steam, link):
    steam.replies = [Response(text=f"<profile><steamID64>{ID}</steamID64></profile>")]
    assert steam_id(link) == ID
    assert steam.calls[0][0] == "https://steamcommunity.com/id/gabe-n"


def test_wrong_links(steam):
    steam.replies = [Response(text="<response><error>x</error></response>")]
    with pytest.raises(ApiError, match="не найден"):
        steam_id("nobody")
    for link in ("", "https://example.com/some page"):
        with pytest.raises(ApiError, match="ссылку"):
            steam_id(link)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.db")


CASE = {"assets": [asset("1")], "descriptions": [kind("1", "Case")]}


def test_items_are_counted_across_pages_without_medals(steam, store):
    steam.replies = [
        Response({"assets": [asset("1"), asset("1"), asset("2")], "more_items": 1,
                  "last_assetid": "77", "descriptions": [kind("1", "Case"), kind("2", "Medal", 0)]}),
        Response({"assets": [asset("3", "2")], "descriptions": [kind("3", "Case")]})]
    assert Inventory(store).items(ID) == ([Item("Case", 4, "pic3")], "")
    assert steam.calls[1][1]["start_assetid"] == "77"


def test_empty_inventory(steam, store):
    steam.replies = [Response({"total_inventory_count": 0, "success": 1})]
    assert Inventory(store).items(ID) == ([], "")


def test_closed_inventory_is_tried_again_on_a_click(steam, store):
    inventory = Inventory(store)
    steam.replies = [Response(status=403), Response(None), Response(CASE)]
    for _ in range(2):  # only the first one asks Steam
        with pytest.raises(ApiError, match="закрыт"):
            inventory.items(ID)
    with pytest.raises(ApiError, match="непонятный"):
        inventory.items(ID, force=True)
    assert len(inventory.items(ID, force=True)[0]) == 1


def test_items_survive_a_restart_and_a_refusal(steam, store):
    now = [1_800_000_000.0]
    clock = lambda: now[0]
    steam.replies = [Response(CASE)]
    Inventory(store, clock).items(ID)
    assert Inventory(store, clock).items(ID) == ([Item("Case", 1, "pic1")], "")
    assert len(steam.calls) == 1
    now[0] += 6 * 3600
    steam.replies = [Response(status=429)]
    for force in (False, True, False):  # even clicks and restarts wait after a refusal
        items, note = Inventory(store, clock).items(ID, force)
        assert len(items) == 1
        assert "ограничил" in note and "Показаны предметы от" in note
    assert len(steam.calls) == 2
    now[0] += 1801
    steam.replies = [Response(CASE)]
    assert Inventory(store, clock).items(ID)[1] == ""


def test_refusal_without_known_items(steam, store):
    steam.replies = [Response(CASE), Response(status=429)]
    inventory = Inventory(store)
    inventory.items(ID)
    with pytest.raises(ApiError, match="повторит сама после"):
        inventory.items("76561198000000002")


def test_waits_longer_after_every_refusal(steam, store):
    now = [1_800_000_000.0]
    inventory = Inventory(store, lambda: now[0])
    waits = []
    for _ in range(7):
        steam.replies = [Response(status=429)]
        with pytest.raises(ApiError):
            inventory.items(ID)
        waits.append((float(store.get("steam_quiet_until", "0")) - now[0]) / 3600)
        now[0] += waits[-1] * 3600
    assert waits == [0.5, 1, 2, 4, 8, 12, 12]
    steam.replies = [Response(CASE), Response(status=429)]
    inventory.items(ID)
    inventory.items(ID, force=True)
    assert float(store.get("steam_quiet_until", "0")) - now[0] == 1800


def test_items_copied_from_the_browser(steam, store):
    steam.replies = [Response(status=429)]
    inventory = Inventory(store)
    with pytest.raises(ApiError):
        inventory.items(ID)
    inventory.paste(ID, "Автоформатировать\n" + json.dumps(CASE) + "\n")
    for known in (inventory, Inventory(store)):
        assert known.items(ID) == ([Item("Case", 1, "pic1")], "")
    assert "ограничил" in inventory.items(ID, force=True)[1]
    assert len(steam.calls) == 1


@pytest.mark.parametrize("text", ["", "null", "hello", "{}", '{"success": 1}', "{broken}"])
def test_wrong_copied_text_does_not_replace_the_items(steam, store, text):
    inventory = Inventory(store)
    inventory.paste(ID, json.dumps(CASE))
    with pytest.raises(ApiError, match="не инвентарь"):
        inventory.paste(ID, text)
    assert len(inventory.items(ID)[0]) == 1


def test_page_for_the_browser(steam):
    assert browser_url(ID) == (
        f"https://steamcommunity.com/inventory/{ID}/730/2?l=english&count=2000")
