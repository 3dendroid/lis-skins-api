from skin_watcher.search import find

NAMES = ["StatTrak™ AK-47 | Fire Serpent (Minimal Wear)", "AK-47 | Fire Serpent (Minimal Wear)",
         "AK-47 | Fire Serpent (Field-Tested)", "Desert Eagle | Emerald Jörmungandr (Factory New)",
         "★ Butterfly Knife"]


def test_words_in_any_order():
    assert find("minimal serpent ak", NAMES) == [NAMES[1], NAMES[0]]


def test_letters_and_signs_do_not_have_to_match_exactly():
    assert find("jormungandr", NAMES) == [NAMES[3]]
    assert find("ak47 FIELD", NAMES) == [NAMES[2]]
    assert find("★ butterfly", NAMES) == [NAMES[4]]


def test_full_name_comes_first():
    assert find(NAMES[0], NAMES)[0] == NAMES[0]


def test_nothing_found():
    assert find("", NAMES) == []
    assert find("zzz", NAMES) == []


def test_results_are_limited():
    assert len(find("a", [f"a{i}" for i in range(500)])) == 50
