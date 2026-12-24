import pytest

from skin_watcher import api
from skin_watcher.api import ApiError
from skin_watcher.inventory import Inventory, steam_id
from skin_watcher.models import Item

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


def test_items_are_counted_across_pages_without_medals(steam):
    steam.replies = [
        Response({"assets": [asset("1"), asset("1"), asset("2")], "more_items": 1,
                  "last_assetid": "77", "descriptions": [kind("1", "Case"), kind("2", "Medal", 0)]}),
        Response({"assets": [asset("3", "2")], "descriptions": [kind("3", "Case")]})]
    assert Inventory().items(ID) == [Item("Case", 4, "pic3")]
    assert steam.calls[1][1]["start_assetid"] == "77"


def test_empty_inventory(steam):
    steam.replies = [Response({"total_inventory_count": 0, "success": 1})]
    assert Inventory().items(ID) == []


def test_closed_inventory_and_strange_answer(steam):
    steam.replies = [Response(status=403), Response(None)]
    with pytest.raises(ApiError, match="закрыт"):
        Inventory().items(ID)
    with pytest.raises(ApiError, match="непонятный"):
        Inventory().items(ID)


def test_steam_is_not_asked_often(steam):
    now = [1000.0]
    inventory = Inventory(clock=lambda: now[0])
    steam.replies = [Response(status=429)]
    for _ in range(3):
        with pytest.raises(ApiError):
            inventory.items(ID)
    now[0] += 601
    steam.replies = [Response({"assets": [asset("1")], "descriptions": [kind("1", "Case")]})]
    for _ in range(3):
        assert len(inventory.items(ID)) == 1
    now[0] += 1801
    steam.replies = [Response(status=429)]
    assert len(inventory.items(ID)) == 1  # the last known items
    assert len(steam.calls) == 3
