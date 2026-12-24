"""Steam pictures of skins. The map is built by tools/build_images.py."""

import gzip
import json
from functools import cache
from pathlib import Path

PREFIX = "https://community.akamai.steamstatic.com/economy/image/"
MAP = Path(__file__).parent / "assets" / "images.json.gz"


@cache
def _images() -> dict[str, str]:
    return json.loads(gzip.decompress(MAP.read_bytes()))


def icon_url(icon: str) -> str:
    return PREFIX + icon


def image_url(name: str) -> str | None:
    image = _images().get(name)
    return icon_url(image) if image else None
