# Skin Watcher Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Windows tray app that watches chosen CS2 skins on LIS-SKINS and notifies when a listing is below market price.

**Architecture:** Package `skin_watcher` with pure scoring, a SQLite store, HTTP clients and a `Checker` that joins them. The PySide6 window runs `Checker` in a worker thread and only renders its result.

**Tech Stack:** Python 3.12, PySide6, requests, python-dotenv, sqlite3, pytest, PyInstaller.

**Spec:** `docs/superpowers/specs/2026-12-23-skin-watcher-design.md`

## Global Constraints

- UI text is Russian; prices are USD.
- Defaults: discount 10%, check interval 5 minutes. Skinport response cached 30 minutes.
- `search_top_5.py` and `search_top_5_GUI.py` are not modified.
- Database `skin_watcher.db` and `.env` (`LIS_SKINS_API_TOKEN`) live next to the `.exe`, or in the repo root when run from source. `.env` and `*.db` are in `.gitignore`.
- The token never appears in logs, error text or the database.
- No purchase endpoints are called.
- Automated tests make no network calls.

## Review Focus

1. One skin's request fails: the other skins still update (Task 4).
2. Skinport is down: skins with a float limit still work; others use own history or show no discount (Task 4).
3. A listing has no float while the watch has a float limit: it is never a deal (Task 1).
4. The watch list is edited or a skin deleted during a check: no crash, no result for the deleted skin (Task 5).
5. The app is started twice: the second start exits, so notifications are not doubled (Task 6).

---

### Task 1: Scoring

**Files:** Create `skin_watcher/__init__.py`, `skin_watcher/models.py`, `skin_watcher/scoring.py`, `requirements.txt`, `requirements-dev.txt`; Test `tests/test_scoring.py`

**Interfaces (produces):**

```python
# models.py, frozen dataclasses
Watch(id: int | None, name: str, max_price: float, max_float: float | None = None, min_discount: float = 0.10)
Listing(id: int, name: str, price: float, float_value: float | None, unlock_at: str | None)
Reference(price: float, preliminary: bool)
Offer(watch: Watch, listing: Listing, reference: Reference | None, discount: float | None)
# scoring.py
reference_price(watch, skinport_min: float | None, history: list[float], listings: list[Listing]) -> Reference | None
find_offers(watch, listings: list[Listing], reference: Reference | None) -> list[Offer]
```

`history` holds daily minima, today excluded. `find_offers` returns offers that pass price, float and discount; with no reference it returns those passing price and float with `discount=None`.

- [ ] **Step 1: Write failing tests** (`W` = no float limit, `WF` = `max_float=0.20`)
  - `reference_price(W, 30, [], [])` → `Reference(30, True)`
  - `reference_price(W, 30, [25]*6, [])` → `Reference(30, True)`; with `[25]*7` → `Reference(25, False)`; with `[40]*7` → `Reference(30, False)`
  - `reference_price(W, None, [25]*6, [])` → `None`
  - `reference_price(WF, 30, [41]*7, [])` → `Reference(41, False)`: Skinport is ignored
  - `reference_price(WF, 30, [], ls)`: prices 41..52, all float 0.18 → median of the 10 cheapest, `Reference(45.5, True)`; 4 listings → `None`
  - `find_offers`: price 27 against reference 30 at 10% passes, 27.01 does not; price above `max_price` does not; float equal to the limit passes
  - Float missing: with `WF` rejected and not counted in the median; with `W` accepted
  - Order: discounts 20%, 19%, 15% with floats 0.19, 0.16, 0.10 → 19%, 20%, 15%
- [ ] **Step 2:** `pytest tests/test_scoring.py` → fails on import
- [ ] **Step 3: Implement.** Compare discounts with tolerance `1e-9`. Ordering: sort by discount descending, start a new group when the gap to the group's first offer is 0.02 or more, sort each group by float ascending, missing float last.
- [ ] **Step 4:** Tests pass
- [ ] **Step 5:** Commit `Add deal scoring`

### Task 2: Storage

**Files:** Create `skin_watcher/storage.py`, `.gitignore`; Test `tests/test_storage.py`

**Interfaces (produces):** `Store(path)` with
`watches() -> list[Watch]`, `save_watch(w) -> Watch`, `delete_watch(id)`,
`record_min(watch_id, day: date, price)`, `daily_minima(watch_id, today: date) -> list[float]`,
`claim_notification(listing_id, price) -> bool`, `get(key, default) -> str`, `set(key, value)`.

- [ ] **Step 1: Write failing tests**
  - Watches and settings survive reopening the same file
  - `record_min` 25, 24, 26 on one day → 24
  - `daily_minima` excludes today and anything older than 14 days
  - Changing `max_float` clears that watch's history; changing `max_price` does not; deleting a watch deletes its history
  - `claim_notification`: 25 → True, 25 → False, 26 → False, 24 → True, 24.5 → False
- [ ] **Step 2:** Tests fail on import
- [ ] **Step 3: Implement.** Open a connection per call, because the worker thread and the window both use the store.
- [ ] **Step 4:** Tests pass
- [ ] **Step 5:** Commit `Add local storage`

### Task 3: API clients

**Files:** Create `skin_watcher/api.py`; Test `tests/test_api.py`

**Interfaces (produces):**
`ApiError`, with subclasses `AuthError` and `RateLimited(retry_after: int)`;
`LisSkins(token)`: `search(name, max_float) -> list[Listing]`, `check_token() -> None`;
`Skinport(clock=time.monotonic)`: `min_price(name) -> float | None`, `names() -> list[str]`;
`market_url(name) -> str`.

- [ ] **Step 1: Write failing tests** with a patched `requests.get`
  - `search` sends `game=csgo`, `names[]`, `sort_by=lowest_price`, and `float_to` only when set
  - The string float `"0.361084550619130"` becomes a number; null stays `None`
  - 401 and 403 → `AuthError`; 429 with `retry-after: 30` → `RateLimited(30)`; timeout, 500 and invalid JSON → `ApiError`; no error text contains the token
  - `check_token` calls `/v1/user/balance`: the search header reports requests as unauthenticated even with a valid token, so search cannot validate it
  - Skinport: a second call within 30 minutes makes no request, a later one does; if the refresh fails, cached prices are kept; several `version` rows for one name → lowest non-null `min_price`
  - `market_url` for `★ Butterfly Knife | Forest DDPAT (Field-Tested)` → `https://lis-skins.com/market/csgo/%E2%98%85-butterfly-knife-forest-ddpat-field-tested/`
- [ ] **Step 2:** Tests fail on import
- [ ] **Step 3: Implement** with a 15 second timeout. Skinport requires `Accept-Encoding: br`; add `brotli` to requirements.
- [ ] **Step 4:** Tests pass
- [ ] **Step 5:** Run one live `search` and one live `Skinport().min_price` by hand; both return data
- [ ] **Step 6:** Commit `Add market API clients`

### Task 4: Checker

**Files:** Create `skin_watcher/checker.py`; Test `tests/test_checker.py`

**Interfaces (produces):**

```python
WatchResult(watch, offers: list[Offer], lowest: Listing | None, error: str | None)
CheckResult(results: list[WatchResult], notify: list[Offer], auth_failed: bool, rate_limited: bool)
Checker(store, lis, skinport).run(today: date) -> CheckResult
next_interval(base: int, current: int, result: CheckResult) -> int
```

- [ ] **Step 1: Write failing tests** with fake clients
  - Today's lowest matching price is recorded; `lowest` is set when there are no offers
  - The same offer notifies on the first run only; an offer with `discount=None` never notifies
  - First of three watches raises `ApiError` → it has an error, the other two have results
  - Skinport raises → a watch with a float limit still gets offers; one without uses 7 days of history, or `discount=None`
  - `AuthError` stops the run and sets `auth_failed`; `RateLimited` stops it and sets `rate_limited`
  - `next_interval(300, 300, limited)` → 600, `(300, 600, limited)` → 1200, `(300, 1200, ok)` → 300
- [ ] **Step 2:** Tests fail on import
- [ ] **Step 3:** Implement
- [ ] **Step 4:** Tests pass
- [ ] **Step 5:** Commit `Add market checker`

### Task 5: Window

**Files:** Create `skin_watcher/ui.py`, `skin_watcher/images.py`, `skin_watcher/assets/images.json`, `tools/build_images.py`; Test `tests/test_ui.py`

**Interfaces:** Consumes `Store`, `Checker`, `market_url`, `Skinport.names`. Produces `MainWindow(store, make_checker, names)` with signal `notify(object)` carrying an `Offer`, and `image_url(name) -> str | None`.

- [ ] **Step 1:** `tools/build_images.py` downloads `https://raw.githubusercontent.com/ByMykel/CSGO-API/main/public/api/en/skins_not_grouped.json` and writes `{market_hash_name: image}`. Run it; expect about 20,000 names. Check the source's licence and credit it in the README.
- [ ] **Step 2: Write failing tests** (`QT_QPA_PLATFORM=offscreen`)
  - An offer card shows `$24.10`, `рынок $29.50`, `−18%`, `float 0.16`, `без блокировки`; a preliminary one adds `предварительно`
  - No offers → `Выгодных лотов нет`, with each skin's lowest price
  - `Открыть` opens `market_url(name)`
  - A failed check marks existing cards as outdated and shows the error in the status bar
  - `auth_failed` stops the timer and asks for a token; saving one that passes `check_token` restarts it
  - Deleting a watch while a check runs: its result is dropped, no exception
  - `Проверить сейчас` during a check does not start a second one
  - Unknown image → placeholder
- [ ] **Step 3:** Tests fail
- [ ] **Step 4: Implement** the layout from the spec: watch list with add, edit and delete on the left, offers on the right, status bar with last and next check. The add dialog autocompletes from `Skinport.names()` and accepts only a listed name. Settings: token, interval. Checks run in a `QThread`; images load through `QNetworkAccessManager`.
- [ ] **Step 5:** Tests pass; render the window with sample offers to a PNG and look at it
- [ ] **Step 6:** Commit `Add main window`

### Task 6: Tray, start-up and .exe

**Files:** Create `skin_watcher/__main__.py`, `skin_watcher.spec`, `.github/workflows/build.yml`; Modify `README.md`; Test `tests/test_app.py`

**Interfaces:** Consumes `MainWindow.notify`. Produces `app_dir() -> Path`.

- [ ] **Step 1: Write failing tests**
  - `app_dir()` is the `.exe` folder when `sys.frozen` is set, otherwise the repo root
  - Closing the window hides it; `Выход` in the tray menu quits
  - `notify` shows a tray message with name, price and discount; clicking it opens the listing's skin page
  - A second instance exits (`QLockFile` in `app_dir()`)
- [ ] **Step 2:** Tests fail
- [ ] **Step 3:** Implement
- [ ] **Step 4:** All tests pass
- [ ] **Step 5:** Add a workflow, on push to this branch and on manual start, that runs the tests and PyInstaller (`--onefile --windowed`) on `windows-latest` and uploads `SkinWatcher.exe` as an artifact
- [ ] **Step 6:** Add install, token and first-run steps to the README, in English like the rest of the file
- [ ] **Step 7:** Commit `Add tray app and Windows build`, push, confirm the workflow is green
- [ ] **Step 8:** The owner checks on Windows: start, tray, a notification, images
