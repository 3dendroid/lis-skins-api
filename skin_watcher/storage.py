"""Watch list, price history and settings in one SQLite file."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta

from .models import Sale, Watch

HISTORY_DAYS = 14
MARKET_DAYS = 180
ALERT_DAYS = 7
ALERT_AGAIN = 0.95

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
    max_price REAL NOT NULL, max_float REAL, min_discount REAL NOT NULL);
CREATE TABLE IF NOT EXISTS history (
    watch_id INTEGER NOT NULL, day TEXT NOT NULL, price REAL NOT NULL,
    PRIMARY KEY (watch_id, day));
CREATE TABLE IF NOT EXISTS notified (listing_id INTEGER PRIMARY KEY, price REAL NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (key TEXT PRIMARY KEY, price REAL NOT NULL, day INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS worth (day INTEGER PRIMARY KEY, total REAL NOT NULL);
CREATE TABLE IF NOT EXISTS hidden (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS costs (name TEXT PRIMARY KEY, price REAL NOT NULL);
CREATE TABLE IF NOT EXISTS skins (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS market (
    skin_id INTEGER NOT NULL, day INTEGER NOT NULL, price REAL NOT NULL,
    PRIMARY KEY (skin_id, day)) WITHOUT ROWID;
DROP TABLE IF EXISTS steam;  -- a cache with the last 90 days only
CREATE TABLE IF NOT EXISTS steam_history (
    name TEXT PRIMARY KEY, loaded_at REAL NOT NULL, sales TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Store:
    """Opens a connection per call: the window and the worker thread share the file."""

    def __init__(self, path):
        self._path = path
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)

    def _connect(self):
        return sqlite3.connect(self._path)

    def _read(self, sql, args=()):
        with closing(self._connect()) as db:
            return db.execute(sql, args).fetchall()

    def _write(self, sql, args=()):
        with closing(self._connect()) as db, db:
            db.execute(sql, args)

    def watches(self) -> list[Watch]:
        rows = self._read(
            "SELECT id, name, max_price, max_float, min_discount FROM watches ORDER BY id")
        return [Watch(*row) for row in rows]

    def save_watch(self, watch: Watch) -> Watch:
        values = (watch.name, watch.max_price, watch.max_float, watch.min_discount)
        with closing(self._connect()) as db, db:
            if watch.id is None:
                cursor = db.execute(
                    "INSERT INTO watches (name, max_price, max_float, min_discount) "
                    "VALUES (?, ?, ?, ?)", values)
                return replace(watch, id=cursor.lastrowid)
            # A different float limit is a different market, so its history starts over.
            db.execute(
                "DELETE FROM history WHERE watch_id = ? AND EXISTS "
                "(SELECT 1 FROM watches WHERE id = ? AND (max_float IS NOT ? OR name != ?))",
                (watch.id, watch.id, watch.max_float, watch.name))
            db.execute(
                "UPDATE watches SET name = ?, max_price = ?, max_float = ?, min_discount = ? "
                "WHERE id = ?", (*values, watch.id))
        return watch

    def delete_watch(self, watch_id: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM history WHERE watch_id = ?", (watch_id,))
            db.execute("DELETE FROM watches WHERE id = ?", (watch_id,))

    def record_min(self, watch: Watch, day: date, price: float) -> None:
        """Ignored if the skin was deleted or got another float limit in the meantime."""
        self._write(
            "INSERT INTO history SELECT ?, ?, ? WHERE EXISTS "
            "(SELECT 1 FROM watches WHERE id = ? AND name = ? AND max_float IS ?) "
            "ON CONFLICT (watch_id, day) DO UPDATE SET price = min(price, excluded.price)",
            (watch.id, day.isoformat(), price, watch.id, watch.name, watch.max_float))

    def record_market(self, day: date, prices: dict[str, float]) -> None:
        """Lowest prices of all skins, so that a skin has a history before it is watched."""
        with closing(self._connect()) as db, db:
            db.executemany("INSERT OR IGNORE INTO skins (name) VALUES (?)",
                           [(name,) for name in prices])
            db.executemany(
                "INSERT INTO market SELECT id, ?, ? FROM skins WHERE name = ? "
                "ON CONFLICT (skin_id, day) DO UPDATE SET price = min(price, excluded.price)",
                [(day.toordinal(), price, name) for name, price in prices.items()])
            db.execute("DELETE FROM market WHERE day < ?", (day.toordinal() - MARKET_DAYS,))

    def market_lows(self, name: str, first: date) -> list[tuple[date, float]]:
        rows = self._read(
            "SELECT day, price FROM market JOIN skins ON skins.id = skin_id "
            "WHERE name = ? AND day >= ? ORDER BY day", (name, first.toordinal()))
        return [(date.fromordinal(day), price) for day, price in rows]

    def lows(self, watch: Watch, first: date) -> list[tuple[date, float]]:
        """Lowest matching price of each recorded day, today included."""
        # Market prices cover all floats, so they do not suit a watch with a float limit.
        lows = dict(self.market_lows(watch.name, first)) if watch.max_float is None else {}
        for day, price in self._read(
                "SELECT day, price FROM history WHERE watch_id = ? AND day >= ?",
                (watch.id, first.isoformat())):
            day = date.fromisoformat(day)
            lows[day] = min(price, lows.get(day, price))
        return sorted(lows.items())

    def daily_minima(self, watch: Watch, today: date) -> list[float]:
        first = today - timedelta(days=HISTORY_DAYS)
        return [price for day, price in self.lows(watch, first) if day < today]

    def week_ago(self, watch: Watch, today: date) -> float | None:
        """Lowest price about a week ago."""
        lows = self.lows(watch, today - timedelta(days=7))
        return lows[0][1] if lows and lows[0][0] <= today - timedelta(days=5) else None

    def steam_sales(self, name: str) -> tuple[float, list[Sale]] | None:
        rows = self._read("SELECT loaded_at, sales FROM steam_history WHERE name = ?", (name,))
        if not rows:
            return None
        loaded_at, sales = rows[0]
        return loaded_at, [Sale(date.fromisoformat(d), p, c) for d, p, c in json.loads(sales)]

    def save_steam_sales(self, name: str, loaded_at: float, sales: list[Sale]) -> None:
        data = json.dumps([(s.day.isoformat(), s.price, s.count) for s in sales])
        self._write("INSERT OR REPLACE INTO steam_history VALUES (?, ?, ?)", (name, loaded_at, data))

    def claim_notifications(self, listings: list[tuple[int, float]]) -> list[bool]:
        """For each (listing id, price): True if not announced yet, or cheaper than it was."""
        with closing(self._connect()) as db, db:
            return [db.execute(
                "INSERT INTO notified VALUES (?, ?) ON CONFLICT (listing_id) "
                "DO UPDATE SET price = excluded.price WHERE excluded.price < price",
                listing).rowcount > 0 for listing in listings]

    def claim_alerts(self, today: date, found: list[tuple[str, float]]) -> list[bool]:
        """For each (key, price): True if it was not seen for a week, or became 5% cheaper."""
        new = []
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM alerts WHERE day < ?", (today.toordinal() - ALERT_DAYS,))
            for key, price in found:
                old = db.execute("SELECT price FROM alerts WHERE key = ?", (key,)).fetchone()
                new.append(old is None or price <= old[0] * ALERT_AGAIN)
                db.execute("INSERT OR REPLACE INTO alerts VALUES (?, ?, ?)",
                           (key, price if new[-1] else old[0], today.toordinal()))
        return new

    def record_worth(self, day: date, total: float) -> None:
        """Value of the inventory; the last one of a day stays."""
        self._write("INSERT OR REPLACE INTO worth VALUES (?, ?)", (day.toordinal(), total))

    def worth(self) -> list[tuple[date, float]]:
        return [(date.fromordinal(day), total)
                for day, total in self._read("SELECT day, total FROM worth ORDER BY day")]

    def forget_worth(self) -> None:
        self._write("DELETE FROM worth")

    def hide(self, name: str) -> None:
        self._write("INSERT OR IGNORE INTO hidden VALUES (?)", (name,))

    def hidden(self) -> set[str]:
        return {name for name, in self._read("SELECT name FROM hidden")}

    def unhide_all(self) -> None:
        self._write("DELETE FROM hidden")

    def set_cost(self, name: str, price: float) -> None:
        """What the user paid for one item; 0 forgets it."""
        if price:
            self._write("INSERT OR REPLACE INTO costs VALUES (?, ?)", (name, price))
        else:
            self._write("DELETE FROM costs WHERE name = ?", (name,))

    def costs(self) -> dict[str, float]:
        return dict(self._read("SELECT name, price FROM costs"))

    def get(self, key: str, default: str) -> str:
        rows = self._read("SELECT value FROM settings WHERE key = ?", (key,))
        return rows[0][0] if rows else default

    def set(self, key: str, value: str) -> None:
        self._write("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))
