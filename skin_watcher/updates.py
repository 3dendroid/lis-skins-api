"""Looks for a newer build among the GitHub releases."""

from . import version
from .api import ApiError, fetch

LATEST = "https://api.github.com/repos/3dendroid/lis-skins-api/releases/latest"
DOWNLOAD = "https://github.com/3dendroid/lis-skins-api/releases/latest/download/SkinWatcher.exe"


def newer_version() -> int | None:
    if not version.NUMBER:
        return None
    try:
        number = int(fetch("GitHub", LATEST, headers={}).json()["tag_name"].removeprefix("v"))
    except (ApiError, KeyError, TypeError, ValueError):
        return None  # not worth bothering the user, the next check tries again
    return number if number > version.NUMBER else None
