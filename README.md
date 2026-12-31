# LIS-SKINS Deal Hunter (CS2)

An automated tool for monitoring the LIS-SKINS marketplace. The script queries the platform's official API, identifies active listings for a specified skin, calculates the potential profit margin for each offer based on the price-to-Float Value ratio, and displays the top deals.

The project is available in two versions:
1. **Console Version (`search_top_5.py`)** — A lightweight, interactive script designed to run directly in the terminal. Supports batch searches using a semicolon (`;`) separator.
2. **GUI Version (`search_top_5_GUI.py`)** — A full-fledged desktop application built using the built-in `Tkinter` library (works "out of the box" without requiring the installation of additional UI packages).

## 🚀 Features
- **Smart Profit Assessment (Deal Score):** The algorithm optimizes the search by comparing the lowest market price against the pattern quality (Float Value) for a specific wear category.
- **Direct Links:** Generates valid SEO-friendly links to the item's listing page, as well as instant links to the `.webp` preview images for each listing.
- **Automatic Results Saving:** Every successful scan automatically saves the complete JSON response received from the server to the `search_results/` folder located alongside the application.
- **Portability:** File save paths are configured for compilation; result files will be created in the application's launch directory, even after the script has been compiled into a standalone `.exe` executable.

---

## 👀 Skin Watcher (Windows app)

Watches the skins you choose and notifies you when a listing is cheaper than the market. It never buys anything: "Открыть" opens the skin page on LIS-SKINS.

1. Open the latest successful run on the **Actions** tab, download the `SkinWatcher` artifact and unzip it into its own folder, for example in Documents.
2. Start `SkinWatcher.exe`. Windows may warn about an unknown publisher because the file is not signed.
3. Open "Настройки" and paste the API token from your LIS-SKINS profile.
4. Type part of a skin name in the search box ("fire serpent minimal") to see its LIS-SKINS price and chart.
5. Press "Следить" to be notified about good offers, and set the highest price, discount and float.

Closing the window leaves the app in the tray; quit from the tray menu.

- **Market price:** the lowest of recent Skinport sales, the usual LIS-SKINS price and recent Steam sales. With a float limit, only LIS-SKINS listings within that limit are compared.
- **Price chart:** Steam sales and the lowest LIS-SKINS price of each day the app was running. LIS-SKINS does not publish past prices, so the app records those of all skins itself (last 180 days, about 60 MB; watched skins are kept longer). Switch between 3 months, half a year and all time; periods over a year are drawn by week. Steam prices are read from its market pages, not an official API, so they may stop working when Steam changes them. Other currencies are converted to dollars at today's rate from [ExchangeRate-API](https://www.exchangerate-api.com).
- **"предварительно":** fewer than 7 days of price history so far. History grows only while the app runs.
- **"Находки":** every weapon, knife and glove within your budget whose cheapest LIS-SKINS listing is at least 5% below recent Skinport sales. Skins with fewer than 10 sales a month are skipped. New ones from 10% are announced.
- **Price drops:** a watched skin that became 5% cheaper within a week is announced once. This needs about a week of recorded prices.
- **"Инвентарь":** paste a link to your Steam profile to see its items and their total value. An item is valued at its usual Skinport sale, or at the lowest LIS-SKINS price if it rarely sells. Selling fees are not subtracted. The inventory must be public, and Steam may hide trade-locked items and storage units. For Doppler, Steam does not name the phase, so the cheapest one is assumed.
  Enter what you paid for an item ("Указать цену покупки") to see the profit or loss.
  "Стоимость по дням" draws the recorded totals. Set your selling fee in the settings to see what you would get, and the rise after which the app says an item is worth selling. If Steam limits requests, the last known items stay on screen and the app tries again by itself. "Через браузер" loads them at once: Steam usually still answers your browser, so you copy the page and paste it into the app.
- **Hints:** the conditions window shows the lowest recorded LIS-SKINS price. "Дешевеет" in "Находки" marks skins whose usual price fell by 10% or more in three months.
- **"Лоты"** on the skin card lists the 200 cheapest listings with float and trade lock. Click a column title to sort.
- **Telegram:** create a bot with @BotFather, put its token into the settings and save, send the bot any message, then save the settings again. The bot repeats every notification while the app is running. Its token is stored in `.env` next to the LIS-SKINS one.
- **New versions:** every build of `main` is published as a GitHub release, and the app offers to download it.
- **Settings:** turn these messages on or off, and start the app with Windows (hidden in the tray).
- **Your data:** `.env` next to the app holds your token in plain text. Do not share the folder.

Run from source with Python 3.12: `pip install -r requirements.txt`, then `python -m skin_watcher`. Tests: `pip install -r requirements-dev.txt`, then `pytest`.

Skin pictures come from Steam; the name-to-picture map is built from [ByMykel/CSGO-API](https://github.com/ByMykel/CSGO-API) (MIT). Refresh it for new skins with `python tools/build_images.py`.

---

## 🛠️ Setup and Installation

### 1. Cloning and Environment Preparation
Ensure that you have Python version 3.8 or higher installed.

Install the necessary dependencies (standard libraries such as `tkinter` and `json` are already built into Python):
```bash
pip install requests python-dotenv