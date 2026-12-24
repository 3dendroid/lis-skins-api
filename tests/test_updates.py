import pytest

from skin_watcher import updates, version
from skin_watcher.api import ApiError
from skin_watcher.kinds import kind_of


class Release:
    def __init__(self, body):
        self.json = lambda: body


@pytest.mark.parametrize("mine, tag, result", [(15, "v16", 16), (16, "v16", None), (17, "v16", None),
                                               (15, "beta", None)])
def test_newer_version(monkeypatch, mine, tag, result):
    monkeypatch.setattr(version, "NUMBER", mine)
    monkeypatch.setattr(updates, "fetch", lambda *a, **k: Release({"tag_name": tag}))
    assert updates.newer_version() == result


def test_no_releases_or_run_from_source(monkeypatch):
    def fail(*args, **kwargs):
        raise ApiError("404")
    monkeypatch.setattr(updates, "fetch", fail)
    monkeypatch.setattr(version, "NUMBER", 5)
    assert updates.newer_version() is None
    monkeypatch.setattr(version, "NUMBER", 0)
    monkeypatch.setattr(updates, "fetch", None)  # must not be called
    assert updates.newer_version() is None


@pytest.mark.parametrize("name, kind", [
    ("★ StatTrak™ Karambit | Fade (Factory New)", "Ножи"), ("★ Karambit", "Ножи"),
    ("★ Sport Gloves | Vice (Field-Tested)", "Перчатки"), ("★ Hand Wraps | Slaughter (Well-Worn)", "Перчатки"),
    ("StatTrak™ AK-47 | Redline (Field-Tested)", "Винтовки"), ("Souvenir AWP | X (Well-Worn)", "Снайперские винтовки"),
    ("StatTrak™ MAC-10 | Light Box (Factory New)", "Пистолеты-пулемёты"),
    ("Desert Eagle | Blaze (Factory New)", "Пистолеты"), ("Nova | X (Well-Worn)", "Тяжёлое оружие"),
    ("Zeus x27 | Olympus (Factory New)", None)])
def test_kind_of(name, kind):
    assert kind_of(name) == kind
