"""Starts the app together with Windows, through the user's own registry key."""

import sys

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "SkinWatcher"
HIDDEN = "--hidden"  # start in the tray


def available() -> bool:
    return sys.platform == "win32" and getattr(sys, "frozen", False)


def is_on() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            winreg.QueryValueEx(key, NAME)
        return True
    except FileNotFoundError:
        return False


def turn(on: bool) -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if on:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, f'"{sys.executable}" {HIDDEN}')
        elif is_on():
            winreg.DeleteValue(key, NAME)
