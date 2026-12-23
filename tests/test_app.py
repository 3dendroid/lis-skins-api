import sys
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from skin_watcher import __main__ as main
from skin_watcher.models import Listing, Offer, Reference, Watch

NAME = "AK-47 | Redline (Field-Tested)"


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def offer(price, id=1, preliminary=False):
    return Offer(Watch(1, NAME, 50), Listing(id, NAME, price, 0.16, None),
                 Reference(30, preliminary), 1 - price / 30)


def test_app_dir(monkeypatch):
    assert main.app_dir() == Path(main.__file__).resolve().parent.parent
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(Path("/apps/SkinWatcher.exe")))
    assert main.app_dir() == Path("/apps").resolve()


def test_message_for_one_offer():
    assert main.message([offer(24)]) == (NAME, "$24.00, −20% к рынку")
    assert main.message([offer(24, preliminary=True)])[1] == "$24.00, −20% к рынку (предварительно)"


def test_message_for_several_offers_names_the_best():
    title, body = main.message([offer(27), offer(21, id=2), offer(24, id=3)])
    assert title == NAME
    assert body == "$21.00, −30% к рынку\nВсего новых лотов: 3"


def test_tray(app, monkeypatch):
    window = QWidget()
    quits, shown, opened = [], [], []
    tray = main.Tray(window, on_quit=lambda: quits.append(1))
    monkeypatch.setattr(tray, "showMessage", lambda *args: shown.append(args[:2]))
    monkeypatch.setattr(main, "open_listing", opened.append)

    best = offer(21, id=2)
    tray.announce([offer(24), best])
    assert shown == [main.message([offer(24), best])]
    tray.messageClicked.emit()
    assert opened == [best]

    tray.announce_stop("LIS-SKINS не принял токен")
    assert shown[-1] == ("Проверки остановлены", "LIS-SKINS не принял токен")
    tray.messageClicked.emit()
    assert opened == [best]
    assert window.isVisible()
    window.hide()

    tray.show_window()
    assert window.isVisible()
    next(a for a in tray.contextMenu().actions() if a.text() == "Выход").trigger()
    assert quits == [1]
    window.hide()


def test_closing_the_window_keeps_the_app_running(app, tmp_path, monkeypatch):
    from skin_watcher import ui
    from skin_watcher.storage import Store
    window = ui.MainWindow(Store(tmp_path / "t.db"), main.Services(tmp_path, None),
                           run=lambda *args: None)
    window.show()
    assert window.close() is False
    assert not window.isVisible()


def test_second_instance_is_refused(tmp_path):
    first = main.lock(tmp_path)
    assert first is not None
    assert main.lock(tmp_path) is None
    first.unlock()
    assert main.lock(tmp_path) is not None


def test_token_is_kept_in_env_file(tmp_path):
    services = main.Services(tmp_path, None)
    assert not services.has_token()
    services.save_token("abc'1")
    assert services.has_token()
    assert main.Services(tmp_path, None).token == "abc'1"
    assert "LIS_SKINS_API_TOKEN" in (tmp_path / ".env").read_text()
