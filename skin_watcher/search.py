"""Finds skins by parts of their names."""

import unicodedata
from functools import lru_cache

LIMIT = 50


@lru_cache(maxsize=None)
def _plain(text: str) -> str:
    """Lower case without accents, "™" and hyphens: Jörmungandr -> jormungandr, AK-47 -> ak47."""
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c) and c not in "™-|()")


def find(query: str, names: list[str]) -> list[str]:
    words = _plain(query).split()
    if not words:
        return []
    found = [name for name in names if all(word in _plain(name) for word in words)]
    # The exact name first, then plain skins before longer StatTrak and Souvenir names.
    return sorted(found, key=lambda name: (name != query, len(name), name))[:LIMIT]
