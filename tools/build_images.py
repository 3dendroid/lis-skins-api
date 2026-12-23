"""Rebuilds skin_watcher/assets/images.json.gz: skin name -> Steam image id.

Run it when new skins come out: python tools/build_images.py
"""

import gzip
import json
from pathlib import Path

import requests

SOURCE = ("https://raw.githubusercontent.com/ByMykel/CSGO-API/main/"
          "public/api/en/skins_not_grouped.json")
PREFIX = "https://community.akamai.steamstatic.com/economy/image/"
TARGET = Path(__file__).parent.parent / "skin_watcher" / "assets" / "images.json.gz"

response = requests.get(SOURCE, timeout=120)
response.raise_for_status()
images = {
    skin["market_hash_name"]: skin["image"].removeprefix(PREFIX)
    for skin in response.json()
    if skin.get("market_hash_name") and (skin.get("image") or "").startswith(PREFIX)
}
data = json.dumps(images, ensure_ascii=False, sort_keys=True).encode()
TARGET.write_bytes(gzip.compress(data, mtime=0))
print(f"{len(images)} images saved")
