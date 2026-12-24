"""Types of weapons for the filter of deals."""

KINDS = {
    "Ножи": (), "Перчатки": (),  # told apart by the star and the name
    "Винтовки": ("AK-47", "M4A4", "M4A1-S", "Galil AR", "FAMAS", "AUG", "SG 553"),
    "Снайперские винтовки": ("AWP", "SSG 08", "SCAR-20", "G3SG1"),
    "Пистолеты": ("Glock-18", "USP-S", "P2000", "P250", "Tec-9", "Desert Eagle", "Dual Berettas",
                  "Five-SeveN", "CZ75-Auto", "R8 Revolver"),
    "Пистолеты-пулемёты": ("MAC-10", "MP9", "MP7", "MP5-SD", "UMP-45", "P90", "PP-Bizon"),
    "Тяжёлое оружие": ("Nova", "XM1014", "MAG-7", "Sawed-Off", "M249", "Negev"),
}
_BY_WEAPON = {weapon: kind for kind, weapons in KINDS.items() for weapon in weapons}


def kind_of(name: str) -> str | None:
    if name.startswith("★"):
        return "Перчатки" if "Gloves" in name or "Hand Wraps" in name else "Ножи"
    weapon = name.split(" | ")[0].removeprefix("Souvenir ").removeprefix("StatTrak™ ")
    return _BY_WEAPON.get(weapon)
