"""
Interactive Search Client for CS2 Skins via LIS-SKINS API
Features: Top 5 Best Value ONLY, 1 Main Page Link, and 5 Image Preview Links.
Execution: python search_skin.py
"""

import os
import json
import requests
import urllib.parse
from dotenv import load_dotenv

# Load environment variables from the .env file
load_dotenv()

TOKEN = os.getenv("LIS_SKINS_API_TOKEN", "")
BASE = "https://api.lis-skins.com/v1"
HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/json",
}

# Directory where downloaded JSON files will be stored
OUTPUT_DIR = "search_results"
os.makedirs(OUTPUT_DIR, exist_ok=True)


def sanitize_filename(name):
    """
    Removes special characters from the skin name for safe OS file creation.
    """
    bad_chars = ['★', '|', '/', '\\', ':', '*', '?', '"', '<', '>', ' ']
    clean_name = name
    for char in bad_chars:
        clean_name = clean_name.replace(char, '_')
    while '__' in clean_name:
        clean_name = clean_name.replace('__', '_')
    return clean_name.strip('_').lower()


def generate_seo_clean_link(full_name):
    """
    Converts a raw weapon skin name into an encoded, SEO-friendly URL slug for LIS-SKINS.
    Example: "★ Butterfly Knife | Forest DDPAT (Field-Tested)"
    Becomes: "https://lis-skins.com/market/csgo/%E2%98%85-butterfly-knife-forest-ddpat-field-tested/"
    """
    clean_name = full_name.replace("|", "").replace("(", "").replace(")", "")
    words = [word.strip().lower() for word in clean_name.split(" ") if word.strip()]
    slug = "-".join(words)
    encoded_slug = urllib.parse.quote(slug)
    return f"https://lis-skins.com/market/csgo/{encoded_slug}/"


def evaluate_deals(items):
    """
    Analyzes items and sorts them to highlight good deals
    (low price combined with low float values).
    """
    evaluated_items = []

    prices = [float(x.get("price", 0)) for x in items if x.get("price")]
    if not prices:
        return items

    min_price = min(prices)
    max_price = max(prices)
    price_range = max_price - min_price if max_price != min_price else 1

    for item in items:
        try:
            price = float(item.get("price", 0))
            raw_float = item.get("item_float")

            if raw_float is None:
                item["deal_score"] = 0
                evaluated_items.append(item)
                continue

            fl = float(raw_float)

            # --- DEAL SCORE ALGORITHM ---
            if 0.15 <= fl <= 0.38:    # Field-Tested
                float_factor = 1.0 - ((fl - 0.15) / (0.38 - 0.15))
            elif 0.07 <= fl <= 0.15:  # Minimal Wear
                float_factor = 1.0 - ((fl - 0.07) / (0.15 - 0.07))
            elif 0.38 <= fl <= 0.45:  # Well-Worn
                float_factor = 1.0 - ((fl - 0.38) / (0.45 - 0.38))
            elif fl < 0.07:           # Factory New
                float_factor = 1.0 - (fl / 0.07)
            else:                     # Battle-Scarred
                float_factor = 1.0 - ((fl - 0.45) / (1.0 - 0.45))

            price_factor = 1.0 - ((price - min_price) / price_range)
            item["deal_score"] = (price_factor * 0.6) + (float_factor * 0.4)
            evaluated_items.append(item)

        except ValueError:
            item["deal_score"] = 0
            evaluated_items.append(item)

    return evaluated_items


def search_skins(skin_names):
    """
    Sends a request to the API, finds top listings, and outputs ONLY the
    Best Value table, 1 general item link, and 5 direct webp preview links.
    """
    print(f"\n{'='*75}")
    print(f"🔍 Searching market for: {skin_names}")

    params = {
        "game": "csgo",
        "names[]": skin_names
    }

    try:
        r = requests.get(f"{BASE}/market/search", headers=HEADERS, params=params, timeout=15)

        if r.status_code == 200:
            data = r.json()
            items = data.get("data", [])

            if not items:
                print("❌ No listings found for this query on the market right now.")
                return

            print(f"✅ Success! Total active listings found: {len(items)}")

            items_with_scores = evaluate_deals(items)

            # SORT BY BEST DEAL SCORE
            items_by_deal = sorted(items_with_scores, key=lambda x: x.get("deal_score", 0), reverse=True)

            print(f"\n💎 TOP 5 BEST VALUE DEALS (Price + Float Optimized):")
            print(f"  {'#':<4} {'Price':<12} {'Float':<10} {'Trade Lock':<18} {'Rating'}")
            print(f"  {'-'*65}")

            main_page_link = ""
            deal_previews = []

            for i, item in enumerate(items_by_deal[:5], 1):
                price = f"${item.get('price')}"
                raw_fl = item.get('item_float')
                fl_str = f"{float(raw_fl):.4f}" if raw_fl else "None"
                lock = "🔒 Locked" if item.get('unlock_at') else "🟢 Instant"
                rating = f"{item.get('deal_score', 0) * 100:.1f}% Match"

                print(f"  [{i}] {price:<12} {fl_str:<10} {lock:<18} {rating}")

                if not main_page_link:
                    main_page_link = generate_seo_clean_link(item.get('name', ''))

                item_id = item.get('id', '0')
                raw_slug = "-".join([w.strip().lower() for w in item.get('name', '').replace("|", "").replace("(", "").replace(")", "").split(" ") if w.strip()])
                preview_link = f"https://ss.lis-skins.com/{urllib.parse.quote(raw_slug)}-{item_id}.webp"
                deal_previews.append(f"  🌐 Preview [{i}]: {preview_link}")

            # Links block for Best Value
            print(f"\n🔗 LINKS FOR BEST VALUE ITEMS:")
            print(f"  🛒 Item Page: {main_page_link}")
            for p_link in deal_previews:
                print(p_link)

            # --- SAVE TO FILE ---
            base_name = sanitize_filename(skin_names[0])
            if len(skin_names) > 1:
                base_name += f"_and_{len(skin_names)-1}_more"

            filename = os.path.join(OUTPUT_DIR, f"{base_name}.json")
            with open(filename, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)

            print(f"\n💾 Full JSON response saved to: {filename}")

        else:
            print(f"❌ API Error ({r.status_code}): {r.text}")

    except Exception as e:
        print(f"💥 Error executing request: {e}")


if __name__ == "__main__":
    print("=== LIS-SKINS Deal Hunter Client (CS2) ===")
    print("Enter exact English item names. Special characters like '★' are supported.")
    print("Example: ★ Butterfly Knife | Forest DDPAT (Field-Tested)")
    print("Separate items with a semicolon (;) to search multiple skins at once.")
    print("To close the program type: exit")
    print("-" * 50)

    while True:
        user_input = input("\nEnter skin name: ").strip()

        if user_input.lower() == 'exit':
            print("Exiting program. Happy trading!")
            break

        if not user_input:
            print("Input is empty. Please try again.")
            continue

        skins_to_search = [name.strip() for name in user_input.split(";") if name.strip()]
        search_skins(skins_to_search)